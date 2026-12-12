"""
Descarga la ejecución presupuestal del MEF (Consulta Amigable — Gasto Diario,
datos abiertos) y genera los cubos agregados (JSON) que alimentan el tablero.

Fuente: https://datosabiertos.mef.gob.pe/dataset/presupuesto-y-ejecucion-de-gasto
Archivo: https://fs.datosabiertos.mef.gob.pe/datastorefiles/<AÑO>-Gasto-Diario.zip
         (~550 MB comprimido, ~8 GB de CSV; el MEF lo actualiza a diario)

Uso:
    python scripts/scrape_mef.py                  # año en curso, descarga y agrega
    python scripts/scrape_mef.py --anio 2026
    python scripts/scrape_mef.py --archivo ruta/al/2026-Gasto-Diario.zip   # sin descargar

Escribe un JSON por vista en ./data/ con la misma estructura que espera el
tablero (tablero/index.html). Luego correr scripts/inject_data.py.

El CSV es demasiado grande para cargarlo en memoria: se lee por bloques y solo
se guardan los agregados.

Notas sobre la data del MEF:
  * PIA y PIM son montos anuales: el MEF los publica en filas con MES_EJE = 0.
    Se suman en todas las filas (en las de MES_EJE > 0 vienen en cero).
  * Certificado, Comprometido, Devengado y Girado son flujos mensuales
    (MES_EJE 1..12) y se suman entre meses para obtener el acumulado.
"""
from __future__ import annotations

import argparse
import email.utils
import json
import sys
import time
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data"
CACHE_DIR = ROOT / ".cache"
URL_BASE = "https://fs.datosabiertos.mef.gob.pe/datastorefiles"
LIMA = timezone(timedelta(hours=-5))

MESES = {
    1: "1. Enero", 2: "2. Febrero", 3: "3. Marzo", 4: "4. Abril", 5: "5. Mayo", 6: "6. Junio",
    7: "7. Julio", 8: "8. Agosto", 9: "9. Setiembre", 10: "10. Octubre", 11: "11. Noviembre",
    12: "12. Diciembre",
}
NIVELES = {"E": "1. GOBIERNO NACIONAL", "R": "2. GOBIERNOS REGIONALES", "M": "3. GOBIERNOS LOCALES"}
NACIONAL = NIVELES["E"]

MONTOS = {
    "MONTO_PIA": "PIA",
    "MONTO_PIM": "PIM",
    "MONTO_CERTIFICADO": "CERTIFICADO",
    "MONTO_COMPROMETIDO": "COMPROMETIDO",
    "MONTO_DEVENGADO": "DEVENGADO",
    "MONTO_GIRADO": "GIRADO",
}
ANUALES = ["PIA", "PIM"]
FLUJOS = ["CERTIFICADO", "COMPROMETIDO", "DEVENGADO", "GIRADO"]

# (columna de código, columna de nombre, ¿quitar ceros a la izquierda?, etiqueta de salida)
DIMENSIONES = [
    ("SECTOR", "SECTOR_NOMBRE", False, "SECTOR"),
    ("PLIEGO", "PLIEGO_NOMBRE", False, "PLIEGO"),
    ("FUNCION", "FUNCION_NOMBRE", True, "FUNCION"),
    ("CATEGORIA_GASTO", "CATEGORIA_GASTO_NOMBRE", True, "CATEGORIA_GTO"),
    ("GENERICA", "GENERICA_NOMBRE", True, "GENERICA"),
    ("DEPARTAMENTO_META", "DEPARTAMENTO_META_NOMBRE", True, "DEPARTAMENTO_META"),
    ("PRODUCTO_PROYECTO", "PRODUCTO_PROYECTO_NOMBRE", True, "PRODUCTO_PROYECTO"),
]
COLUMNAS = (
    ["MES_EJE", "NIVEL_GOBIERNO", "TIPO_ACT_PROY", "SEC_EJEC", "EJECUTORA_NOMBRE",
     "DEPARTAMENTO_EJECUTORA", "DEPARTAMENTO_EJECUTORA_NOMBRE",
     "PROVINCIA_EJECUTORA_NOMBRE", "DISTRITO_EJECUTORA_NOMBRE"]
    + [c for d in DIMENSIONES for c in d[:2]]
    + list(MONTOS)
)

