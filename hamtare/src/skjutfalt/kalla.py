"""Hämtar listan över fält och deras PDF:er från forsvarsmakten.se.

Sidan "Skjutfält och förbud" läser sin lista från ett öppet JSON-anrop på samma
webbplats. Där står varje fält med förband, telefon, e-post och länkar till
PDF:erna. Vi använder samma anrop, så nya veckor och nya fält kommer med av sig
själva.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from urllib.parse import quote, unquote, urljoin

import httpx

BAS = "https://www.forsvarsmakten.se"
SIDA = BAS + "/regler-och-tillstand/skjutfalt-och-forbud/"
LISTA = BAS + "/api/searchapi/get-firing-ranges"

# Hövlig takt: en förfrågan i taget och en kort paus emellan.
PAUS_S = 0.4
FORSOK = 4


class HamtFel(RuntimeError):
    """Källan svarade inte som väntat."""


def klient() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(40.0, connect=15.0),
        follow_redirects=True,
        headers={
            "User-Agent": "Skjutfaltskoll/0.1 (visar Forsvarsmaktens avlysningar)",
            "Accept-Language": "sv",
        },
    )


def _hamta(k: httpx.Client, url: str, **kw) -> httpx.Response:
    """GET med nya försök när nätet eller servern strular."""
    senaste: Exception | None = None
    for forsok in range(FORSOK):
        try:
            svar = k.get(url, **kw)
            if svar.status_code in (429, 500, 502, 503, 504):
                raise httpx.HTTPStatusError("tillfälligt fel", request=svar.request, response=svar)
            return svar
        except (httpx.TransportError, httpx.HTTPStatusError) as fel:
            senaste = fel
            time.sleep(2.0 * (forsok + 1))
    raise HamtFel(f"{url}: {senaste}")


def hamta_lista(k: httpx.Client) -> list[dict]:
    """Alla fält, i Försvarsmaktens egen ordning."""
    falt: list[dict] = []
    totalt = None
    while totalt is None or len(falt) < totalt:
        svar = _hamta(k, LISTA, params={"lang": "sv", "skip": len(falt)})
        if svar.status_code != 200:
            raise HamtFel(f"listan svarade {svar.status_code}")
        try:
            sida = svar.json()
            totalt = int(sida["totalMatching"])
            poster = sida["results"]
        except (ValueError, KeyError, TypeError) as fel:
            raise HamtFel(f"listan har fått ett nytt format: {fel}") from fel
        if not poster:
            break
        falt.extend(poster)
        time.sleep(PAUS_S)
    if not falt or (totalt and len(falt) < totalt):
        raise HamtFel(f"listan är ofullständig: {len(falt)} av {totalt}")
    return falt


def absolut(url: str) -> str:
    """Fullständig adress med säkra tecken (en del filnamn har mellanslag och å, ä, ö)."""
    hel = urljoin(BAS, url)
    schema, rest = hel.split("://", 1)
    vard, _, stig = rest.partition("/")
    return f"{schema}://{vard}/{quote(unquote(stig), safe='/?=&%')}"


def hamta_pdf(k: httpx.Client, url: str, tidigare: dict | None = None) -> dict:
    """Hämtar en PDF. Är den oförändrad sedan förra gången skickas den inte igen.

    Ger {"status", "innehall", "etag", "andrad", "sha256"}; innehall är None när
    filen är oförändrad (304) eller saknas.
    """
    rubriker = {}
    if tidigare:
        if tidigare.get("etag"):
            rubriker["If-None-Match"] = tidigare["etag"]
        if tidigare.get("andrad"):
            rubriker["If-Modified-Since"] = tidigare["andrad"]
    svar = _hamta(k, absolut(url), headers=rubriker)
    time.sleep(PAUS_S)
    post = {
        "status": svar.status_code,
        "innehall": None,
        "etag": svar.headers.get("etag"),
        "andrad": svar.headers.get("last-modified"),
        "sha256": (tidigare or {}).get("sha256"),
    }
    if svar.status_code == 200:
        if not svar.content.startswith(b"%PDF"):
            post["status"] = 415  # något annat än en PDF
            return post
        post["innehall"] = svar.content
        post["sha256"] = hashlib.sha256(svar.content).hexdigest()
    return post


def spara_underlag(katalog: Path, max_mb: float = 1000) -> dict:
    """Sparar listan och alla PDF:er i en mapp. Används vid utveckling och felsökning."""
    katalog.mkdir(parents=True, exist_ok=True)
    index: dict[str, dict] = {}
    with klient() as k:
        falt = hamta_lista(k)
        (katalog / "lista.json").write_text(json.dumps(falt, ensure_ascii=False, indent=1), "utf-8")
        adresser = sorted({d["url"] for f in falt for d in (f.get("documents") or [])})
        for url in adresser:
            try:
                post = hamta_pdf(k, url)
            except HamtFel as fel:
                index[url] = {"status": 0, "fel": str(fel)}
                continue
            data = post.pop("innehall")
            post["bytes"] = len(data) if data else 0
            if data and len(data) <= max_mb * 1e6:
                fil = Path(unquote(url)).parent.name + "__" + Path(unquote(url)).name
                (katalog / "pdf").mkdir(exist_ok=True)
                (katalog / "pdf" / fil).write_bytes(data)
                post["fil"] = fil
            index[url] = post
    (katalog / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), "utf-8")
    return index
