"""
Genera reportes/index.json: la lista de reportes publicados que muestra la
sección "Reportes" de la web.

Para publicar un reporte basta con subir el archivo (PDF, Excel, Word,
PowerPoint, CSV o ZIP) a la carpeta reportes/ del repositorio. Este script
corre solo (GitHub Actions) cada vez que cambia esa carpeta.

Convención de nombre (opcional pero recomendada):
    AAAA-MM-DD Título del reporte.pdf
    -> fecha 2026-09-30, título "Título del reporte"
Si el nombre no empieza con una fecha, se usa la fecha en que se subió.

Descripciones (opcional): reportes/descripciones.json
    {"2026-09-30 Título del reporte.pdf": "Texto corto que aparece debajo del título."}

Uso:
    python scripts/build_reportes.py
"""
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CARPETA = ROOT / "reportes"
SALIDA = CARPETA / "index.json"
DESCRIPCIONES = CARPETA / "descripciones.json"
TIPOS = {
    ".pdf": "PDF", ".xlsx": "Excel", ".xls": "Excel", ".xlsm": "Excel", ".csv": "CSV",
    ".docx": "Word", ".doc": "Word", ".pptx": "PowerPoint", ".ppt": "PowerPoint", ".zip": "ZIP",
}
FECHA = re.compile(r"^(\d{4})[-_.](\d{2})(?:[-_.](\d{2}))?[\s_\-–—.]*")


def fecha_git(ruta: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cs", "--", str(ruta)],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.strip()
        return out or None
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None


def titulo_y_fecha(ruta: Path) -> tuple[str, str]:
    base = ruta.stem
    m = FECHA.match(base)
    fecha = None
    if m:
        y, mo, d = m.group(1), m.group(2), m.group(3) or "01"
        try:
            fecha = date(int(y), int(mo), int(d)).isoformat()
            base = base[m.end():]
        except ValueError:
            pass
    titulo = re.sub(r"[_]+", " ", base).strip(" -–—.") or ruta.stem
    titulo = titulo[0].upper() + titulo[1:]
    return titulo, fecha or fecha_git(ruta) or date.today().isoformat()


def main() -> int:
    CARPETA.mkdir(exist_ok=True)
    descripciones = {}
    if DESCRIPCIONES.exists():
        descripciones = json.loads(DESCRIPCIONES.read_text(encoding="utf-8"))
    reportes = []
    for ruta in sorted(CARPETA.iterdir()):
        if not ruta.is_file() or ruta.suffix.lower() not in TIPOS:
            continue
        titulo, fecha = titulo_y_fecha(ruta)
        reportes.append({
            "archivo": ruta.name,
            "titulo": titulo,
            "fecha": fecha,
            "tipo": TIPOS[ruta.suffix.lower()],
            "kb": round(ruta.stat().st_size / 1024),
            "descripcion": descripciones.get(ruta.name, ""),
        })
    reportes.sort(key=lambda r: (r["fecha"], r["titulo"]), reverse=True)
    SALIDA.write_text(json.dumps(reportes, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"reportes/index.json: {len(reportes)} reporte(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
