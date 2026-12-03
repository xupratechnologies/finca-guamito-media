#!/usr/bin/env python3
"""publicar_videos.py — manda el video del dia a TikTok y YouTube.

Instagram quedo restringido el 2026-12-03, asi que los videos salen a diario
por TikTok (@fincaelguamito) y YouTube (Finca El Guamito). Se publican a
traves de Revid, que tiene las dos cuentas conectadas: aqui solo se le pasa
la URL publica del video (GitHub Pages) y la hora.

La cola es videos.yaml (una fila por dia). No se publica "ahora": se PROGRAMA
en Revid para las 17:00 de Miami de su fecha, y con dias de adelanto. Asi un
cron de GitHub que arranque tarde o se salte un dia no cambia la hora ni deja
un dia mudo. Lo ya programado se anota en videos_enviados.yaml para no
mandarlo dos veces.

Uso:
  python publicar_videos.py                 # programa hoy y los 2 dias siguientes
  python publicar_videos.py --dry-run       # muestra lo que mandaria
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import yaml

RAIZ = os.path.dirname(os.path.abspath(__file__))
COLA = os.path.join(RAIZ, "videos.yaml")
ENVIADOS = os.path.join(RAIZ, "videos_enviados.yaml")
ZONA = ZoneInfo("America/New_York")
HORA = 17
API = "https://www.revid.ai/api/public/v3/add-to-queue"
# Cloudflare rechaza el User-Agent por defecto de urllib (403, error 1010).
AGENTE = "finca-guamito-publicador/1.0"
# Ids de las cuentas conectadas en Revid (no son secretos).
TIKTOK_ID = "3df29170-9a95-5e73-93e6-c0ea5bfc047b"
YOUTUBE_ID = "115419625049550029870"
MINIMO_FUTURAS = 2


def cargar(ruta, defecto):
    if not os.path.exists(ruta):
        return defecto
    with open(ruta, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or defecto


def esperar_url(url, intentos=40):
    """Pages tarda en servir lo recien empujado: se espera hasta 10 minutos."""
    for i in range(intentos):
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": AGENTE})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status == 200:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        if i < intentos - 1:
            time.sleep(15)
    return False


def textos(fila):
    caption = " ".join(str(fila["caption"]).strip().split("\n\n")[0].split())
    cuerpo = "\n\n".join(" ".join(p.split()) for p in str(fila["caption"]).strip().split("\n\n"))
    tags = " ".join("#" + h for h in fila.get("hashtags") or [])
    titulo_yt = f"{caption.rstrip('.')} | Finca El Guamito"
    if len(titulo_yt) > 100:
        titulo_yt = caption[:100]
    return {
        "tiktok": f"{cuerpo}\n\n{tags}".strip(),
        "yt_titulo": titulo_yt,
        "yt_descripcion": f"{cuerpo}\n\n{tags} #shorts".strip(),
    }


def programar(key, url, cuando, t):
    cuerpo = {
        "videoUrl": url,
        "scheduledTime": cuando.isoformat(timespec="seconds"),
        "tiktok": {"id": TIKTOK_ID, "title": t["tiktok"],
                   "privacy_level": "PUBLIC_TO_EVERYONE"},
        "youtube": {"id": YOUTUBE_ID, "title": t["yt_titulo"],
                    "description": t["yt_descripcion"]},
    }
    req = urllib.request.Request(
        API, data=json.dumps(cuerpo).encode("utf-8"), method="POST",
        headers={"key": key, "Content-Type": "application/json", "User-Agent": AGENTE})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}"
    except (urllib.error.URLError, OSError) as e:
        return None, str(e)
    if not d.get("success") or not d.get("contentId"):
        return None, json.dumps(d)[:300]
    return d["contentId"], None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hoy", default=None, help="AAAA-MM-DD (por defecto, hoy en Miami)")
    ap.add_argument("--dias", type=int, default=2, help="dias de adelanto a programar")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    ahora = dt.datetime.now(ZONA)
    hoy = dt.date.fromisoformat(a.hoy) if a.hoy else ahora.date()
    base = os.environ.get("FINCA_PAGES_BASE_URL", "").strip().rstrip("/")
    key = os.environ.get("REVID_API_KEY", "").strip()
    if not base:
        sys.exit("falta FINCA_PAGES_BASE_URL")
    if not key and not a.dry_run:
        sys.exit("falta REVID_API_KEY")

    cola = sorted(cargar(COLA, []), key=lambda f: str(f["fecha"]))
    enviados = cargar(ENVIADOS, {})
    fallos = 0

    for fila in cola:
        fecha = dt.date.fromisoformat(str(fila["fecha"]))
        if not (hoy <= fecha <= hoy + dt.timedelta(days=a.dias)):
            continue
        if str(fecha) in enviados:
            continue
        ruta = fila.get("video") or f"reels/{fecha}.mp4"
        if not os.path.exists(os.path.join(RAIZ, ruta)):
            print(f"::error::{fecha}: falta {ruta} en el repo")
            fallos += 1
            continue
        url = f"{base}/{ruta}"
        cuando = dt.datetime(fecha.year, fecha.month, fecha.day, HORA, tzinfo=ZONA)
        if cuando < ahora + dt.timedelta(minutes=5):
            # La hora ya paso (corrida tardia): que salga enseguida, no manana.
            cuando = ahora + dt.timedelta(minutes=10)
        t = textos(fila)
        print(f"{fecha}: {ruta} -> {cuando:%F %H:%M %Z} | {t['yt_titulo']}")
        if a.dry_run:
            continue
        if not esperar_url(url):
            print(f"::error::{fecha}: Pages no sirve {url}")
            fallos += 1
            continue
        cid, error = programar(key, url, cuando, t)
        if error:
            print(f"::error::{fecha}: Revid rechazo el video: {error}")
            fallos += 1
            continue
        enviados[str(fecha)] = {"contentId": cid,
                                "hora": cuando.isoformat(timespec="seconds")}
        print(f"  programado: {cid}")
        # Se guarda tras cada envio: si el siguiente falla, este no se repite.
        with open(ENVIADOS, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("# Lo escribe publicar_videos.py: videos ya programados en Revid.\n")
            yaml.safe_dump(enviados, fh, allow_unicode=True, sort_keys=True)

    # Sin esto la cola se agota en verde y las cuentas se quedan mudas.
    futuras = [f for f in cola if dt.date.fromisoformat(str(f["fecha"])) > hoy]
    if len(futuras) < MINIMO_FUTURAS:
        print(f"::error::Quedan {len(futuras)} videos en la cola. "
              f"El editor automatico no esta dejando videos nuevos.")
        fallos += 1
    else:
        print(f"cola ok: {len(futuras)} videos pendientes, hasta {futuras[-1]['fecha']}")
    sys.exit(1 if fallos else 0)


if __name__ == "__main__":
    main()