# Cada cubo: (claves, montos, filtro). filtro ∈ {"anual", "mensual"} + opcionales.
CUBOS = {
    "kpis_anual": ([], ANUALES, "anual"),
    "kpis_flujo": ([], FLUJOS, "mensual"),
    "serie_mensual": (["MES", "NIVEL_GOB"], FLUJOS, "mensual"),
    "nivel_gob_anual": (["NIVEL_GOB"], ANUALES, "anual"),
    "nivel_gob_flujo": (["NIVEL_GOB"], FLUJOS, "mensual"),
    "departamento_pim": (["DEPARTAMENTO_META", "NIVEL_GOB"], ["PIM"], "anual"),
    "departamento_ejec": (["DEPARTAMENTO_META", "NIVEL_GOB", "MES"], ["DEVENGADO", "GIRADO"], "mensual"),
    "sector_pim": (["SECTOR"], ["PIM"], "anual_nacional"),
    "sector_ejec": (["SECTOR", "MES"], ["DEVENGADO", "GIRADO"], "mensual_nacional"),
    "funcion_pim": (["FUNCION", "NIVEL_GOB"], ["PIM"], "anual"),
    "funcion_ejec": (["FUNCION", "NIVEL_GOB", "MES"], ["DEVENGADO", "GIRADO"], "mensual"),
    "categoria_pim": (["CATEGORIA_GTO", "NIVEL_GOB"], ["PIM"], "anual"),
    "categoria_ejec": (["CATEGORIA_GTO", "NIVEL_GOB", "MES"], ["DEVENGADO"], "mensual"),
    "generica_pim": (["GENERICA", "NIVEL_GOB"], ["PIM"], "anual"),
    "generica_ejec": (["GENERICA", "NIVEL_GOB", "MES"], ["DEVENGADO"], "mensual"),
    "pliego_anual": (["PLIEGO", "NIVEL_GOB"], ["PIM"], "anual"),
    "pliego_flujo": (["PLIEGO", "NIVEL_GOB"], ["DEVENGADO", "GIRADO"], "mensual"),
    "proyecto_anual": (["PRODUCTO_PROYECTO", "SECTOR", "NIVEL_GOB"], ["PIM"], "anual_proyecto"),
    "proyecto_flujo": (["PRODUCTO_PROYECTO", "SECTOR", "NIVEL_GOB"], ["DEVENGADO"], "mensual_proyecto"),
    # diagnóstico: en qué meses aparece el PIM (debería ser solo en MES_EJE = 0)
    # por distrito donde tiene su sede la entidad (municipalidad distrital y otras ejecutoras)
    "distrito_anual": (["DEP_EJ", "PROV_EJ", "DIST_EJ", "NIVEL_GOB"], ["PIM"], "anual"),
    "distrito_flujo": (["DEP_EJ", "PROV_EJ", "DIST_EJ", "NIVEL_GOB"], ["DEVENGADO"], "mensual"),
    "_pim_por_mes": (["MES_EJE"], ["PIM"], "todo"),
}


def log(msg: str) -> None:
    print(f"[{datetime.now(LIMA):%H:%M:%S}] {msg}", flush=True)


# --------------------------------------------------------------- descarga --
def descargar(anio: int, intentos: int = 5) -> tuple[Path, str | None]:
    """Descarga <anio>-Gasto-Diario.zip (con reintentos y reanudación).

    Devuelve la ruta local y la fecha de última modificación del archivo en el
    servidor del MEF (AAAA-MM-DD, hora de Lima) si el servidor la informa.
    """
    CACHE_DIR.mkdir(exist_ok=True)
    nombre = f"{anio}-Gasto-Diario.zip"
    url = f"{URL_BASE}/{nombre}"
    destino = CACHE_DIR / nombre
    parcial = destino.with_suffix(".zip.part")
    headers = {"User-Agent": "seguimiento-presupuestal/1.0 (+datos abiertos MEF)"}

    fecha_servidor = None
    for intento in range(1, intentos + 1):
        try:
            h = dict(headers)
            ya = parcial.stat().st_size if parcial.exists() else 0
            if ya:
                h["Range"] = f"bytes={ya}-"
            log(f"Descargando {url} (intento {intento}{', reanudando desde ' + format(ya, ',') + ' bytes' if ya else ''})")
            with requests.get(url, headers=h, stream=True, timeout=(30, 300)) as r:
                if r.status_code == 416:  # ya estaba completo
                    break
                r.raise_for_status()
                if r.headers.get("Last-Modified"):
                    lm = email.utils.parsedate_to_datetime(r.headers["Last-Modified"])
                    fecha_servidor = lm.astimezone(LIMA).date().isoformat()
                modo = "ab" if ya and r.status_code == 206 else "wb"
                total = int(r.headers.get("Content-Length", 0)) + (ya if modo == "ab" else 0)
                hecho = ya if modo == "ab" else 0
                t0, ultimo = time.time(), 0.0
                with open(parcial, modo) as f:
                    for bloque in r.iter_content(chunk_size=1 << 20):
                        f.write(bloque)
                        hecho += len(bloque)
                        if time.time() - ultimo > 15:
                            ultimo = time.time()
                            pct = f" ({hecho / total:.0%})" if total else ""
                            log(f"  {hecho / 1e6:,.0f} MB{pct} · {hecho / 1e6 / max(time.time() - t0, 1):.1f} MB/s")
            break
        except (requests.RequestException, OSError) as e:
            log(f"  falló: {e}")
            if intento == intentos:
                raise
            time.sleep(min(60, 5 * 2 ** intento))
    parcial.replace(destino)
    log(f"Descarga completa: {destino.stat().st_size / 1e6:,.0f} MB")
    return destino, fecha_servidor


