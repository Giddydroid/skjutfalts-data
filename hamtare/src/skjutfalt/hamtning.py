"""Hela kedjan: lista → anslag → tolkning → datafil. Körs automatiskt flera gånger om dagen."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from importlib import resources
from pathlib import Path

import httpx

from . import kalla
from .bygg import Dokument, Rapport, bygg, dokumenttyp, las_granser
from .lasning import las_pdf
from .tolka import Avlysning, Tolkning, tolka


def tolkversion() -> str:
    """Ändras när tolkningen ändras, så att gamla resultat inte återanvänds."""
    h = hashlib.sha256()
    for namn in ("lasning.py", "datum.py", "tolka.py", "hamtning.py"):
        h.update(resources.files("skjutfalt").joinpath(namn).read_bytes())
    return h.hexdigest()[:12]


def _spara_tolkning(t: Tolkning) -> dict:
    return {
        "avlysningar": [[a.start.isoformat(), a.slut.isoformat(), a.omrade, a.typ, a.buller, a.falt] for a in t.avlysningar],
        "perioder": [[a.isoformat(), b.isoformat()] for a, b in t.perioder],
        "fritt": t.fritt,
        "permanent": t.permanent,
        "anmarkningar": t.anmarkningar,
        "status": t.status,
        "mall": t.mall,
    }


def _las_tolkning(d: dict) -> Tolkning:
    return Tolkning(
        avlysningar=[
            Avlysning(datetime.fromisoformat(a), datetime.fromisoformat(b), omr, typ, buller, falt)
            for a, b, omr, typ, buller, falt in d["avlysningar"]
        ],
        perioder=[(date.fromisoformat(a), date.fromisoformat(b)) for a, b in d["perioder"]],
        fritt=d["fritt"],
        permanent=d["permanent"],
        anmarkningar=d["anmarkningar"],
        status=d["status"],
        mall=d["mall"],
    )


def _las_json(fil: Path) -> dict:
    try:
        return json.loads(fil.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def las_och_tolka(innehall: bytes, namn: str, ref: date | None) -> Tolkning:
    """Inskannade anslag har samma tider på två ställen. Säger de olika är det oftast
    textigenkänningen som läst fel, så då görs nya försök med andra inställningar."""
    dok = las_pdf(innehall)
    forsta = tolka(dok, namn, ref)
    if dok["ocr"]:
        for upplosning, sprak in ((300, "swe"), (400, "swe"), (200, "eng"), (300, "eng")):
            if forsta.status == "tolkad":
                break
            nytt = tolka(las_pdf(innehall, upplosning=upplosning, sprak=sprak), namn, ref)
            if nytt.status == "tolkad":
                return nytt
    return forsta


def hamta_dokument(k: httpx.Client, lista: list[dict], cache: dict, rapport: list[str]) -> dict[str, Dokument]:
    """Hämtar och tolkar alla anslag. Oförändrade PDF:er hämtas inte om."""
    version = tolkversion()
    ut: dict[str, Dokument] = {}
    for post in lista:
        for d in post.get("documents") or []:
            url, titel = d["url"], d.get("title") or ""
            if url in ut:
                continue
            typ = dokumenttyp(url, titel)
            dok = ut[url] = Dokument(url, titel, typ)
            if typ != "anslag":
                continue
            gammal = cache.get(url)
            giltig = gammal if gammal and gammal.get("version") == version else None
            try:
                svar = kalla.hamta_pdf(k, url, giltig)
            except kalla.HamtFel as fel:
                rapport.append(f"{url}: {fel}")
                if giltig:  # tillfälligt fel: använd det vi redan läst
                    dok.andrad, dok.hash = giltig.get("andrad"), giltig.get("sha256")
                    dok.tolkning = _las_tolkning(giltig["tolkning"])
                else:
                    dok.http = 0
                continue
            dok.http, dok.andrad, dok.hash = svar["status"], svar["andrad"], svar["sha256"]
            if svar["status"] == 304 and giltig:
                dok.http, dok.andrad = 200, svar["andrad"] or giltig.get("andrad")
                dok.tolkning = _las_tolkning(giltig["tolkning"])
            elif svar["innehall"]:
                try:
                    dok.tolkning = las_och_tolka(svar["innehall"], url.rsplit("/", 1)[-1], dok.ref)
                except Exception as fel:  # en trasig PDF får inte stoppa de andra
                    dok.tolkning = Tolkning(status="otolkad", anmarkningar=[f"{type(fel).__name__}: {fel}"])
            else:
                rapport.append(f"{url}: svarade {svar['status']}")
                continue
            cache[url] = {
                "version": version,
                "etag": svar["etag"] or (giltig or {}).get("etag"),
                "andrad": dok.andrad,
                "sha256": dok.hash,
                "tolkning": _spara_tolkning(dok.tolkning),
            }
    return ut


def rimlig(data: dict, dokument: dict[str, Dokument]) -> list[str]:
    """Stoppar publicering om något är uppenbart fel. Då ligger de gamla uppgifterna kvar."""
    fel = []
    anslag = [d for d in dokument.values() if d.typ == "anslag"]
    lasta = [d for d in anslag if d.tolkning and d.tolkning.status == "tolkad"]
    if len(data["falt"]) < 60:
        fel.append(f"bara {len(data['falt'])} fält i listan")
    if len(anslag) < 40:
        fel.append(f"bara {len(anslag)} anslag i listan")
    elif len(lasta) < 0.7 * len(anslag):
        fel.append(f"bara {len(lasta)} av {len(anslag)} anslag gick att läsa")
    return fel


def rapporttext(data: dict, dokument: dict[str, Dokument], rapport: Rapport, extra: list[str]) -> str:
    """Kort rapport på svenska. Rubriken "Behöver ses över" finns bara när något är fel."""
    anslag = [d for d in dokument.values() if d.typ == "anslag"]
    dagens = date.today()
    dåliga = [
        d for d in anslag
        if not d.tolkning or (d.tolkning.status != "tolkad" and (not d.tolkning.perioder or d.tolkning.perioder[-1][1] >= dagens))
    ]
    rader = [
        "# Hämtningen",
        "",
        f"Senast: {data['skapad']}  ",
        f"Fält: {len(data['falt'])}  ",
        f"Anslag: {len(anslag)}, varav {len(anslag) - len(dåliga)} lästa utan problem  ",
        f"Kommande avlysningar: {sum(len(f['avlysningar']) for f in data['falt'])}",
        "",
    ]
    behov = []
    for d in dåliga:
        varfor = "; ".join(d.tolkning.anmarkningar) if d.tolkning else f"gick inte att hämta ({d.http})"
        behov.append(f"- [{d.url.rsplit('/', 1)[-1]}]({kalla.absolut(d.url)}): {varfor}")
    behov += [f"- Nytt fält som saknar läge på kartan: {n}" for n in rapport.nya_falt]
    behov += [f"- {v}" for v in rapport.varningar]
    if behov:
        rader += ["## Behöver ses över", "", *behov, ""]
    if extra:
        rader += ["## Nätfel den här gången", "", *[f"- {e}" for e in extra], ""]
    return "\n".join(rader)


def kor(mapp: Path) -> int:
    """Hämtar allt och skriver avlysningar.json, granser.json, cache.json och RAPPORT.md i mappen."""
    mapp.mkdir(parents=True, exist_ok=True)
    cache = _las_json(mapp / "cache.json")
    natfel: list[str] = []
    with kalla.klient() as k:
        lista = kalla.hamta_lista(k)
        dokument = hamta_dokument(k, lista, cache, natfel)
    data, rapport = bygg(lista, dokument, datetime.now(timezone.utc))
    text = rapporttext(data, dokument, rapport, natfel)
    (mapp / "RAPPORT.md").write_text(text, "utf-8")
    print(text)
    if fel := rimlig(data, dokument):
        print("STOPP, inget publiceras:", "; ".join(fel))
        return 1
    # Spara bara dokument som fortfarande finns i listan
    cache = {u: c for u, c in cache.items() if u in dokument}
    _skriv(mapp / "cache.json", cache, indrag=1)
    _skriv(mapp / "avlysningar.json", data)
    _skriv(mapp / "granser.json", las_granser())
    return 0


def _skriv(fil: Path, data: dict, indrag: int | None = None) -> None:
    separatorer = None if indrag else (",", ":")
    fil.write_text(json.dumps(data, ensure_ascii=False, indent=indrag, separators=separatorer), "utf-8")
