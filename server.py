#!/usr/bin/env python3
"""
Nonos Coffee Shop — CMS Server
Supabase + Auth JWT + Resend (password reset)
"""

import json, os, uuid, secrets, hashlib, hmac, datetime
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, HTTPException, Depends, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr
from typing import Optional
from supabase import create_client, Client
import bcrypt
import resend
import uvicorn

load_dotenv()

BASE_DIR = Path(__file__).parent
DATA_FILE = BASE_DIR / "data.json"
IMAGES_DIR = BASE_DIR / "images"
try:
    IMAGES_DIR.mkdir(exist_ok=True)
except OSError:
    pass

# ─── Supabase ───────────────────────────────
SUPABASE_URL = os.getenv("SUPABASE_URL", "")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "")
SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY", "")
STORAGE_BUCKET = "product-images"
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
JWT_SECRET = os.getenv("JWT_SECRET", "2VZ1g35gk5fBkab3AKCifLiZTsWZlX4QagDMEdAdXz9m1g71_-61vIO5NJP6aA7V")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY)

if RESEND_API_KEY:
    resend.api_key = RESEND_API_KEY

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("  Verificando datos en Supabase...")
    migrate_json_to_supabase()
    yield

app = FastAPI(title="Nonos CMS", version="2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── Models ──────────────────────────────────
class LoginRequest(BaseModel):
    email: str
    password: str

class RegisterRequest(BaseModel):
    email: str
    password: str
    name: str = ""

class ForgotPasswordRequest(BaseModel):
    email: str

class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str

class VerifyResetCodeRequest(BaseModel):
    email: str
    code: str
    new_password: str

class MenuData(BaseModel):
    categories: list = []
    settings: dict = {}

# ─── Auth Helpers ────────────────────────────
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()

def check_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())

