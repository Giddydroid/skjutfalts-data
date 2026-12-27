"""Kommandon: skjutfalt hamta <mapp>, skjutfalt las <pdf>, skjutfalt underlag <mapp>."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from . import hamtning, kalla
from .lasning import las_pdf
from .tolka import tolka


def _las(fil: Path) -> int:
    """Visar hur ett anslag tolkas. För felsökning."""
    t = tolka(las_pdf(fil.read_bytes()), fil.name.split("__")[-1], date.today())
    print(f"{t.status} (mall: {t.mall})")
    for a, b in t.perioder:
        print(f"gäller {a} – {b}" + (", uttryckligen inga avlysningar" if t.fritt else ""))
    for a in t.avlysningar:
        print(f"  {a.start:%Y-%m-%d %H:%M} – {a.slut:%Y-%m-%d %H:%M}  {a.typ:8} {a.falt} {a.omrade}{' (buller)' if a.buller else ''}")
    for text in t.permanent:
        print("  ständigt:", text)
    for text in t.anmarkningar:
        print("  obs:", text)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="skjutfalt", description=__doc__)
    under = p.add_subparsers(dest="kommando", required=True)
    h = under.add_parser("hamta", help="Hämta och tolka allt, och skriv datafilen till en mapp")
    h.add_argument("mapp", type=Path)
    las = under.add_parser("las", help="Visa hur en PDF tolkas")
    las.add_argument("fil", type=Path)
    u = under.add_parser("underlag", help="Spara listan och alla PDF:er i en mapp (för utveckling)")
    u.add_argument("mapp", type=Path)
    u.add_argument("--max-mb", type=float, default=1000)
    a = p.parse_args(argv)
    if a.kommando == "hamta":
        return hamtning.kor(a.mapp)
    if a.kommando == "las":
        return _las(a.fil)
    index = kalla.spara_underlag(a.mapp, a.max_mb)
    ok = sum(1 for v in index.values() if v.get("status") == 200)
    print(f"{ok} av {len(index)} PDF:er hämtade")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
