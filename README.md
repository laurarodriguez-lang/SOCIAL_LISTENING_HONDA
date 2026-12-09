# Tablero de social listening: Honda × Casa Manglar

Tablero en una sola página (`index.html`) con tres vistas: muestra total, Honda y Honda vs. competencia.

## Cómo se actualiza
No hay que subir datos. Al abrirse, la página lee la pestaña **Muestra Total** del Google Sheet
"Social Listening Conversación Honda" a través del Apps Script (`doGet`) y calcula todo en el navegador.
Para actualizar el tablero: cargar menciones en la hoja y recargar la página.

## Si cambia el script
Editar la constante `ENDPOINT` dentro de `index.html` (se busca por `script.google.com`).
La implementación del script debe tener acceso "Cualquier persona".

## Publicar con GitHub Pages
Settings → Pages → Source: Deploy from a branch → `main` / `(root)`.
