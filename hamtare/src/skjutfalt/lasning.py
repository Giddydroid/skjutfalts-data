"""Läser en PDF till text och tabeller.

Resultatet är enkel data (listor och strängar), så att tolkningen kan testas utan
PDF:er. Varje tabell har cellernas text ("rader") och var de sitter i sidled ("x"),
eftersom rubriken och raderna under ofta är delade i olika många celler.

En inskannad sida har ingen text. Då används Tesseract, om det finns.
"""

from __future__ import annotations

import io
import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pdfplumber

logging.getLogger("pdfminer").setLevel(logging.ERROR)

# Avlysningarna är korta. Längre dokument är bestämmelser och handböcker.
MAX_SIDOR = 12

# "Tillträdesförbud" i smala kolumner delas ibland av typsnittet: "T orsdag".
_DELAD_T = re.compile(r"\bT (?=(?:orsdag|isdag|illträde))")


def _stada(text: str | None) -> str:
    text = (text or "").replace("\u00a0", " ").replace("\u2011", "-").replace("\uf0b7", "•")
    return _DELAD_T.sub("T", text)


def finns_ocr() -> bool:
    return shutil.which("tesseract") is not None


def _ocr(sida, upplosning: int, sprak: str) -> str:
    """Text från en inskannad sida."""
    bild = sida.to_image(resolution=upplosning).original.convert("L")
    with tempfile.TemporaryDirectory() as mapp:
        fil = Path(mapp) / "sida.png"
        bild.save(fil)
        finns = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=60).stdout
        kor = ["tesseract", str(fil), "stdout", "--psm", "4"]
        if re.search(rf"^{sprak}$", finns, re.M):
            kor += ["-l", sprak]
        svar = subprocess.run(kor, capture_output=True, text=True, timeout=180)
    return svar.stdout


def _tabell(t) -> dict:
    rader, xled = [], []
    for rad, text in zip(t.rows, t.extract()):
        rader.append([None if c is None else _stada(c) for c in text])
        xled.append([None if c is None else round((c[0] + c[2]) / 2, 1) for c in rad.cells])
    return {"rader": rader, "x": xled}


def las_pdf(innehall: bytes, ocr: bool = True, upplosning: int = 200, sprak: str = "swe") -> dict:
    """{"sidor": [{"text": str, "tabeller": [{"rader": ..., "x": ...}]}], "ocr": bool}"""
    sidor = []
    anvande_ocr = False
    with pdfplumber.open(io.BytesIO(innehall)) as pdf:
        antal = len(pdf.pages)
        for sida in pdf.pages[:MAX_SIDOR]:
            text = _stada(sida.extract_text())
            tabeller = [_tabell(t) for t in sida.find_tables()]
            post = {"text": text, "tabeller": tabeller}
            if "Dygnsindelning" in text:  # Enköping: kryss i ett rutnät, läget avgör
                post["ord"] = [
                    [_stada(o["text"]), round((o["x0"] + o["x1"]) / 2, 1), round((o["top"] + o["bottom"]) / 2, 1)]
                    for o in sida.extract_words(x_tolerance=1.5)
                ]
            sidor.append(post)
        # Bara om hela dokumentet saknar text. En enstaka sida utan text är en karta.
        if ocr and antal <= MAX_SIDOR and finns_ocr() and all(len(s["text"].strip()) < 20 for s in sidor):
            for sida, post in zip(pdf.pages, sidor):
                if sida.images:
                    post["text"], post["tabeller"] = _stada(_ocr(sida, upplosning, sprak)), []
                    anvande_ocr = True
    return {"sidor": sidor, "ocr": anvande_ocr, "antal_sidor": antal}