# ------------------------------------------------------------ agregación --
def etiqueta(codigo: pd.Series, nombre: pd.Series, quitar_ceros: bool) -> pd.Series:
    cod = codigo.fillna("").str.strip()
    if quitar_ceros:
        cod = cod.str.lstrip("0").replace("", "0")
    return cod + ". " + nombre.fillna("").str.strip()


def preparar(bloque: pd.DataFrame) -> pd.DataFrame:
    df = pd.DataFrame(index=bloque.index)
    df["MES_EJE"] = pd.to_numeric(bloque["MES_EJE"], errors="coerce").fillna(-1).astype(int)
    df["MES"] = df["MES_EJE"].map(MESES).fillna("0")
    df["NIVEL_GOB"] = bloque["NIVEL_GOBIERNO"].str.strip().map(NIVELES).fillna("0. SIN NIVEL")
    df["ES_PROYECTO"] = bloque["TIPO_ACT_PROY"].fillna("").str.strip().str.lstrip("0") == "2"
    for cod, nom, quitar, salida in DIMENSIONES:
        df[salida] = etiqueta(bloque[cod], bloque[nom], quitar)
    # En Gobiernos Locales el MEF deja vacíos SECTOR y PLIEGO: se usa el
    # departamento de la ejecutora como "sector" y la municipalidad como "pliego".
    sin_sector = bloque["SECTOR"].fillna("").str.strip() == ""
    if sin_sector.any():
        df.loc[sin_sector, "SECTOR"] = etiqueta(
            bloque.loc[sin_sector, "DEPARTAMENTO_EJECUTORA"], bloque.loc[sin_sector, "DEPARTAMENTO_EJECUTORA_NOMBRE"], True)
    sin_pliego = bloque["PLIEGO"].fillna("").str.strip() == ""
    if sin_pliego.any():
        df.loc[sin_pliego, "PLIEGO"] = etiqueta(
            bloque.loc[sin_pliego, "SEC_EJEC"], bloque.loc[sin_pliego, "EJECUTORA_NOMBRE"], False)
    df["DEP_EJ"] = pd.to_numeric(bloque["DEPARTAMENTO_EJECUTORA"], errors="coerce").fillna(0).astype(int)
    df["PROV_EJ"] = bloque["PROVINCIA_EJECUTORA_NOMBRE"].fillna("").str.strip()
    df["DIST_EJ"] = bloque["DISTRITO_EJECUTORA_NOMBRE"].fillna("").str.strip()
    for col, salida in MONTOS.items():
        df[salida] = pd.to_numeric(bloque[col], errors="coerce").fillna(0.0)
    return df


def filtrar(df: pd.DataFrame, filtro: str) -> pd.DataFrame:
    if filtro == "todo":
        return df
    base, _, extra = filtro.partition("_")
    if base == "mensual":
        df = df[df["MES_EJE"].between(1, 12)]
    # "anual": PIA/PIM se suman en todas las filas (solo son ≠ 0 donde MES_EJE = 0)
    if extra == "nacional":
        df = df[df["NIVEL_GOB"] == NACIONAL]
    elif extra == "proyecto":
        df = df[df["ES_PROYECTO"]]
    return df


