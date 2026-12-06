#!/usr/bin/env python3
"""publicar_videos.py — manda el video del dia a TikTok y YouTube.

Instagram quedo restringido el 2026-12-03, asi que los videos salen a diario
por TikTok (@fincaelguamito) y YouTube (Finca El Guamito). Se publican a
traves de Revid, que tiene las dos cuentas conectadas: aqui solo se le pasa
la URL publica del video (GitHub Pages) y la hora.

La cola es videos.yaml: dos filas por dia, con `hora: 11` y `hora: 18` de
Miami (las filas sin `hora` son la tanda vieja de las 17:00). No se publica
"ahora": se PROGRAMA en Revid para esa hora, y con dias de adelanto. Asi un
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
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

import yaml

RAIZ = os.path.dirname(os.path.abspath(__file__))
COLA = os.path.join(RAIZ, "videos.yaml")
ENVIADOS = os.path.join(RAIZ, "videos_enviados.yaml")
ZONA = ZoneInfo("America/New_York")
HORA_VIEJA = 17     # filas sin `hora`: la tanda del 3 al 16 de diciembre
HORA_MANANA = 11
DIAS_GUARDADOS = 7  # los videos ya publicados se borran pasado este plazo
# La ruta v3 responde 307 hacia la v2 y urllib no sigue un POST redirigido:
# el 2026-12-04 el primer envio fallo por eso. Se llama a la v2 directamente y,
# por si la mueven otra vez, se sigue una redireccion a mano.
API = "https://www.revid.ai/api/public/v2/add-to-queue"
# Cloudflare rechaza el User-Agent por defecto de urllib (403, error 1010).
AGENTE = "finca-guamito-publicador/1.0"
# Ids de las cuentas conectadas en Revid (no son secretos).
TIKTOK_ID = "3df29170-9a95-5e73-93e6-c0ea5bfc047b"
YOUTUBE_ID = "115419625049550029870"
MINIMO_FUTURAS = 3


def cargar(ruta, defecto):
    if not os.path.exists(ruta):
        return defecto
    with open(ruta, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or defecto


def hora_de(fila):
    return int(fila.get("hora") or HORA_VIEJA)


def turno_de(fila):
    """Nombre del turno: la fecha, y '-11' detras si es el de la manana."""
    return f"{fila['fecha']}-{HORA_MANANA}" if hora_de(fila) == HORA_MANANA else str(fila["fecha"])


def ruta_de(fila):
    return fila.get("video") or f"reels/{turno_de(fila)}.mp4"


def podar(cola, hoy):
    """Borra de reels/ los videos viejos: a dos por dia el sitio de Pages
    pasaria de su tope de 1 GB en un mes. No toca los que alguna fila reciente
    o futura todavia usa (Revid descarga el video a la hora de publicarlo)."""
    limite = hoy - dt.timedelta(days=DIAS_GUARDADOS)
    en_uso = {os.path.basename(ruta_de(f)) for f in cola
              if dt.date.fromisoformat(str(f["fecha"])) >= limite}
    # Los Reels de Instagram (posts.yaml) tambien salen de reels/.
    for f in cargar(os.path.join(RAIZ, "posts.yaml"), []):
        if str(f.get("tipo")) == "reel" and dt.date.fromisoformat(str(f["fecha"])) >= limite:
            en_uso.add(os.path.basename(str(f.get("video") or f"reels/{f['fecha']}.mp4")))
    carpeta = os.path.join(RAIZ, "reels")
    for nombre in sorted(os.listdir(carpeta)) if os.path.isdir(carpeta) else []:
        try:
            fecha = dt.date.fromisoformat(nombre[:10])
        except ValueError:
            continue
        if nombre.endswith(".mp4") and fecha < limite and nombre not in en_uso:
            os.remove(os.path.join(carpeta, nombre))
            print(f"borrado por viejo: reels/{nombre}")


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
    datos = json.dumps(cuerpo).encode("utf-8")
    destino = API
    for _ in range(3):
        req = urllib.request.Request(
            destino, data=datos, method="POST",
            headers={"key": key, "Content-Type": "application/json", "User-Agent": AGENTE})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                d = json.loads(r.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            nuevo = e.headers.get("Location") if e.code in (301, 302, 307, 308) else None
            if nuevo:
                destino = urllib.parse.urljoin(destino, nuevo)
                continue
            return None, f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}"
        except (urllib.error.URLError, OSError) as e:
            return None, str(e)
    else:
        return None, f"demasiadas redirecciones (ultima: {destino})"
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

    cola = sorted(cargar(COLA, []), key=lambda f: (str(f["fecha"]), hora_de(f)))
    enviados = cargar(ENVIADOS, {})
    fallos = 0

    for fila in cola:
        fecha = dt.date.fromisoformat(str(fila["fecha"]))
        if not (hoy <= fecha <= hoy + dt.timedelta(days=a.dias)):
            continue
        turno = turno_de(fila)
        if turno in enviados:
            continue
        ruta = ruta_de(fila)
        if not os.path.exists(os.path.join(RAIZ, ruta)):
            print(f"::error::{turno}: falta {ruta} en el repo")
            fallos += 1
            continue
        url = f"{base}/{ruta}"
        cuando = dt.datetime(fecha.year, fecha.month, fecha.day, hora_de(fila), tzinfo=ZONA)
        if cuando < ahora + dt.timedelta(minutes=5):
            # La hora ya paso (corrida tardia): que salga enseguida, no manana.
            cuando = ahora + dt.timedelta(minutes=10)
        t = textos(fila)
        print(f"{turno}: {ruta} -> {cuando:%F %H:%M %Z} | {t['yt_titulo']}")
        if a.dry_run:
            continue
        if not esperar_url(url):
            print(f"::error::{turno}: Pages no sirve {url}")
            fallos += 1
            continue
        cid, error = programar(key, url, cuando, t)
        if error:
            print(f"::error::{turno}: Revid rechazo el video: {error}")
            fallos += 1
            continue
        enviados[turno] = {"contentId": cid,
                                "hora": cuando.isoformat(timespec="seconds")}
        print(f"  programado: {cid}")
        # Se guarda tras cada envio: si el siguiente falla, este no se repite.
        with open(ENVIADOS, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("# Lo escribe publicar_videos.py: videos ya programados en Revid.\n")
            yaml.safe_dump(enviados, fh, allow_unicode=True, sort_keys=True)

    if not a.dry_run:
        podar(cola, hoy)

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
