#!/usr/bin/env python3
"""Scraping semanal de social listening Honda (TikTok) -> CSV listo para cargar.

NO escribe en el Google Sheet: deja un CSV con las 17 columnas de "Muestra Total"
(+ columna Evento) para que Laura lo cargue.

Variables de entorno: APIFY_TOKEN, ANTHROPIC_API_KEY, ENDPOINT (URL del Apps Script).
Uso: python scraper/scrape_semanal.py [--dias 7] [--max-comentarios 100] [--sin-clasificar]
"""
import argparse, csv, datetime as dt, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

APIFY = os.environ.get("APIFY_TOKEN", "")
ANTHROPIC = os.environ.get("ANTHROPIC_API_KEY", "")
ENDPOINT = os.environ.get("ENDPOINT", "")
MODELO = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
MARCAS = ["Honda", "Yamaha", "AKT", "Suzuki", "Auteco"]
TEMAS = ["", "fallas", "garantia", "repuestos", "precio", "estafa"]  # se combinan con "motos colombia"
EJES = ["Comparativa con la Competencia", "Lealtad de marca", "Precios/Repuestos", "Fallas Mecanicas/Garantia",
        "Campana/Publicidad", "Motos Colombia (general)", "Recomendacion", "Atencion al cliente/Postventa",
        "Experiencia en Concesionario", "Motos usadas", "Estafas y concesionarios falsos",
        "Geografia (concesionarios)", "Motos electricas"]
COLS = ["Marca (fuente)", "Tipo", "Fecha", "Autor", "Link", "Texto", "Likes", "Comentarios (si post)",
        "Reproducciones (si post)", "Modelo", "Sentimiento", "Respuesta de marca", "Eje tematico", "Notas",
        "Ciudad / Región", "Mes de publicación", "Ventana del informe", "Evento"]
norm = lambda s: re.sub(r"\W+", "", (s or "").lower())


def http(url, data=None, headers=None, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        cuerpo = e.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"HTTP {e.code} en {url.split('?')[0]}: {cuerpo}") from None


def apify_run(actor, entrada, max_usd):
    """Corre un actor de Apify, espera y devuelve los items."""
    a = actor.replace("/", "~")
    run = http(f"https://api.apify.com/v2/acts/{a}/runs?token={APIFY}&maxTotalChargeUsd={max_usd}", entrada)["data"]
    while run["status"] in ("READY", "RUNNING"):
        time.sleep(15)
        run = http(f"https://api.apify.com/v2/actor-runs/{run['id']}?token={APIFY}")["data"]
    if run["status"] != "SUCCEEDED":
        print(f"  aviso: {actor} terminó {run['status']}", file=sys.stderr)
    ds = run["defaultDatasetId"]
    return http(f"https://api.apify.com/v2/datasets/{ds}/items?token={APIFY}&clean=true&limit=20000")


def leer_hoja(hoja=None):
    q = "?nocache=%d" % time.time() + (f"&hoja={urllib.parse.quote(hoja)}" if hoja else "")
    d = http(ENDPOINT + q)
    return list(d.values()) if isinstance(d, dict) else d