class Acumulador:
    def __init__(self):
        self.parciales: dict[str, list[pd.DataFrame]] = {k: [] for k in CUBOS}

    def agregar(self, df: pd.DataFrame) -> None:
        for nombre, (claves, montos, filtro) in CUBOS.items():
            sub = filtrar(df, filtro)
            if claves:
                g = sub.groupby(claves, as_index=False, sort=False)[montos].sum()
            else:
                g = pd.DataFrame([sub[montos].sum()])
            self.parciales[nombre].append(g)
            if len(self.parciales[nombre]) >= 20:
                self.parciales[nombre] = [self._reducir(nombre)]

    def _reducir(self, nombre: str) -> pd.DataFrame:
        claves, montos, _ = CUBOS[nombre]
        todo = pd.concat(self.parciales[nombre], ignore_index=True)
        if not claves:
            return pd.DataFrame([todo[montos].sum()])
        return todo.groupby(claves, as_index=False, sort=False)[montos].sum()

    def resultado(self) -> dict[str, pd.DataFrame]:
        return {k: self._reducir(k) for k in CUBOS}


def leer_csv(ruta: Path, tam_bloque: int):
    """Itera bloques del CSV (dentro del zip o suelto)."""
    opciones = dict(
        usecols=lambda c: c.strip().strip('"').upper() in COLUMNAS,
        dtype=str, chunksize=tam_bloque, encoding="utf-8", encoding_errors="replace",
        low_memory=False,
    )
    if ruta.suffix.lower() == ".zip":
        z = zipfile.ZipFile(ruta)
        csvs = [i for i in z.infolist() if i.filename.lower().endswith(".csv")]
        if not csvs:
            raise SystemExit(f"El zip {ruta} no contiene un CSV")
        info = max(csvs, key=lambda i: i.file_size)
        log(f"Leyendo {info.filename} ({info.file_size / 1e9:.1f} GB sin comprimir)")
        fuente = z.open(info)
    else:
        fuente = open(ruta, "rb")
    with fuente:
        for bloque in pd.read_csv(fuente, **opciones):
            bloque.columns = [c.strip().strip('"').upper() for c in bloque.columns]
            faltan = set(COLUMNAS) - set(bloque.columns)
            if faltan:
                raise SystemExit(f"El MEF cambió el formato: faltan columnas {sorted(faltan)}")
            yield bloque


# ------------------------------------------------------------------ main --
def registros(df: pd.DataFrame, orden: list[str] | None = None) -> list[dict]:
    if orden:
        df = df.sort_values(orden)
    return df.to_dict(orient="records")


def ordenar_mes(df: pd.DataFrame) -> pd.DataFrame:
    return df.assign(_m=df["MES"].str.split(".").str[0].astype(int)).sort_values(["_m"]).drop(columns="_m")


def distritos(c: dict[str, pd.DataFrame]) -> dict:
    """Formato compacto (filas como listas) para que el JSON pese poco."""
    k = ["DEP_EJ", "PROV_EJ", "DIST_EJ", "NIVEL_GOB"]
    d = c["distrito_anual"].merge(c["distrito_flujo"], on=k, how="outer").fillna(0.0)
    d = d[(d["DIST_EJ"] != "") & ((d["PIM"] > 0) | (d["DEVENGADO"] > 0))]
    d = d.sort_values(["DEP_EJ", "PROV_EJ", "DIST_EJ", "NIVEL_GOB"])
    filas = [[int(r.DEP_EJ), r.PROV_EJ, r.DIST_EJ, int(str(r.NIVEL_GOB)[0]), round(r.PIM), round(r.DEVENGADO)]
             for r in d.itertuples(index=False)]
    return {"cols": ["dep", "prov", "dist", "niv", "pim", "dev"], "rows": filas}


