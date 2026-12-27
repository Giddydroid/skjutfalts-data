"""Datum, veckor och klockslag så som de skrivs i Försvarsmaktens anslag.

Varje förband har sin egen mall. Samma dag kan stå som 2027-01-18, 27-01-18,
270118, 18/1, 18 jan, "Mån.18 jan." eller bara "Måndag 18" i vecka 703.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

MANADER = {
    "jan": 1, "januari": 1, "feb": 2, "februari": 2, "mar": 3, "mars": 3, "apr": 4, "april": 4,
    "maj": 5, "jun": 6, "juni": 6, "jul": 7, "juli": 7, "aug": 8, "augusti": 8,
    "sep": 9, "sept": 9, "september": 9, "okt": 10, "oktober": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_MAN = r"(?:jan(?:uari)?|feb(?:ruari)?|mars?|apr(?:il)?|maj|juni?|juli?|aug(?:usti)?|sep(?:t(?:ember)?)?|okt(?:ober)?|nov(?:ember)?|dec(?:ember)?)"

VECKODAGAR = {
    "mån": 0, "måndag": 0, "tis": 1, "tisdag": 1, "ons": 2, "onsdag": 2,
    "tor": 3, "tors": 3, "torsdag": 3, "fre": 4, "fredag": 4,
    "lör": 5, "lördag": 5, "sön": 6, "söndag": 6,
}
VECKODAG = r"(?:mån(?:dag)?|tis(?:dag)?|ons(?:dag)?|tors?(?:dag)?|fre(?:dag)?|lör(?:dag)?|sön(?:dag)?)"

_VD_RE = re.compile(rf"(?<![a-zåäö]){VECKODAG}(?![a-zåäö])", re.I)


def veckodag(text: str) -> int | None:
    """Veckodagen (0 = måndag) om det finns exakt en i texten."""
    dagar = {VECKODAGAR[m.group(0).lower()] for m in _VD_RE.finditer(text)}
    return dagar.pop() if len(dagar) == 1 else None


# --- Datum -----------------------------------------------------------------

_FULLA = [
    re.compile(r"(?<!\d)(20\d\d)[-.](\d{1,2})[-.](\d{1,2})(?!\d)"),  # 2027-01-18, 2027.01.18
    re.compile(r"(?<!\d)(20\d\d)(0[1-9]|1[0-2])([0-3]\d)(?!\d)"),  # 20270118
    re.compile(r"(?<![\d-])([23]\d)-(0[1-9]|1[0-2])-([0-3]\d)(?!\d)"),  # 27-01-18
    re.compile(r"(?<!\d)([23]\d)(0[1-9]|1[0-2])([0-3]\d)(?!\d)"),  # 270118
]
_DAG_MANAD = re.compile(rf"(?<!\d)([0-3]?\d)[ .\-]{{0,3}}({_MAN})(?![a-zåäö])\.?(?:\s*(20\d\d))?", re.I)
_DAG_SNED = re.compile(r"(?<![\d/])([0-3]?\d)/(1[0-2]|0?[1-9])(?![\d/])(?:\s*(20\d\d))?")


@dataclass(frozen=True)
class Datumfynd:
    """Ett datum i en text. ar är None när året inte står utskrivet."""

    ar: int | None
    manad: int
    dag: int
    start: int
    slut: int

    def datum(self, ar: int | None = None) -> date | None:
        try:
            return date(self.ar or ar or 0, self.manad, self.dag)
        except ValueError:
            return None


def hitta_datum(text: str) -> list[Datumfynd]:
    """Alla datum i texten, i ordning."""
    fynd: list[Datumfynd] = []

    def ledigt(a: int, b: int) -> bool:
        return all(b <= f.start or a >= f.slut for f in fynd)

    for monster in _FULLA:
        for m in monster.finditer(text):
            ar, man, dag = (int(x) for x in m.groups())
            ar = ar if ar > 99 else 2000 + ar
            if ledigt(m.start(), m.end()) and _giltigt(ar, man, dag):
                fynd.append(Datumfynd(ar, man, dag, m.start(), m.end()))
    for m in _DAG_MANAD.finditer(text):
        dag, man, ar = int(m.group(1)), MANADER[m.group(2).lower()], m.group(3)
        if ledigt(m.start(), m.end()) and _giltigt(int(ar) if ar else 2024, man, dag):
            fynd.append(Datumfynd(int(ar) if ar else None, man, dag, m.start(), m.end()))
    for m in _DAG_SNED.finditer(text):
        dag, man, ar = int(m.group(1)), int(m.group(2)), m.group(3)
        if ledigt(m.start(), m.end()) and _giltigt(int(ar) if ar else 2024, man, dag):
            fynd.append(Datumfynd(int(ar) if ar else None, man, dag, m.start(), m.end()))
    return sorted(fynd, key=lambda f: f.start)


def _giltigt(ar: int, man: int, dag: int) -> bool:
    try:
        date(ar, man, dag)
        return True
    except ValueError:
        return False


def narmast(fynd: Datumfynd, ref: date, vd: int | None = None) -> date | None:
    """Datumet med det år som ligger närmast ref. Veckodagen avgör om den stämmer."""
    if fynd.ar:
        return fynd.datum()
    kandidater = [d for ar in (ref.year - 1, ref.year, ref.year + 1) if (d := fynd.datum(ar))]
    if vd is not None:
        ratt = [d for d in kandidater if d.weekday() == vd]
        if ratt:
            kandidater = ratt
    return min(kandidater, key=lambda d: abs((d - ref).days), default=None)


# --- Veckor ----------------------------------------------------------------


def mandag(ar: int, vecka: int) -> date | None:
    try:
        return date.fromisocalendar(ar, vecka, 1)
    except ValueError:
        return None


def veckonummer(text: str, ref: date) -> tuple[int, int] | None:
    """Försvarsmaktens veckonummer till (år, vecka).

    651 är vecka 51 år 2026 (sista siffran i året först), 2702 är vecka 2 år 2027,
    och 51 är vecka 51 det år som ligger närmast ref.
    """
    if not text.isdigit():
        return None
    if len(text) == 4:
        ar, v = 2000 + int(text[:2]), int(text[2:])
        return (ar, v) if mandag(ar, v) and abs(ar - ref.year) <= 2 else None
    if len(text) == 3:
        siffra, v = int(text[0]), int(text[1:])
        ar = min((a for a in range(ref.year - 5, ref.year + 6) if a % 10 == siffra), key=lambda a: abs(a - ref.year))
        return (ar, v) if mandag(ar, v) else None
    v = int(text)
    kandidater = [(a, v) for a in (ref.year - 1, ref.year, ref.year + 1) if v and mandag(a, v)]
    return min(kandidater, key=lambda k: abs((mandag(*k) - ref).days), default=None)


# --- Klockslag ---------------------------------------------------------------

# 0700, 07:00, 07.00 och 7.00, men inte 010 (början på ett telefonnummer)
_KL = r"([01]\d(?=[0-5]\d)|2[0-4](?=[0-5]\d)|[01]?\d(?=[:.])|2[0-4](?=[:.]))[:.]?([0-5]\d)"
# Den vanliga formen, och ett skrivfel som förekommer: 00.00.12.00
INTERVALL = re.compile(rf"(?<![\d:.\-/]){_KL}\s*(?:-|–|—|till|\.)\s*{_KL}(?![\d])", re.I)
KLOCKSLAG = re.compile(rf"(?<![\d:.\-/]){_KL}(?![\d])")


@dataclass(frozen=True)
class Tid:
    """Minuter från midnatt. 2400 är 1440, och 2359 räknas som hela dygnet ut."""

    fran: int
    till: int


def minuter(timme: str, minut: str) -> int:
    m = int(timme) * 60 + int(minut)
    return 1440 if m == 23 * 60 + 59 else min(m, 1440)


def hitta_tider(text: str) -> list[Tid]:
    """Alla tidsintervall i texten. Datum räknas inte."""
    for f in reversed([f for f in hitta_datum(text) if f.ar or "/" in text[f.start:f.slut]]):
        # 08.00-24.00 ska inte läsas som datum, men 2026.12.21 ska bort
        if re.fullmatch(r"\d{6}|\d{1,2}[ .\-]{0,3}\w+", text[f.start:f.slut]) and not f.ar:
            continue
        text = text[:f.start] + " " * (f.slut - f.start) + text[f.slut:]
    tider = []
    for m in INTERVALL.finditer(text):
        fran, till = minuter(m[1], m[2]), minuter(m[3], m[4])
        if fran == till or (0 < till - fran < 5):  # "2026-2027" är två årtal
            continue
        tider.append(Tid(fran, till))
    return tider


def intervall(dag: date, tid: Tid) -> tuple[datetime, datetime]:
    """Start och slut. 0700-0200 slutar nästa dag."""
    bas = datetime(dag.year, dag.month, dag.day)
    slut = tid.till if tid.till > tid.fran else tid.till + 1440
    return bas + timedelta(minutes=tid.fran), bas + timedelta(minutes=slut)