def clasificar(lote):
    """Pide a Claude clasificar comentarios (lista de dicts con i, texto, video_texto)."""
    prompt = (
        "Clasifica comentarios de TikTok sobre motos en Colombia para un estudio de social listening de Honda. "
        "IMPORTANTE: rel=false si el comentario o su video NO trata de motos, marcas de motos, concesionarios, repuestos o la feria de motos (por ejemplo estafas financieras, sorteos de carros, entradas a conciertos o eventos deportivos, noticias de otros temas). 'Estafas y concesionarios falsos' solo aplica si la estafa es sobre compra/venta de motos, concesionarios o asesores falsos de una marca de motos. 'robarse las miradas' y similares NO son estafa. "
        "Para cada uno devuelve JSON: {i, rel (false si es spam/chiste/sin opinión útil o no es de motos), marca (Honda, Yamaha, AKT, "
        "Suzuki, Auteco, Multimarca, o 'Motos Colombia (X)' para otra marca; la marca DE LA QUE SE COMENTA), "
        "modelo (o 'No especificado'), sent (Positivo=elogia/quiere comprar/recomienda; Negativo=queja, crítica, "
        "precio alto, desconfianza; Neutro=pregunta, dato, comparación sin juicio), "
        f"eje (uno de: {' | '.join(EJES)}), evento (true solo si el comentario habla del evento)}}. "
        "Responde SOLO un arreglo JSON.\n\n" + json.dumps(lote, ensure_ascii=False))
    r = http("https://api.anthropic.com/v1/messages",
             {"model": MODELO, "max_tokens": 8000, "messages": [{"role": "user", "content": prompt}]},
             {"x-api-key": ANTHROPIC, "anthropic-version": "2023-06-01"}, timeout=300)
    t = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
    if not t:
        raise RuntimeError(f"Respuesta sin texto de Claude: {str(r)[:300]}")
    return json.loads(t[t.find("["): t.rfind("]") + 1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=7)
    ap.add_argument("--max-comentarios", type=int, default=30)
    ap.add_argument("--dias-video", type=int, default=14, help="antigüedad máxima de los videos a revisar")
    ap.add_argument("--sin-clasificar", action="store_true")
    ap.add_argument("--salida", default="salida")
    a = ap.parse_args()
    for v, n in ((APIFY, "APIFY_TOKEN"), (ENDPOINT, "ENDPOINT")):
        if not v: sys.exit(f"Falta {n}")
    hoy = dt.date.today(); desde = hoy - dt.timedelta(days=a.dias)

    # 1) Lo que ya está en la hoja (para no duplicar) y los eventos vigentes
    existentes = leer_hoja()
    vistos = {(norm(r.get("Autor")), norm(r.get("Texto"))) for r in existentes}
    eventos = leer_hoja("Eventos")
    activos = []
    for e in eventos:
        ini, fin = str(e.get("Inicio", ""))[:10], str(e.get("Fin", ""))[:10]
        if ini and fin and ini <= str(hoy) and str(desde) <= (dt.date.fromisoformat(fin) + dt.timedelta(days=10)).isoformat():
            activos.append(e)
    print(f"Hoja: {len(existentes)} filas; eventos activos: {[e['Evento'] for e in activos]}")

    # 2) Búsqueda de videos: marcas x temas + eventos
    consultas = [f"{m} motos colombia" for m in MARCAS] + [f"{m} fallas garantia" for m in MARCAS]
    for e in activos:
        consultas += [str(e["Evento"]).lower()] + [f"{str(e['Evento']).lower()} {m.lower()}" for m in MARCAS]
    videos = apify_run("clockworks/tiktok-scraper", {
        "searchQueries": consultas, "resultsPerPage": 15, "searchSection": "/video",
        "oldestPostDateUnified": str(hoy - dt.timedelta(days=a.dias_video)),  # videos de las últimas 2 semanas
        "shouldDownloadVideos": False, "shouldDownloadCovers": False}, 2)
    vids = {v["webVideoUrl"]: v for v in videos if v.get("commentCount", 0) > 0}
    print(f"Videos con comentarios: {len(vids)}")

    # 3) Comentarios
    coms = apify_run("clockworks/tiktok-comments-scraper", {
        "postURLs": list(vids), "commentsPerPost": a.max_comentarios, "maxRepliesPerComment": 0}, 2)
    nuevos, descartados = [], []
    for c in coms:
        t = (c.get("text") or "").strip()
        f = (c.get("createTimeISO") or "")[:10]
        if not t or not f or f < str(desde): continue
        if len(re.sub(r"[^\wáéíóúñ]", "", t)) < 3: descartados.append((c, "sin texto útil")); continue
        if (norm(c.get("uniqueId")), norm(t)) in vistos: descartados.append((c, "ya está en la hoja")); continue
        vistos.add((norm(c.get("uniqueId")), norm(t))); nuevos.append(c)
    print(f"Comentarios nuevos de la semana: {len(nuevos)}")

    # 4) Clasificación con Claude
    filas = []
    for k in range(0, len(nuevos), 40):
        lote = nuevos[k:k + 40]
        ent = [{"i": k + j, "texto": c["text"], "video_texto": (vids.get(c["videoWebUrl"], {}).get("text") or "")[:200]}
               for j, c in enumerate(lote)]
        res = {}
        if ANTHROPIC and not a.sin_clasificar:
            try:
                res = {o["i"]: o for o in clasificar(ent)}
            except Exception as err:  # un lote fallido no tumba la corrida: queda "SIN CLASIFICAR"
                print(f"  aviso: lote {k} sin clasificar ({err})", file=sys.stderr)
        for j, c in enumerate(lote):
            o = res.get(k + j, {})
            if res and not o.get("rel"): descartados.append((c, "no relevante")); continue
            f = c["createTimeISO"][:10]; m = o.get("marca", "")
            vent = "Base 2026" if (m == "Honda" or m.startswith("Motos Colombia")) else "Ampliación competencia"
            ev = next((e["Evento"] for e in activos if o.get("evento")), "")
            txt = ("'" + c["text"]) if c["text"][:1] in "=+-@" else c["text"]
            filas.append([m, "Comentario", f, c["uniqueId"], c["videoWebUrl"], txt, c.get("diggCount", 0), "", "",
                          o.get("modelo", "No especificado"), o.get("sent", ""), "No visible", o.get("eje", ""),
                          f"Apify ({hoy:%d-%b}). Scraping semanal" + ("" if o else ". SIN CLASIFICAR"), "", f[:7], vent, ev])

    # 5) Archivos de salida (la usuaria los carga; el script no toca la hoja)
    os.makedirs(a.salida, exist_ok=True)
    base = f"{a.salida}/Semana_{hoy:%Y-%m-%d}"
    with open(base + "_nuevos.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh); w.writerow(COLS); w.writerows(sorted(filas, key=lambda r: (r[0], r[2])))
    with open(base + "_descartados.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh); w.writerow(["Autor", "Fecha", "Link", "Texto", "Motivo"])
        w.writerows([[c.get("uniqueId"), (c.get("createTimeISO") or "")[:10], c.get("videoWebUrl"), c.get("text"), why] for c, why in descartados])
    print(f"Listo: {len(filas)} filas nuevas, {len(descartados)} descartadas -> {base}_*.csv")


if __name__ == "__main__":
    main()
