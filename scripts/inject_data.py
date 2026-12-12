"""
Inyecta los cubos JSON de ./data/ dentro de tablero/index.html, reemplazando
la línea `const DATA = {...};` existente. También actualiza el año en la
página principal si cambió.

Uso:
    python scripts/inject_data.py
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
TABLERO = ROOT / "tablero" / "index.html"

FILES = [
    "kpis", "serie_mensual", "nivel_gob",
    "departamento_pim", "departamento_ejec",
    "sector_pim", "sector_ejec",
    "funcion_pim", "funcion_ejec",
    "categoria_pim", "categoria_ejec",
    "generica_pim", "generica_ejec",
    "top_pliegos", "top_proyectos",
]


def main() -> int:
    data = {n: json.loads((DATA_DIR / f"{n}.json").read_text(encoding="utf-8")) for n in FILES}
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    html = TABLERO.read_text(encoding="utf-8")
    patron = re.compile(r"^const DATA = .*;$", re.MULTILINE)
    if len(patron.findall(html)) != 1:
        print("No se encontró exactamente una línea `const DATA = ...;` en tablero/index.html", file=sys.stderr)
        return 1
    nuevo = patron.sub(lambda _: f"const DATA = {payload};", html)
    TABLERO.write_text(nuevo, encoding="utf-8")

    # mantener el año fiscal en los textos fijos ("Gasto Diario 2026", "Presupuestal 2026")
    anio = str(data["kpis"]["anio"])
    for ruta in (TABLERO, ROOT / "index.html"):
        texto = ruta.read_text(encoding="utf-8")
        cambiado = re.sub(r"(Gasto Diario|Ejecución Presupuestal|del Perú) (20\d\d)", rf"\g<1> {anio}", texto)
        if cambiado != texto:
            ruta.write_text(cambiado, encoding="utf-8")
    print(f"tablero/index.html actualizado ({TABLERO.stat().st_size / 1024:.1f} KB) "
          f"· corte {data['kpis']['fecha_corte']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