def construir(cubos: dict[str, pd.DataFrame], anio: int, fecha_corte: str) -> dict[str, object]:
    c = cubos
    meses = sorted(set(c["serie_mensual"]["MES"]), key=lambda m: int(m.split(".")[0]))
    y, m, d = (int(x) for x in fecha_corte.split("-"))
    bisiesto = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)

    ka, kf = c["kpis_anual"].iloc[0], c["kpis_flujo"].iloc[0]
    kpis = {
        "anio": anio,
        "fecha_corte": fecha_corte,
        "ultimo_mes_con_dato": meses[-1] if meses else None,
        "dia_del_anio": date(y, m, d).timetuple().tm_yday if y == anio else (366 if bisiesto else 365),
        "dias_anio": 366 if bisiesto else 365,
        "pia": float(ka["PIA"]), "pim": float(ka["PIM"]),
        "certificado": float(kf["CERTIFICADO"]), "comprometido": float(kf["COMPROMETIDO"]),
        "devengado": float(kf["DEVENGADO"]), "girado": float(kf["GIRADO"]),
    }

    nivel = c["nivel_gob_anual"].merge(c["nivel_gob_flujo"], on="NIVEL_GOB", how="outer").fillna(0.0)
    pliegos = c["pliego_anual"].merge(c["pliego_flujo"], on=["PLIEGO", "NIVEL_GOB"], how="outer").fillna(0.0)
    pliegos = pliegos[pliegos["PIM"] > 0].sort_values("PIM", ascending=False).head(60)
    k = ["PRODUCTO_PROYECTO", "SECTOR", "NIVEL_GOB"]
    proy = c["proyecto_anual"].merge(c["proyecto_flujo"], on=k, how="outer").fillna(0.0)
    proy = proy[proy["PIM"] > 0].sort_values("PIM", ascending=False).head(60)

    return {
        "kpis": kpis,
        "serie_mensual": registros(ordenar_mes(c["serie_mensual"].sort_values("NIVEL_GOB"))),
        "nivel_gob": registros(nivel, ["NIVEL_GOB"]),
        "departamento_pim": registros(c["departamento_pim"], ["DEPARTAMENTO_META", "NIVEL_GOB"]),
        "departamento_ejec": registros(c["departamento_ejec"], ["DEPARTAMENTO_META", "NIVEL_GOB", "MES"]),
        "sector_pim": registros(c["sector_pim"], ["SECTOR"]),
        "sector_ejec": registros(c["sector_ejec"], ["SECTOR", "MES"]),
        "funcion_pim": registros(c["funcion_pim"], ["FUNCION", "NIVEL_GOB"]),
        "funcion_ejec": registros(c["funcion_ejec"], ["FUNCION", "NIVEL_GOB", "MES"]),
        "categoria_pim": registros(c["categoria_pim"], ["CATEGORIA_GTO", "NIVEL_GOB"]),
        "categoria_ejec": registros(c["categoria_ejec"], ["CATEGORIA_GTO", "NIVEL_GOB", "MES"]),
        "generica_pim": registros(c["generica_pim"], ["GENERICA", "NIVEL_GOB"]),
        "generica_ejec": registros(c["generica_ejec"], ["GENERICA", "NIVEL_GOB", "MES"]),
        "top_pliegos": registros(pliegos),
        "top_proyectos": registros(proy),
        "distrito": distritos(c),
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--anio", type=int, default=datetime.now(LIMA).year)
    p.add_argument("--archivo", type=Path, help="zip o CSV ya descargado (omite la descarga)")
    p.add_argument("--fecha-corte", help="AAAA-MM-DD (por defecto: fecha del archivo en el MEF, o hoy)")
    p.add_argument("--bloque", type=int, default=500_000, help="filas por bloque de lectura")
    a = p.parse_args(argv)

    if a.archivo:
        ruta, fecha_servidor = a.archivo, None
    else:
        ruta, fecha_servidor = descargar(a.anio)
    fecha_corte = a.fecha_corte or fecha_servidor or datetime.now(LIMA).date().isoformat()

    acc, filas, t0 = Acumulador(), 0, time.time()
    for bloque in leer_csv(ruta, a.bloque):
        acc.agregar(preparar(bloque))
        filas += len(bloque)
        log(f"  {filas:,} filas procesadas ({time.time() - t0:,.0f} s)")
    if not filas:
        raise SystemExit("El archivo no tiene filas")
    cubos = acc.resultado()

    pim_mes = cubos.pop("_pim_por_mes").set_index("MES_EJE")["PIM"]
    if pim_mes.sum() and pim_mes.drop(index=0, errors="ignore").sum() > 0.01 * pim_mes.sum():
        log("ADVERTENCIA: el PIM aparece en filas con MES_EJE > 0; revisar si el MEF cambió el formato.")
        log(pim_mes.to_string())

    datos = construir(cubos, a.anio, fecha_corte)
    OUT_DIR.mkdir(exist_ok=True)
    for nombre, obj in datos.items():
        ruta_json = OUT_DIR / f"{nombre}.json"
        ruta_json.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        log(f"  -> data/{nombre}.json ({ruta_json.stat().st_size / 1024:.1f} KB)")
    k = datos["kpis"]
    log(f"Listo: {filas:,} filas · PIM S/ {k['pim'] / 1e9:,.1f} mil millones · "
        f"devengado {k['devengado'] / k['pim']:.1%} · corte {fecha_corte}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
