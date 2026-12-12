# Presupuesto Público — Daniel Vidarte García

Página de una sola pieza: portada/autor → marco normativo (DL 1440) → tablero de seguimiento de la ejecución del gasto público peruano (datos abiertos del MEF, Consulta Amigable — Gasto Diario) → reportes descargables → servicios → contacto. Publicada en:

**https://seguimiento-presupuestal.vidartegarcia.com/**

## Qué hay en este repositorio

- `index.html` — la página completa (portada, DL 1440, y el tablero incrustado por `<iframe>`). Esto es lo que carga la URL raíz.
- `assets/*.jpg` — fotos de la portada.
- `tablero/index.html` — el tablero en sí: un archivo HTML/CSS/JS autocontenido (los datos ya están incrustados adentro como JSON; no depende de ningún backend). Se puede abrir solo (`/tablero/`) o incrustado dentro de `index.html`.
- `CNAME` — le dice a GitHub Pages que este sitio responde en `seguimiento-presupuestal.vidartegarcia.com`. No borrar.
- `build_dashboard_data.py` — lee el parquet crudo del MEF y genera los cubos agregados (`data/*.json`).
- `inject_data.py` — inyecta esos cubos dentro de la plantilla y genera `tablero/index.html`.

Los archivos originales del MEF (`ppto_mef.parquet`, ~260 MB) y la plantilla fuente (`dashboard_template.html`) **no viven aquí** — son demasiado grandes para un repo de git y no hace falta publicarlos. Viven en el proyecto local ("Seguimiento Presupuestal 2026").

## Actualización automática de los datos (scraper)

El workflow **Actualizar datos del MEF** (`.github/workflows/actualizar-datos.yml`) corre solo **cada lunes a las 6:00 a. m. (hora de Lima)**:

1. `scripts/scrape_mef.py` descarga `https://fs.datosabiertos.mef.gob.pe/datastorefiles/<AÑO>-Gasto-Diario.zip` (~550 MB, ~8 GB de CSV), lo lee por bloques y genera los agregados en `data/*.json`.
2. `scripts/inject_data.py` mete esos agregados en `tablero/index.html`.
3. Si cambió algo, hace commit ("Datos MEF al AAAA-MM-DD") y GitHub Pages redespliega.

Para correrlo a mano: pestaña **Actions → Actualizar datos del MEF → Run workflow** (se puede indicar el año).

En local:

```bash
pip install -r scripts/requirements.txt
python scripts/scrape_mef.py            # o --archivo ruta/al/2026-Gasto-Diario.zip
python scripts/inject_data.py
```

`build_dashboard_data.py` e `inject_data.py` de la raíz son el flujo anterior (parquet generado con R en el proyecto local); siguen funcionando pero ya no hacen falta.

## Cómo publicar un reporte

1. En GitHub, entra a la carpeta `reportes/` → **Add file → Upload files** y sube el PDF/Excel/Word/PowerPoint.
2. Nómbralo así: `AAAA-MM-DD Título del reporte.pdf` (ej. `2026-12-01 Ejecución al cierre de noviembre.pdf`). La fecha y el título se toman del nombre.
3. Opcional: agrega una descripción en `reportes/descripciones.json`: `{"2026-12-01 Ejecución al cierre de noviembre.pdf": "Texto corto."}`.

El workflow **Actualizar lista de reportes** regenera `reportes/index.json` y el reporte aparece en la sección "Reportes" en uno o dos minutos. Para quitar uno, bórralo de la carpeta.

## Contacto (formulario, WhatsApp, LinkedIn)

Al final de `index.html` está el bloque `const CONTACTO = {...}`:

- `email`: correo que recibe las consultas.
- `whatsapp`: número con código de país, solo dígitos (ej. `51987654321`). Vacío = no se muestra el botón.
- `linkedin`: URL del perfil. Vacío = no se muestra.
- `formEndpoint`: URL de [Formspree](https://formspree.io) (plan gratuito, 50 mensajes/mes) para recibir los mensajes del formulario directo en tu correo. Vacío = el formulario abre el programa de correo del visitante con el mensaje ya escrito.

## Enlace a Power BI

La sección "Tablero" también enlaza a un reporte de Power BI más profundo (análisis del PIA, eficiencia por entidad, mapa) publicado con "Publicar en la web (público)". Si se vuelve a publicar esa URL cambia — hay que actualizar el `href` de `#pbiLink` en `index.html`.
