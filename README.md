# ☕ Nonos Coffee Shop — CMS Digital

Sistema de gestión de menú digital para **Nonos Coffee Shop**.  
Panel de administración + menú público sincronizados en tiempo real.

## 🚀 Stack

- **Backend:** FastAPI (Python)
- **Frontend:** HTML + CSS + JS vanilla
- **Datos:** JSON local (no requiere base de datos)
- **Despliegue:** localhost.run / Railway / Render

## 📁 Estructura

```
catalogo-nonos/
├── server.py          # Backend FastAPI (API REST)
├── index.html         # Menú público (carga dinámica)
├── admin.html         # Panel de administración CRUD
├── data.json          # Datos del menú (productos, categorías)
├── init_data.py       # Generador de datos iniciales
├── images/            # Imágenes subidas desde el admin
├── README.md          # Este archivo
└── .gitignore
```

## 🌐 Endpoints

| Ruta | Método | Descripción |
|------|--------|-------------|
| `/` | GET | Menú público |
| `/admin` | GET | Panel de administración |
| `/api/menu` | GET | Obtener menú completo (JSON) |
| `/api/menu` | POST | Guardar cambios en el menú |
| `/api/upload` | POST | Subir imagen de producto |
| `/api/images/{name}` | DELETE | Eliminar imagen |
| `/api/reset` | POST | Restaurar datos de fábrica |

## ⚙️ Admin Panel

El panel permite:
- ➕ Agregar productos con nombre, precio, descripción, imagen, badge
- ✏️ Editar productos existentes
- 🗑️ Eliminar productos
- 🖼️ Subir imágenes con preview
- ⭐ Marcar productos como destacados
- 📂 Asignar a categorías y subcategorías
- ⚙️ Configurar nombre del negocio, WhatsApp, Instagram, moneda

## 🚀 Despliegue rápido

```bash
pip install fastapi uvicorn
cd catalogo-nonos
python3 init_data.py   # Generar data.json inicial
python3 server.py      # Iniciar servidor en :9090
```

Para exponer públicamente:
```bash
ssh -R 80:localhost:9090 nokey@localhost.run
```

## 🧑‍🍳 Nonos Coffee Shop

*El espacio ideal para parchar, trabajar o leer en la ciudad ☕✨*