def create_jwt(user_id: str, email: str) -> str:
    now = datetime.datetime.now(datetime.timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "iat": now,
        "exp": now + datetime.timedelta(days=7)
    }
    header = {"alg": "HS256", "typ": "JWT"}
    import base64
    def b64url(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    header_b64 = b64url(json.dumps(header).encode())
    payload_b64 = b64url(json.dumps(payload, default=str).encode())
    signature = hmac.new(JWT_SECRET.encode(), f"{header_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
    sig_b64 = b64url(signature)
    return f"{header_b64}.{payload_b64}.{sig_b64}"

def verify_jwt(token: str) -> Optional[dict]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        expected = hmac.new(JWT_SECRET.encode(), f"{header_b64}.{payload_b64}".encode(), hashlib.sha256).digest()
        import base64
        actual = base64.urlsafe_b64decode(sig_b64 + "==")
        if not hmac.compare_digest(expected, actual):
            return None
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=="))
        exp = payload.get("exp")
        if exp:
            exp_dt = datetime.datetime.fromisoformat(exp) if isinstance(exp, str) else datetime.datetime.fromtimestamp(exp, tz=datetime.timezone.utc)
            if exp_dt < datetime.datetime.now(datetime.timezone.utc):
                return None
        return payload
    except Exception:
        return None

async def get_current_user(authorization: str = Header(None)):
    if not authorization:
        raise HTTPException(401, "No autorizado")
    token = authorization.replace("Bearer ", "")
    payload = verify_jwt(token)
    if not payload:
        raise HTTPException(401, "Token inválido o expirado")
    return payload

# ─── DB Helpers (Supabase) ───────────────────
def get_menu_from_db() -> dict:
    cats_raw = supabase.table("categories").select("*").order("order").execute()
    products_raw = supabase.table("products").select("*").order("order").execute()
    settings_raw = supabase.table("settings").select("*").execute()

    products_by_cat = {}
    for p in products_raw.data:
        cat_id = p["category_id"]
        if cat_id not in products_by_cat:
            products_by_cat[cat_id] = []
        products_by_cat[cat_id].append(p)

    categories = []
    for c in cats_raw.data:
        subheaders = c.get("subheaders")
        if isinstance(subheaders, str):
            try:
                subheaders = json.loads(subheaders)
            except:
                subheaders = []
        if not subheaders:
            subheaders = []

        cat_products = products_by_cat.get(c["id"], [])
        direct_products = [p for p in cat_products if not p.get("subheader")]
        sub_prods = {}
        for p in cat_products:
            sh = p.get("subheader", "")
            if sh:
                if sh not in sub_prods:
                    sub_prods[sh] = []
                sub_prods[sh].append(p)

        cat_obj = {
            "id": c["id"],
            "name": c["name"],
            "icon": c.get("icon", "📌"),
            "description": c.get("description", ""),
            "subheaders": [
                {"label": sh_label, "products": [
                    {k: v for k, v in p.items() if k not in ("category_id",)}
                    for p in sh_products
                ]}
                for sh_label, sh_products in sub_prods.items()
            ],
            "products": [
                {k: v for k, v in p.items() if k not in ("category_id",)}
                for p in direct_products
            ]
        }
        categories.append(cat_obj)

    settings = {}
    for s in settings_raw.data or []:
        settings[s["key"]] = s["value"]

    return {"categories": categories, "settings": settings}

def save_menu_to_db(data: dict):
    # Upsert settings
    for key, value in data.get("settings", {}).items():
        existing = supabase.table("settings").select("*").eq("key", key).execute()
        if existing.data:
            supabase.table("settings").update({"value": str(value), "updated_at": "now()"}).eq("key", key).execute()
        else:
            supabase.table("settings").insert({"key": key, "value": str(value)}).execute()

    # Get existing categories and products
    existing_cats = {c["id"]: c for c in supabase.table("categories").select("*").execute().data}
    existing_prod_ids = set(p["id"] for p in supabase.table("products").select("id").execute().data)

    new_prod_ids = set()
    processed_cats = set()

    for order, cat in enumerate(data.get("categories", [])):
        cat_id = cat.get("id", str(uuid.uuid4()))
        processed_cats.add(cat_id)
        subheaders = cat.get("subheaders", [])

        cat_data = {
            "name": cat["name"],
            "icon": cat.get("icon", "📌"),
            "description": cat.get("description", ""),
            "subheaders": json.dumps(subheaders) if subheaders else "[]",
            "order": order,
            "updated_at": "now()"
        }

        if cat_id in existing_cats:
            supabase.table("categories").update(cat_data).eq("id", cat_id).execute()
        else:
            cat_data["id"] = cat_id
            supabase.table("categories").insert(cat_data).execute()

        # Delete old products for this category (will re-insert)
        supabase.table("products").delete().eq("category_id", cat_id).execute()

        # Insert direct products
        for p_order, prod in enumerate(cat.get("products", [])):
            prod_id = prod.get("id", str(uuid.uuid4()))
            new_prod_ids.add(prod_id)
            supabase.table("products").insert({
                "id": prod_id,
                "category_id": cat_id,
                "name": prod["name"],
                "description": prod.get("description", ""),
                "price": prod.get("price", "0"),
                "price_small": prod.get("price_small", ""),
                "image": prod.get("image", ""),
                "badge": prod.get("badge", ""),
                "badge_type": prod.get("badge_type", ""),
                "featured": prod.get("featured", False),
                "subheader": prod.get("subheader", ""),
                "order": p_order
            }).execute()

        # Insert subheader products
        for sh in subheaders:
            for p_order, prod in enumerate(sh.get("products", [])):
                prod_id = prod.get("id", str(uuid.uuid4()))
                new_prod_ids.add(prod_id)
                supabase.table("products").insert({
                    "id": prod_id,
                    "category_id": cat_id,
                    "name": prod["name"],
                    "description": prod.get("description", ""),
                    "price": prod.get("price", "0"),
                    "price_small": prod.get("price_small", ""),
                    "image": prod.get("image", ""),
                    "badge": prod.get("badge", ""),
                    "badge_type": prod.get("badge_type", ""),
                    "featured": prod.get("featured", False),
                    "subheader": prod.get("subheader", sh["label"]),
                    "order": p_order
                }).execute()

    # Remove categories that no longer exist
    for cat_id in existing_cats:
        if cat_id not in processed_cats:
            supabase.table("products").delete().eq("category_id", cat_id).execute()
            supabase.table("categories").delete().eq("id", cat_id).execute()

def default_menu_data() -> dict:
    return {
        "settings": {
            "shop_name": "Nonos Coffee Shop",
            "tagline": "El espacio ideal para parchar, trabajar o leer en la ciudad ☕✨",
            "whatsapp": "573228967117",
            "whatsapp_text": "¡Hola! Quiero hacer un pedido 🍵",
            "instagram": "nonoscoffeeshop",
            "linktree": "nonoscoffeeshop",
            "currency": "$",
            "currency_suffix": "k",
            "theme_color": "#3D5A57",
            "accent_color": "#C8A96E",
            "font_display": "Hahmlet",
            "font_body": "Inter",
            "radius": 32
        },
        "categories": [
            {
                "id": "acompanantes", "name": "Acompañantes", "icon": "🥐",
                "description": "Salados y dulces",
                "subheaders": [
                    {"label": "Salados", "products": [
                        {"id": "sandwich-roast-beef", "name": "Sandwich Roast Beef", "description": "Carne Roast Beef, queso y lechuga", "price": "17", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Salados"},
                        {"id": "sandwich-tradicional", "name": "Sandwich Tradicional", "description": "Jamón ahumado, queso y lechuga", "price": "14", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Salados"},
                        {"id": "sandwich-pan-bono", "name": "Sandwich de Pan de Bono", "description": "Sándwich de jamón y queso preparado en masa de pan de bono, con textura suave y sabor irresistible", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": True, "order": 3, "subheader": "Salados"},
                        {"id": "mini-waffles-salados", "name": "Mini Waffles de Pan de Bono", "description": "4 mini waffles de pan de bono, dorados, suaves y con delicioso queso rallado por encima", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 4, "subheader": "Salados"},
                        {"id": "huevos-rancheros", "name": "Huevos Rancheros", "description": "Huevos al gusto con salchicha dorada y mini waffle de pan de bono. Sencillo, delicioso y reconfortante", "price": "18", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 5, "subheader": "Salados"},
                        {"id": "huevos-revueltos", "name": "Huevos Revueltos", "description": "Huevos revueltos recién hechos acompañados de un mini waffle crujiente por fuera y esponjoso por dentro", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 6, "subheader": "Salados"},
                    ]},
                    {"label": "Dulces", "products": [
                        {"id": "torta-nonos", "name": "Torta Nonos", "description": "A base de aguacate hass", "price": "11", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": True, "order": 1, "subheader": "Dulces"},
                        {"id": "enyucado", "name": "Enyucado", "description": "Amasijo a base de yuca y cuajada", "price": "11", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Dulces"},
                        {"id": "mini-waffles-dulces", "name": "Mini Waffles de Pan de Bono Dulce", "description": "4 mini waffles de pan de bono, dorados y suaves, acompañados de salsa de bocadillo como topping", "price": "10", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Dulces"},
                        {"id": "canela-rolls", "name": "Canela Rolls", "description": "Rollos de canela", "price": "10", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 4, "subheader": "Dulces"},
                        {"id": "deditos-queso", "name": "Deditos de Queso", "description": "Deditos de queso", "price": "5.5", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 5, "subheader": "Dulces"},
                    ]},
                ],
            },
            {
                "id": "filtrados", "name": "Filtrados", "icon": "☕",
                "description": "Café de especialidad de temporada +2500 taza",
                "subheaders": [
                    {"label": "Métodos", "products": [
                        {"id": "cold-brew", "name": "Cold Brew", "description": "Extracción en frío", "price": "8", "price_small": "15", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Métodos"},
                        {"id": "aeropress", "name": "Aeropress", "description": "Aeropress", "price": "8", "price_small": "15", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Métodos"},
                        {"id": "prensa-francesa", "name": "Prensa Francesa", "description": "Prensa francesa", "price": "8", "price_small": "15", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Métodos"},
                        {"id": "cono-v60", "name": "Cono V60", "description": "Cono V60", "price": "8", "price_small": "15", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 4, "subheader": "Métodos"},
                        {"id": "sifon-japones", "name": "Sifón Japonés", "description": "Sifón japonés", "price": "15", "price_small": "21", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 5, "subheader": "Métodos"},
                        {"id": "chemex", "name": "Chemex", "description": "Chemex", "price": "8", "price_small": "15", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 6, "subheader": "Métodos"},                    ]},
                ],
            },
            {
                "id": "bebidas-calientes", "name": "Bebidas Calientes", "icon": "☕",
                "description": "Con y sin café",
                "subheaders": [
                    {"label": "Con Café", "products": [
                        {"id": "espresso", "name": "Espresso", "description": "Café espresso puro", "price": "6", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Con Café"},
                        {"id": "espresso-doble", "name": "Espresso Doble", "description": "Doble de espresso", "price": "6.5", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Con Café"},
                        {"id": "americano", "name": "Americano", "description": "Espresso con agua caliente", "price": "6.5", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Con Café"},
                        {"id": "americano-doble", "name": "Americano Doble", "description": "Doble de americano", "price": "7", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 4, "subheader": "Con Café"},
                        {"id": "latte", "name": "Latte", "description": "Espresso con leche vaporizada", "price": "9", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 5, "subheader": "Con Café"},
                        {"id": "mocaccino", "name": "Mocaccino", "description": "Espresso con chocolate y leche", "price": "12", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 6, "subheader": "Con Café"},
                        {"id": "irlandes", "name": "Irlandés", "description": "Café irlandés", "price": "14", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 7, "subheader": "Con Café"},
                        {"id": "campesino", "name": "Campesino", "description": "Café campesino tradicional", "price": "9", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 8, "subheader": "Con Café"},
                        {"id": "macchiato", "name": "Macchiato", "description": "Espresso con un toque de leche", "price": "8", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 9, "subheader": "Con Café"},
                        {"id": "matcha-latte", "name": "Matcha Latte 🍵", "description": "Matcha latte cremoso con leche vaporizada — edición especial Nonos", "price": "10", "price_small": "12", "image": "", "badge": "Nuevo", "badge_type": "gold", "featured": True, "order": 10, "subheader": "Con Café"},
                    ]},
                    {"label": "Sin Café", "products": [
                        {"id": "inf-frutos-rojos", "name": "Inf. Frutos Rojos", "description": "Infusión de frutos rojos", "price": "9", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Sin Café"},
                        {"id": "inf-frutos-amarillos", "name": "Inf. Frutos Amarillos", "description": "Infusión de frutos amarillos", "price": "9", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Sin Café"},
                        {"id": "te-chai-caliente", "name": "Té Chai Caliente", "description": "Té chai tradicional caliente", "price": "12", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Sin Café"},
                        {"id": "te-chai-almendras", "name": "Té Chai en Bebida de Almendras", "description": "Té chai preparado con bebida de almendras", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 4, "subheader": "Sin Café"},
                        {"id": "chocolate", "name": "Chocolate", "description": "Chocolate caliente tradicional", "price": "10", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 5, "subheader": "Sin Café"},
                        {"id": "chocolate-masmelos", "name": "Chocolate con Masmelos", "description": "Chocolate caliente con masmelos", "price": "12", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 6, "subheader": "Sin Café"},
                        {"id": "milo-caliente", "name": "Milo Caliente", "description": "Milo caliente tradicional", "price": "10", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 7, "subheader": "Sin Café"},
                        {"id": "tradicional", "name": "Tradicional", "description": "Bebida tradicional de la casa", "price": "9", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 8, "subheader": "Sin Café"},
                        {"id": "bebida-almendras", "name": "Con Bebida de Almendras", "description": "Bebida caliente preparada con bebida de almendras", "price": "12", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 9, "subheader": "Sin Café"},
                        {"id": "con-caramelo", "name": "Con Caramelo", "description": "Bebida caliente con caramelo", "price": "12", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 10, "subheader": "Sin Café"},
                        {"id": "con-baileys", "name": "Con Baileys", "description": "Bebida caliente con Baileys", "price": "13", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 11, "subheader": "Sin Café"},
                    ]},
                ],
            },
            {
                "id": "bebidas-frias", "name": "Bebidas Frías", "icon": "🧊",
                "description": "Refrescantes y frías",
                "subheaders": [
                    {"label": "Con Café", "products": [
                        {"id": "granizado-cafe", "name": "Granizado de Café", "description": "Café granizado", "price": "14", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Con Café"},
                        {"id": "granizado-baileys", "name": "Granizado de Café con Baileys", "description": "Café granizado con Baileys", "price": "18", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Con Café"},
                        {"id": "latte-frio", "name": "Latte Frío", "description": "Latte servido frío", "price": "11", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Con Café"},
                        {"id": "latte-frio-almendras", "name": "Latte Frío en Bebida de Almendras", "description": "Latte frío preparado con bebida de almendras", "price": "14", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 4, "subheader": "Con Café"},
                        {"id": "affogato", "name": "Affogato", "description": "Espresso sobre helado", "price": "11", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 5, "subheader": "Con Café"},
                        {"id": "citrica-cafe", "name": "Cítrica de Café", "description": "Bebida cítrica con café", "price": "13", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 6, "subheader": "Con Café"},
                        {"id": "iced-caramel-macchiato", "name": "Iced Caramel Macchiato", "description": "Macchiato frío con caramelo", "price": "14", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 7, "subheader": "Con Café"},
                        {"id": "nevado-cafe", "name": "Nevado de Café", "description": "Nevado con base de café", "price": "16", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 8, "subheader": "Con Café"},
                    ]},
                    {"label": "Sin Café", "products": [
                        {"id": "malteada-oreo", "name": "Malteada de Oreo", "description": "Malteada cremosa de Oreo", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Sin Café"},
                        {"id": "malteada-vainilla", "name": "Malteada de Vainilla", "description": "Malteada cremosa de vainilla", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Sin Café"},
                        {"id": "te-chai-frio", "name": "Té Chai Frío", "description": "Té chai servido frío", "price": "14", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Sin Café"},
                        {"id": "te-chai-frio-almendras", "name": "Té Chai en Bebida de Almendras", "description": "Té chai frío con bebida de almendras", "price": "17", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 4, "subheader": "Sin Café"},
                        {"id": "milo-frio", "name": "Milo Frío", "description": "Milo servido frío", "price": "13", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 5, "subheader": "Sin Café"},
                        {"id": "citrica", "name": "Cítrica", "description": "Bebida cítrica refrescante", "price": "12", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 6, "subheader": "Sin Café"},
                        {"id": "citrica-soda", "name": "Cítrica en Soda", "description": "Bebida cítrica con soda", "price": "13", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 7, "subheader": "Sin Café"},
                        {"id": "soda-frutos-amarillos", "name": "Soda de Frutos Amarillos", "description": "Soda con frutos amarillos", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 8, "subheader": "Sin Café"},
                        {"id": "soda-frutos-rojos", "name": "Soda de Frutos Rojos", "description": "Soda con frutos rojos", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 9, "subheader": "Sin Café"},
                        {"id": "limonada-hierbabuena", "name": "Limonada de Hierbabuena", "description": "Limonada natural con hierbabuena", "price": "13", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 10, "subheader": "Sin Café"},
                        {"id": "limonada-coco", "name": "Limonada de Coco", "description": "Limonada con leche de coco", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 11, "subheader": "Sin Café"},
                        {"id": "lulada", "name": "Lulada", "description": "Lulada tradicional valluna", "price": "13", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 12, "subheader": "Sin Café"},
                    ]},
                ],
            },
            {
                "id": "licores-otras-bebidas", "name": "Licores - Otras Bebidas", "icon": "🍺",
                "description": "Gaseosas, aguas, vinos y cervezas",
                "subheaders": [
                    {"label": "Gaseosas", "products": [
                        {"id": "coca-cola-original", "name": "Coca Cola Original", "description": "Gaseosa Coca Cola original", "price": "6", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Gaseosas"},
                        {"id": "coca-cola-zero", "name": "Coca Cola Zero", "description": "Gaseosa Coca Cola zero", "price": "6", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Gaseosas"},
                        {"id": "soda", "name": "Soda", "description": "Soda", "price": "6", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Gaseosas"},
                    ]},
                    {"label": "Aguas", "products": [
                        {"id": "agua-sin-gas", "name": "Agua sin Gas", "description": "Agua natural sin gas", "price": "5", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Aguas"},
                        {"id": "agua-con-gas", "name": "Agua con Gas", "description": "Agua con gas", "price": "6", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Aguas"},
                    ]},
                    {"label": "Vinos", "products": [
                        {"id": "vino-tinto-botella", "name": "Botella de Vino Tinto", "description": "Botella de vino tinto", "price": "65", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Vinos"},
                        {"id": "vino-tinto-copa", "name": "Copa de Vino Tinto", "description": "Copa de vino tinto", "price": "15", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Vinos"},
                        {"id": "vino-verano-copa", "name": "Copa de Vino de Verano", "description": "Copa de vino de verano", "price": "18", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Vinos"},
                    ]},
                    {"label": "Cervezas", "products": [
                        {"id": "corona", "name": "Corona", "description": "Cerveza Corona", "price": "10", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 1, "subheader": "Cervezas"},
                        {"id": "stella-artois", "name": "Stella Artois", "description": "Cerveza Stella Artois", "price": "10", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 2, "subheader": "Cervezas"},
                        {"id": "club-colombia", "name": "Club Colombia Dorada", "description": "Cerveza Club Colombia Dorada", "price": "8", "price_small": "", "image": "", "badge": "", "badge_type": "", "featured": False, "order": 3, "subheader": "Cervezas"},
                    ]},
                ],
            },
        ],
    }

def migrate_json_to_supabase():
    """Migrate existing data.json to Supabase if DB is empty"""
    existing = supabase.table("categories").select("id", count="exact").execute()
    if existing.count and existing.count > 0:
        return
    if DATA_FILE.exists():
        with open(DATA_FILE, encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = default_menu_data()
    save_menu_to_db(data)
    print("  Datos migrados a Supabase")

# ─── Auth Routes ─────────────────────────────

@app.post("/api/auth/register")
def register(req: RegisterRequest):
    existing = supabase.table("users").select("*").eq("email", req.email).execute()
    if existing.data:
        raise HTTPException(400, "El email ya está registrado")
    if len(req.password) < 6:
        raise HTTPException(400, "La contraseña debe tener al menos 6 caracteres")
    user = supabase.table("users").insert({
        "email": req.email,
        "password_hash": hash_password(req.password),
        "name": req.name
    }).execute()
    if not user.data:
        raise HTTPException(500, "Error al crear usuario")
    u = user.data[0]
    token = create_jwt(u["id"], u["email"])
    return {"token": token, "user": {"id": u["id"], "email": u["email"], "name": u["name"]}}

@app.post("/api/auth/login")
def login(req: LoginRequest):
    result = supabase.table("users").select("*").eq("email", req.email).execute()
    if not result.data:
        raise HTTPException(401, "Email o contraseña incorrectos")
    user = result.data[0]
    if not check_password(req.password, user["password_hash"]):
        raise HTTPException(401, "Email o contraseña incorrectos")
    token = create_jwt(user["id"], user["email"])
    return {"token": token, "user": {"id": user["id"], "email": user["email"], "name": user.get("name", "")}}

@app.get("/api/auth/me")
def get_me(current_user: dict = Depends(get_current_user)):
    result = supabase.table("users").select("*").eq("id", current_user["sub"]).execute()
    if not result.data:
        raise HTTPException(404, "Usuario no encontrado")
    u = result.data[0]
    return {"id": u["id"], "email": u["email"], "name": u.get("name", "")}

@app.post("/api/auth/forgot-password")
def forgot_password(req: ForgotPasswordRequest):
    result = supabase.table("users").select("*").eq("email", req.email).execute()
    if not result.data:
        return {"message": "Si el email existe, recibirás un código de verificación"}
    user = result.data[0]
    code = f"{secrets.randbelow(900000) + 100000}"
    expires = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=15)
    supabase.table("password_reset_tokens").insert({
        "user_id": user["id"],
        "token": code,
        "expires_at": expires.isoformat()
    }).execute()
    if RESEND_API_KEY:
        try:
            resend.Emails.send({
                "from": "Nonos Coffee Shop <onboarding@resend.dev>",
                "to": req.email,
                "subject": "Tu código de verificación — Nonos Coffee Shop",
                "html": f"""
                <div style="font-family:sans-serif;max-width:480px;margin:0 auto;">
                    <h2 style="color:#3D5A57;">Nonos Coffee Shop</h2>
                    <p>Solicitaste restablecer tu contraseña. Usa este código en el panel de administración:</p>
                    <div style="background:#E8F4E6;border-radius:16px;padding:24px;text-align:center;margin:20px 0;font-size:40px;letter-spacing:12px;font-weight:700;color:#083028;font-family:monospace;">{code}</div>
                    <p style="color:#5A7A77;font-size:13px;">El código expira en 15 minutos. Si no solicitaste esto, ignora este mensaje.</p>
                </div>
                """
            })
        except Exception as e:
            print(f"  Error sending email: {e}")
    return {"message": "Si el email existe, recibirás un código de verificación"}

@app.post("/api/auth/verify-reset-code")
def verify_reset_code(req: VerifyResetCodeRequest):
    if len(req.new_password) < 6:
        raise HTTPException(400, "La contraseña debe tener al menos 6 caracteres")
    result = supabase.table("password_reset_tokens").select("*, users!inner(*)").eq("token", req.code).execute()
    if not result.data:
        raise HTTPException(400, "Código inválido")
    token_data = result.data[0]
    if token_data["users"]["email"] != req.email:
        raise HTTPException(400, "Código inválido")
    if token_data.get("used"):
        raise HTTPException(400, "Código ya utilizado")
    expires = token_data["expires_at"]
    if isinstance(expires, str):
        expires = datetime.datetime.fromisoformat(expires.replace("Z", "+00:00"))
    if expires < datetime.datetime.now(datetime.timezone.utc):
        raise HTTPException(400, "El código ha expirado")
    supabase.table("users").update({"password_hash": hash_password(req.new_password)}).eq("id", token_data["user_id"]).execute()
    supabase.table("password_reset_tokens").update({"used": True}).eq("id", token_data["id"]).execute()
    return {"message": "Contraseña actualizada exitosamente"}

# ─── Menu Routes ─────────────────────────────

@app.get("/api/menu")
def get_menu():
    try:
        return get_menu_from_db()
    except Exception as e:
        print(f"  DB error, falling back to JSON: {e}")
        if DATA_FILE.exists():
            with open(DATA_FILE, encoding="utf-8") as f:
                return json.load(f)
        return default_menu_data()

@app.post("/api/menu")
def update_menu(data: dict, current_user: dict = Depends(get_current_user)):
    try:
        save_menu_to_db(data)
    except Exception as e:
        print(f"  DB error: {e}")
        try:
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except OSError:
            pass
    return {"status": "ok", "message": "Menú actualizado"}

@app.post("/api/upload")
async def upload_image(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    if not file.content_type.startswith("image/"):
        raise HTTPException(400, "Solo imágenes")
    ext = file.filename.split(".")[-1] if "." in file.filename else "jpg"
    filename = f"{uuid.uuid4()}.{ext}"
    content = await file.read()
    # Also save locally as fallback
    (IMAGES_DIR / filename).write_bytes(content)
    # Upload to Supabase Storage if service key is configured
    if SUPABASE_SERVICE_KEY:
        try:
            storage = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY).storage
            storage.from_(STORAGE_BUCKET).upload(
                path=filename,
                file=content,
                file_options={"content-type": file.content_type}
            )
            public_url = f"{SUPABASE_URL}/storage/v1/object/public/{STORAGE_BUCKET}/{filename}"
            return {"url": public_url}
        except Exception:
            pass
    return {"url": f"/images/{filename}"}

@app.delete("/api/images/{filename}")
def delete_image(filename: str, current_user: dict = Depends(get_current_user)):
    filepath = IMAGES_DIR / filename
    if filepath.exists():
        filepath.unlink()
    if SUPABASE_SERVICE_KEY:
        try:
            storage = create_client(SUPABASE_URL, SUPABASE_SERVICE_KEY).storage
            storage.from_(STORAGE_BUCKET).remove([filename])
        except Exception:
            pass
    return {"status": "ok"}

@app.post("/api/reset")
def reset_menu(current_user: dict = Depends(get_current_user)):
    data = default_menu_data()
    try:
        save_menu_to_db(data)
    except:
        pass
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except OSError:
        pass
    return {"status": "ok", "message": "Menú restaurado a valores iniciales"}

# ─── Static Pages ────────────────────────────

@app.get("/admin", response_class=HTMLResponse)
def admin_panel():
    return (BASE_DIR / "admin.html").read_text(encoding="utf-8")

@app.get("/", response_class=HTMLResponse)
def public_catalog():
    return (BASE_DIR / "index.html").read_text(encoding="utf-8")

if IMAGES_DIR.exists():
    app.mount("/images", StaticFiles(directory=str(IMAGES_DIR)), name="images")

# ─── Main ────────────────────────────────────
if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    print("=" * 55)
    print("  Nonos Coffee Shop -- CMS Server v2")
    print("  Admin:  http://localhost:9090/admin")
    print("  Menu:   http://localhost:9090/")
    print("  API:    http://localhost:9090/api/menu")
    print("  Auth:   http://localhost:9090/api/auth/login")
    print("=" * 55)
    uvicorn.run(app, host="0.0.0.0", port=9090)
