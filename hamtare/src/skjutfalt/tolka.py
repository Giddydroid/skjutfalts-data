"""Tolkar ett anslag om avlysning till tider och områden.

Anslagen kommer från ett trettiotal skjutfält med var sin mall. De flesta är en
tabell med en rad per dag, och läses av en och samma tolk som känner igen
rubrikerna. Några få har en egen form (rutnät per vecka, från–till, kryss) och en
egen tolk.

Säkerheten går först:
* Tolken gissar inte. Finns det klockslag i texten som inte blev en avlysning
  markeras anslaget som osäkert, och appen hänvisar till originalet.
* Ett anslag utan avlysningar räknas bara som "ingen avlysning" för de dagar som
  anslaget uttryckligen gäller.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from . import datum as dt
from .datum import Tid

FORBUD = "forbud"  # tillträdesförbud, avlyst, skarpskjutning
FARLIG = "farlig"  # "planerad farlig verksamhet": livsfara, men inte skrivet som förbud
OVNING = "ovning"  # lös ammunition, drönare: varning men inte avlyst
BULLER = "buller"  # bara buller


@dataclass(frozen=True)
class Avlysning:
    start: datetime
    slut: datetime
    omrade: str = ""
    typ: str = FORBUD
    buller: bool = False
    falt: str = ""  # när ett anslag gäller flera skjutfält: vilket av dem


@dataclass
class Tolkning:
    avlysningar: list[Avlysning] = field(default_factory=list)
    perioder: list[tuple[date, date]] = field(default_factory=list)
    fritt: bool = False  # anslaget säger uttryckligen att inget är avlyst
    permanent: list[str] = field(default_factory=list)
    anmarkningar: list[str] = field(default_factory=list)
    status: str = "otolkad"  # tolkad | osaker | otolkad
    mall: str = ""

    def osaker(self, varfor: str) -> None:
        self.anmarkningar.append(varfor)
        if self.status == "tolkad":
            self.status = "osaker"


# --- Hjälp -------------------------------------------------------------------


def hopp(text: str) -> str:
    """Utan mellanslag och med små bokstäver. Typsnitten delar ord: "avlysn ing"."""
    return re.sub(r"\s+", "", text).lower()


FRITT = re.compile(
    r"ingettillträdesförbud"
    r"|ing(?:en|a)(?:planerade?|skarpa?|farliga?|militära?)*"
    r"(?:skjutning|skarpskjutning|avlysning|verksamhet|aktivitet|övningarmedfarligverksamhet)"
    r"|fältetöppet|skjutuppehåll"
)

PERMANENT = [
    re.compile(r"[^.!\n]*\bständigt\s+tillträdesförbud[^.!]*", re.I),
    re.compile(r"[^.!\n]*\bpermanent\s+tillträdesförbud\s+råder[^.!]*", re.I),
    re.compile(r"[^.!\n]*\bråder\s+tillträdesförbud\s+oavsett[^.!]*", re.I),
]


def _permanent(text: str) -> list[str]:
    ut = []
    for monster in PERMANENT:
        for m in monster.finditer(text):
            mening = re.sub(r"\s+", " ", m.group(0)).strip(" :–-")
            mening = re.sub(r"\s*(?:enligt skyddslagen \(2010:305\)|SKJUTNING VECKA.*|Tillträdesförbud råder under.*)$", "", mening, flags=re.I)
            if mening and mening not in ut:
                ut.append(mening[:300])
    return ut


# Rader med klockslag som inte är avlysningar: öppettider, körutbildning, växeln.
BRUS = re.compile(
    r"dagtid|övrig tid|mån-tor|fredag 07-14|fre 7-14|göta ms|lördagar|årets alla dagar"
    r"|alla dagar \(även helg\)|förmiddag|eftermiddag|kväll|natt;|expedition|bemannad",
    re.I,
)


def _rakna_tider(text: str) -> int:
    return sum(len(dt.hitta_tider(rad)) for rad in text.splitlines() if not BRUS.search(rad))


# --- Vilka dagar gäller anslaget? ---------------------------------------------

_TILL = r"\s*(?:-{1,2}|–|—|till och med|t\.?o\.?m\.?|till)\s*"


def _par(text: str, ref: date) -> list[tuple[date, date, bool]]:
    """Par av datum med streck eller "till" emellan: (från, till, rättat)."""
    ut = []
    text = re.sub(r"\(v\.? ?\d+ ?\d*\)", " ", text)  # "10/12 (v. 50 2026) till ..."
    fynd = dt.hitta_datum(text)
    for a, b in zip(fynd, fynd[1:]):
        mellan = text[a.slut:b.start]
        mellan = re.sub(rf"{dt.VECKODAG}", " ", mellan, flags=re.I)
        if not re.fullmatch(_TILL, mellan, re.I) and not re.fullmatch(rf"\s*{_TILL}\s*", mellan, re.I):
            continue
        fran, till = dt.narmast(a, ref), dt.narmast(b, ref)
        if not fran or not till:
            continue
        rattad = False
        if till < fran:  # "2026-12-14 – 2026-01-10": fel år i slutet
            nytt = b.datum(fran.year + 1) if not b.ar else date(fran.year + 1, b.manad, b.dag)
            if nytt and (nytt - fran).days < 120:
                till, rattad = nytt, True
            else:
                continue
        if (till - fran).days <= 400:
            ut.append((fran, till, rattad))
    return ut


def _veckospann(a: str, b: str | None, ref: date) -> tuple[date, date] | None:
    v1 = dt.veckonummer(a, ref)
    v2 = dt.veckonummer(b, ref) if b else v1
    if not v1 or not v2:
        return None
    if v2 < v1 and v2[1] < v1[1]:  # 51-01: över nyår
        v2 = (v1[0] + 1, v2[1])
    fran, till = dt.mandag(*v1), dt.mandag(*v2)
    if not fran or not till or till < fran or (till - fran).days > 380:
        return None
    return fran, till + timedelta(days=6)


_VECKA = re.compile(
    r"(?:\bvecka|\bv)\s*[.:]?\s*(\d{1,4})(?!\d)(?:\s*(?:-{1,2}|–|—|till och med|t\.?o\.?m\.?|till)\s*v?\.?\s*(\d{1,4})(?!\d))?",
    re.I,
)
_MANSPANN = re.compile(rf"({dt._MAN})\s+(20\d\d)(?:{_TILL}({dt._MAN})\s+(20\d\d))?", re.I)


def _manadsspann(text: str) -> list[tuple[date, date]]:
    ut = []
    for m in _MANSPANN.finditer(text):
        # "18 januari 2027" är en dag, inte en månad
        if re.search(r"(?<!\d)\d{1,2}\s*$", text[: m.start()]):
            continue
        fran = date(int(m[2]), dt.MANADER[m[1].lower()], 1)
        slutar, slutman = (int(m[4]), dt.MANADER[m[3].lower()]) if m[3] else (fran.year, fran.month)
        nasta = date(slutar + slutman // 12, slutman % 12 + 1, 1)
        if nasta > fran:
            ut.append((fran, nasta - timedelta(days=1)))
    return ut


def period_ur_namn(namn: str, ref: date) -> tuple[date, date] | None:
    """Perioden enligt filnamnet: v52-2026---v01-2027, v.649-v.653-2026, januari-2027."""
    namn = re.sub(r"\.pdf$", "", namn, flags=re.I)
    namn = re.sub(r"[-_ ]+andring[a-z]*[-_ ]?\d*$|[-_]\d+v$", "", namn, flags=re.I)
    man = _manadsspann(re.sub(r"[-_]+", " ", namn))
    if man:  # december-2026-januari-2027 saknar "till", så ta från första till sista
        return man[0][0], man[-1][1]
    m = re.search(r"(?<![a-z])v(?:ecka|e)?[-_. ]?(?=\d)", namn, re.I)
    if not m:
        return None
    tal = re.findall(r"\d+", re.sub(r"\d{6,}", " ", namn[m.end():]))
    ar = [int(t) for t in tal if len(t) == 4 and t.startswith("20")]
    veckor = [t for t in tal if not (len(t) == 4 and t.startswith("20"))]
    veckor = [t for t in veckor if len(t) <= 3]
    if not veckor:
        return None
    a, b = veckor[0], veckor[-1]

    def losning(t: str, givet: int | None) -> tuple[int, int] | None:
        if len(t) == 3:
            return dt.veckonummer(t, ref)
        if givet:
            return (givet, int(t)) if dt.mandag(givet, int(t)) else None
        return dt.veckonummer(t, ref)

    v1 = losning(a, ar[0] if ar else None)
    v2 = losning(b, ar[-1] if ar else None)
    if not v1 or not v2:
        return None
    if v2 < v1:
        v2 = (v1[0] + 1, v2[1])
    fran, till = dt.mandag(*v1), dt.mandag(*v2)
    if not fran or not till or not 0 <= (till - fran).days <= 380:
        return None
    return fran, till + timedelta(days=6)


def _traffar(period: tuple[date, date], datum: list[date]) -> int:
    return sum(1 for d in datum if period[0] <= d <= period[1])


def _period(dok: dict, namn: str, ref: date, t: Tolkning) -> tuple[date, date] | None:
    """Dagarna som anslaget gäller. Texten går före filnamnet."""
    text = dok["sidor"][0]["text"]  # följande sidor är kartor och allmänna regler
    ur_namn = period_ur_namn(namn, ref)
    par = [p for p in _par(text, ref) if (p[1] - p[0]).days >= 3] if t.mall != "enkoping" else []
    ur_text = None
    if par:
        # Det längsta spannet är anslagets period; kortare spann är enskilda avlysningar.
        fran, till, rattad = max(par, key=lambda p: (p[1] - p[0]).days)
        ur_text = (fran, till)
        if rattad:
            t.anmarkningar.append("slutdatumets år är fel i anslaget, rättat")
    if not ur_text:
        spann = [s for m in _VECKA.finditer(text) if (s := _veckospann(m[1], m[2], ref))]
        if spann:
            ur_text = (min(s[0] for s in spann), max(s[1] for s in spann))
    manader = False
    if not ur_text and (man := _manadsspann(text)):
        ur_text = (man[0][0], man[-1][1])
        manader = True
    if ur_text and ur_namn:
        if ur_text[1] < ur_namn[0] or ur_text[0] > ur_namn[1]:
            # Skrivfel i det ena. De utskrivna datumen i tabellen avgör.
            skrivna = [
                f.datum() for sida in dok["sidor"] for tab in sida["tabeller"] for rad in tab["rader"]
                for c in rad if c and len(c) < 40 for f in dt.hitta_datum(c) if f.ar
            ]
            text_n, namn_n = _traffar(ur_text, skrivna), _traffar(ur_namn, skrivna)
            if bool(text_n) != bool(namn_n):
                ratt = ur_text if text_n else ur_namn
                t.anmarkningar.append(f"texten och filnamnet anger olika period; datumen i tabellen ger {ratt[0]}–{ratt[1]}")
                return ratt
            t.osaker(f"texten gäller {ur_text[0]}–{ur_text[1]} men filnamnet {ur_namn[0]}–{ur_namn[1]}")
            return None
        # Säger de olika litar vi bara på de dagar som båda är överens om, utom när
        # texten själv anger datum eller månad: då är det texten som gäller.
        if par or manader:
            return ur_text
        return max(ur_text[0], ur_namn[0]), min(ur_text[1], ur_namn[1])
    return ur_text or ur_namn


# --- Den allmänna tabelltolken --------------------------------------------------

_ROLLER = [
    ("hoppa", r"buller|flygverksamhet|övningsledare|telefon|anmärkning|övande|målflyg|höjdgräns|övrigt|avlyst|information|fakta|risk\b|^ant$|längd|punkt|grader|jaktskytte|begränsning|^i (?:norr|söder)$"),
    ("havtid", r"till havs"),
    ("omrade", r"sektioner|^(?:farligt |aktuellt |avser |mark )?område|^omr\b|benämning"),
    ("vecka", r"^vecka$"),
    ("datum", r"^datum|^dat$"),
    ("dag", r"dag$|^dag"),
    ("tid", r"klockslag|klockan|^tid$|^tider|tidtillträdesförbud|^tillträdesförbud|\btid\b|förbud"),
    ("omrade", r"område"),
    ("lage", r"fältet är"),
    ("verksamhet", r"verksamhet|aktivitet"),
]


def _roll(cell: str) -> str | None:
    ren = re.sub(r"\s+", " ", cell).strip().lower()
    if not ren:
        return None
    if ren.startswith(("under nedan angivna klockslag", "under angivna klockslag")):
        return "tid"
    if ren in ("annan verksamhet",):
        return "hoppa"
    if ren in ("luft område", "luft område r 12"):
        return "luft"
    for roll, monster in _ROLLER:
        if re.search(monster, ren):
            return roll
    return None


@dataclass
class _Kolumner:
    """Rubrikernas roller och var de sitter i sidled."""

    roller: list[tuple[float, str, str]] = field(default_factory=list)

    def roll(self, x: float | None) -> str | None:
        if x is None or not self.roller:
            return None
        return min(self.roller, key=lambda r: abs(r[0] - x))[1]


def _rubrik(rad: list[str | None], x: list[float | None]) -> _Kolumner | None:
    celler = [(xx, c) for xx, c in zip(x, rad) if c and c.strip() and xx is not None]
    roller = [(xx, r, c) for xx, c in celler if (r := _roll(c))]
    kanda = {r for _, r, _ in roller}
    if len(kanda & {"tid", "datum", "dag", "omrade", "vecka", "lage"}) < 2:
        return None
    if any(dt.hitta_tider(c) for _, c in celler if len(c) < 60):
        return None
    if any(f.ar for _, c in celler if len(c) < 60 for f in dt.hitta_datum(c)):
        return None
    if dt.veckodag(celler[0][1]) is not None and len(celler[0][1]) < 12:
        return None
    return _Kolumner(roller)


def _rader(cell: str) -> list[str]:
    return [r.strip() for r in cell.split("\n") if r.strip()]


# Områden får bara innehålla det som står i områdeskolumnen. Namn och telefonnummer ska aldrig med.
_PERSON = re.compile(r"\b(?:Fj|Kn|Mj|Lt|Löjt|Fk|Övlt|Öv|Serg|Fv|Fd|KV)\b\.?.*|\b0\d{1,3}[- ]?\d[\d ]{4,}.*")


def stada_omrade(text: str) -> str:
    text = _PERSON.sub("", re.sub(r"\s+", " ", text))
    text = text.replace("1_8", "1–8")
    text = re.sub(r"(?<=\d)\s*-\s*(?=[A-Z]?\d)", "–", text)
    text = re.sub(r"\s*,\s*", ", ", text)
    return text.strip(" ,.;-–")[:160]


def _foga(rader: list[str]) -> str:
    """Fogar en cell med flera rader. Raden kan vara bruten efter komma eller bindestreck."""
    ut = ""
    for rad in rader:
        ut += rad if not ut or ut.endswith("-") else (" " if ut.endswith(",") else ", ") + rad
    return ut


def _typ(verksamhet: str, grund: str) -> str:
    v = verksamhet.lower()
    if "skarp" in v or "spräng" in v:
        return FORBUD
    if "lös" in v:
        return OVNING
    return grund


class _Dagar:
    """Håller reda på vilken dag raderna gäller."""

    def __init__(self, period: tuple[date, date] | None, ref: date, t: Tolkning):
        self.period, self.ref, self.t = period, ref, t
        self.nu: date | None = None
        self.vecka: date | None = None
        self.sedda: list[date] = []

    def _ratta_ar(self, d: date) -> date:
        """2026-01-12 i ett anslag för januari 2027 är ett skrivfel."""
        if not self.period or self.period[0] <= d <= self.period[1]:
            return d
        for steg in (1, -1):
            try:
                nytt = d.replace(year=d.year + steg)
            except ValueError:
                continue
            if self.period[0] <= nytt <= self.period[1]:
                self.t.anmarkningar.append(f"{d} står i ett anslag för {nytt:%Y}: året rättat till {nytt}")
                return nytt
        return d

    def satt(self, text: str, dagnummer: int | None = None) -> bool:
        """Läser dagen ur en rad. True om raden angav en dag."""
        vd = dt.veckodag(text)
        fynd = dt.hitta_datum(text)
        if fynd:
            d = dt.narmast(fynd[0], self._mitt(), vd)
            if d:
                d = self._ratta_ar(d)
                if vd is not None and d.weekday() != vd:
                    self.t.osaker(f"{d} är inte en {list(dt.VECKODAGAR)[vd * 2 + 1 if vd < 3 else -1]}: veckodag och datum stämmer inte")
                self.nu = d
                self.sedda.append(d)
                return True
        if vd is None:
            return False
        self.nu = None
        if dagnummer is not None:
            self.nu = self._ur_dagnummer(vd, dagnummer)
        elif self.vecka:
            self.nu = self.vecka + timedelta(days=vd)
        if self.nu:
            self.sedda.append(self.nu)
        return True

    def _mitt(self) -> date:
        if self.period:
            return self.period[0] + (self.period[1] - self.period[0]) / 2
        return self.ref

    def _ur_dagnummer(self, vd: int, nummer: int) -> date | None:
        if self.vecka:
            d = self.vecka + timedelta(days=vd)
            if d.day != nummer:
                self.t.osaker(f"dag {nummer} stämmer inte med veckan som börjar {self.vecka}")
                return None
            return d
        if not self.period:
            return None
        d, slut = self.period[0] - timedelta(days=7), self.period[1] + timedelta(days=7)
        traffar = []
        while d <= slut:
            if d.weekday() == vd and d.day == nummer:
                traffar.append(d)
            d += timedelta(days=1)
        if len(traffar) != 1:
            self.t.osaker(f"kan inte avgöra vilket datum dag {nummer} är")
            return None
        return traffar[0]


def _tabell(tabell: dict, dagar: _Dagar, grundtyp: str, t: Tolkning, sidtext: str) -> int:
    """Läser en tabell med dagar som rader. Ger antalet dagrader."""
    kol: _Kolumner | None = None
    dagrader = 0
    dagar.nu = dagar.vecka = None
    for rad, x in zip(tabell["rader"], tabell["x"]):
        celler = [(xx, c.strip()) for xx, c in zip(x, rad) if c and c.strip()]
        if not celler:
            continue
        ny = _rubrik(rad, x)
        if ny:
            if kol and not any(r == "datum" for _, r, _ in ny.roller):
                kol.roller = [r for r in kol.roller]  # andra rubrikraden: behåll den första
            else:
                kol = ny
            continue
        # "VECKA | 51" ovanför dagarna, eller veckan i första kolumnen
        hel = " ".join(c for _, c in celler)
        if re.fullmatch(r"vecka\s*:?\s*\d{1,4}", hel, re.I):
            v = dt.veckonummer(re.search(r"\d+", hel)[0], dagar._mitt())
            dagar.vecka = dt.mandag(*v) if v else None
            continue
        if re.fullmatch(rf"månad\s+[a-zåäö/]+", hel, re.I):
            continue
        # Fler rubrikrader: kom ihåg kolumner som inte ska läsas (riktningar, avstånd)
        if kol and not dagrader and dt.veckodag(hel) is None and not dt.hitta_tider(hel):
            kol.roller += [(xx, "hoppa", c) for xx, c in celler if _roll(c) == "hoppa"]
        # Långa celler är löptext (varningar, faktarutor), inte dagar
        celler = [(xx, c) for xx, c in celler if len(c) < 220]
        if not celler:
            continue
        roller = [(kol.roll(xx) if kol else None, xx, c) for xx, c in celler]
        if dt.veckodag(" ".join(c for _, c in celler[:3])) is not None:
            for r, _, c in roller[:1]:
                if re.fullmatch(r"\d{1,4}(?:-\d{1,4})?", c) and (r == "vecka" or len(celler) > 1) and dt.veckodag(c) is None:
                    if re.fullmatch(r"\d{1,4}", c) and (v := dt.veckonummer(c, dagar._mitt())):
                        dagar.vecka = dt.mandag(*v)
                    else:
                        dagar.vecka = None
        dagceller = [c for r, _, c in roller if r not in ("hoppa", "omrade", "verksamhet", "tid", "havtid", "lage", "luft", "vecka")]
        if not any(dt.veckodag(c) is not None or dt.hitta_datum(c) for c in dagceller):
            dagceller = [c for _, _, c in roller[:2]]
        dagtext = " ".join(dagceller)
        dagtext_utan_tid = dt.INTERVALL.sub(" ", dagtext)
        nummer = None
        if not dt.hitta_datum(dagtext_utan_tid):
            m = re.search(rf"{dt.VECKODAG}\s*[.:]?\s*([0-3]?\d)(?![\d:.])", dagtext_utan_tid.replace("\n", " "), re.I)
            nummer = int(m[1]) if m else None
            if nummer is None:
                ensamma = [c for c in dagceller if re.fullmatch(r"[0-3]?\d", c)]
                if len(ensamma) == 1:
                    nummer = int(ensamma[0])
        if dagar.satt(dagtext_utan_tid, nummer):
            dagrader += 1
        _dagrad(roller, dagar, grundtyp, t)
    if kol and not dagrader and not any(
        c and c.strip(" -–\n") for rad in tabell["rader"][1:] for c in rad if not _rubrik([c], [0.0])
    ):
        return 1  # rubrikerna finns men inga dagar: inget är avlyst
    return dagrader


def _dagrad(roller: list[tuple[str | None, float, str]], dagar: _Dagar, grundtyp: str, t: Tolkning) -> None:
    def samla(*namn: str) -> list[str]:
        return [rad for r, _, c in roller if r in namn for rad in _rader(c)]

    omrade = samla("omrade")
    verksamhet = samla("verksamhet")
    buller = any("*" in c for _, _, c in roller)
    tider: list[tuple[Tid, str]] = []
    for r, _, c in roller:
        if r in ("hoppa", "omrade", "verksamhet", "luft"):
            continue
        for tid in dt.hitta_tider(c):
            tider.append((tid, r or ""))
    land = [tid for tid, r in tider if r != "havtid"]
    hav = [tid for tid, r in tider if r == "havtid"]
    if not land and not hav:
        # "Stängt" utan klockslag: hela dagen
        lage = " ".join(samla("lage")).lower()
        if "stängt" in lage and dagar.nu:
            start, slut = dt.intervall(dagar.nu, Tid(0, 1440))
            t.avlysningar.append(Avlysning(start, slut, "Stängt"))
        return
    if not dagar.nu:
        t.osaker("klockslag på en rad utan datum")
        return
    # En rad per område när de är lika många, annars gäller hela cellen
    delade = omrade if len(omrade) == len(land) else [_foga(omrade)] * len(land)
    gorsom = verksamhet if len(verksamhet) == len(land) else [" ".join(verksamhet)] * len(land)
    for tid, omr, gor in zip(land, delade, gorsom):
        start, slut = dt.intervall(dagar.nu, tid)
        t.avlysningar.append(Avlysning(start, slut, stada_omrade(omr), _typ(gor, grundtyp), buller))
    if hav:
        langd = next((m[0] for _, _, c in roller if (m := re.search(r"\d[\d ]* ?m\b", c))), "")
        for tid in hav:
            start, slut = dt.intervall(dagar.nu, tid)
            plats = f"Till havs, {langd} från stranden" if langd else "Till havs"
            t.avlysningar.append(Avlysning(start, slut, plats, grundtyp))


# --- Rader i löptext -------------------------------------------------------------

_LUFT = re.compile(r"\bUAV\b", re.I)
_OMRTEXT = re.compile(r"\bOMR(?:ÅDE)?\.?\s*\d+[\d,\- ]*", re.I)
_R = re.compile(r"\bR ?\d{2,3} ?[A-Z]?\b")


def _spann_i_text(text: str, ref: date, dagar: _Dagar, t: Tolkning) -> int:
    """ "Måndag 25 januari 10:00 till söndag 31 januari 24:00" """
    antal = 0
    for rad in text.splitlines():
        fynd = dt.hitta_datum(rad)
        kl = list(dt.KLOCKSLAG.finditer(rad))
        if len(fynd) != 2 or len(kl) != 2 or not re.search(r"\btill\b|–|-", rad[fynd[0].slut:fynd[1].start]):
            continue
        if not (fynd[0].slut <= kl[0].start() < fynd[1].start <= kl[1].start()):
            continue
        dagarna = []
        for f, bit in ((fynd[0], rad[: fynd[0].slut]), (fynd[1], rad[kl[0].end(): fynd[1].slut])):
            vd = dt.veckodag(bit)
            d = dt.narmast(f, dagar._mitt())
            d = dagar._ratta_ar(d) if d else None
            if d and vd is not None and d.weekday() != vd:
                t.anmarkningar.append(f"veckodagen stämmer inte med {d} i anslaget, datumet används")
            dagarna.append(d)
        if not all(dagarna) or dagarna[1] < dagarna[0]:
            t.osaker("kan inte läsa ett spann mellan två datum")
            continue
        start = dt.intervall(dagarna[0], Tid(dt.minuter(kl[0][1], kl[0][2]), 1440))[0]
        slut = datetime.combine(dagarna[1], datetime.min.time()) + timedelta(minutes=dt.minuter(kl[1][1], kl[1][2]))
        t.avlysningar.append(Avlysning(start, slut))
        dagar.sedda += dagarna
        antal += 1
    return antal


def _textrader(text: str, dagar: _Dagar, grundtyp: str, t: Tolkning) -> int:
    """En rad per dag eller klockslag, utan tabell (Marma, Arvidsjaur)."""
    dagrader = 0
    for rad in text.splitlines():
        if BRUS.search(rad):
            continue
        utan = dt.INTERVALL.sub(" ", rad)
        m = re.match(rf"\s*({dt.VECKODAG})\b\s*(?:([0-3]?\d)(?!\d))?", utan, re.I)
        if m and (dt.hitta_datum(utan) or m[2]):
            nummer = int(m[2]) if m[2] and not dt.hitta_datum(utan) else None
            if dagar.satt(utan if not nummer else m[0], nummer):
                dagrader += 1
        for tid in dt.hitta_tider(rad):
            if not dagar.nu:
                t.osaker("klockslag i texten utan datum")
                continue
            start, slut = dt.intervall(dagar.nu, tid)
            omr = _OMRTEXT.search(rad)
            r = _R.search(rad)
            if _LUFT.search(rad) and not omr:
                t.avlysningar.append(Avlysning(start, slut, "Drönare (UAV)" + (f", luftområde {r[0]}" if r else ""), OVNING))
            else:
                namn = re.sub(r"^OMR\.?\s*", "Område ", omr[0].strip(), flags=re.I) if omr else ""
                t.avlysningar.append(Avlysning(start, slut, stada_omrade(namn), grundtyp))
    return dagrader


# --- Egna mallar -------------------------------------------------------------------


def _alvdalen(tabell: dict, dagar: _Dagar, t: Tolkning) -> int:
    """Rutnät: en rad per vecka och en kolumn per veckodag."""
    rubrik, xr = tabell["rader"][0], tabell["x"][0]
    kolumner = [(xx, dt.veckodag(c)) for xx, c in zip(xr, rubrik) if c and dt.veckodag(c) is not None]
    omrade_x = next(xx for xx, c in zip(xr, rubrik) if c and "område" in c.lower())
    veckor = 0
    for rad, x in zip(tabell["rader"][1:], tabell["x"][1:]):
        if not rad[0] or not rad[0].strip().isdigit():
            continue
        v = dt.veckonummer(rad[0].strip(), dagar._mitt())
        if not v:
            t.osaker(f"okänd vecka {rad[0]}")
            continue
        mandag = dt.mandag(*v)
        veckor += 1
        dagar.sedda += [mandag, mandag + timedelta(days=6)]
        omrade = next((c for xx, c in zip(x, rad) if c and xx is not None and abs(xx - omrade_x) < 5), "")
        for xx, c in list(zip(x, rad))[1:]:
            if not c or not c.strip() or c == omrade:
                continue
            narmast = min(kolumner, key=lambda k: abs(k[0] - xx))
            for tid in dt.hitta_tider(c.replace("\n", "")):
                start, slut = dt.intervall(mandag + timedelta(days=narmast[1]), tid)
                t.avlysningar.append(Avlysning(start, slut, stada_omrade(omrade)))
    return veckor


def _fran_till_kolumner(tabell: dict, dagar: _Dagar, t: Tolkning) -> int:
    """Karlsborg: flera skjutfält bredvid varandra med kolumnerna från och till."""
    rubrik, xr = tabell["rader"][0], tabell["x"][0]
    falt = [(xx, c.split("\n")[0].strip()) for xx, c in zip(xr, rubrik) if c and "från" in c.lower()]
    rader = 0
    for rad, x in zip(tabell["rader"][1:], tabell["x"][1:]):
        forsta = (rad[0] or "").strip()
        m = re.match(rf"({dt.VECKODAG})\s+([0-3]?\d)$", forsta, re.I)
        if m:
            dagar.satt(m[1], int(m[2]))
            rader += 1
        celler: dict[str, list[str]] = {}
        for xx, c in list(zip(x, rad))[1:]:
            if c and re.fullmatch(r"\d{1,2}[:.]?\d{2}", c.strip()):
                namn = min(falt, key=lambda f: abs(f[0] - xx))[1]
                celler.setdefault(namn, []).append(c.strip())
        for namn, kl in celler.items():
            if len(kl) != 2 or not dagar.nu:
                t.osaker(f"{namn}: hittade {len(kl)} klockslag, väntade från och till")
                continue
            a, b = (dt.KLOCKSLAG.match(k) for k in kl)
            start, slut = dt.intervall(dagar.nu, Tid(dt.minuter(a[1], a[2]), dt.minuter(b[1], b[2])))
            t.avlysningar.append(Avlysning(start, slut, falt=namn))
    return rader


def _gotland(tabell: dict, t: Tolkning, ref: date) -> int:
    """Tofta och Trelge: avlyst från–till till vänster, öppet från–till till höger."""
    rader = 0
    skilje = next(xx for xx, c in zip(tabell["x"][0], tabell["rader"][0]) if c and "öppet" in c.lower())
    stangt = next(xx for xx, c in zip(tabell["x"][0], tabell["rader"][0]) if c and "tillträdesförbud" in c.lower())
    mitt = (skilje + stangt) / 2
    oppet = []
    for rad, x in zip(tabell["rader"][1:], tabell["x"][1:]):
        for sida in ("stangt", "oppet"):
            celler = [c.strip() for xx, c in zip(x, rad) if c and c.strip() and xx is not None and (xx < mitt) == (sida == "stangt")]
            text = " ".join(celler)
            fynd = dt.hitta_datum(text)
            kl = [m for m in dt.KLOCKSLAG.finditer(text) if all(not f.start <= m.start() < f.slut for f in fynd)]
            if not fynd:
                continue
            if len(fynd) != 2 or len(kl) != 2:
                t.osaker("ett spann saknar datum eller klockslag")
                continue
            spann = [
                datetime.combine(f.datum(), datetime.min.time()) + timedelta(minutes=dt.minuter(k[1], k[2]))
                for f, k in zip(fynd, kl)
            ]
            if spann[1] <= spann[0]:
                t.osaker("ett spann slutar innan det börjar")
                continue
            rader += 1
            if sida == "stangt":
                t.avlysningar.append(Avlysning(*spann))
            else:
                oppet.append(spann)
    for a in t.avlysningar:
        if any(o[0] < a.slut and a.start < o[1] for o in oppet):
            t.osaker("samma tid står både som avlyst och öppen")
    if rader and not t.avlysningar:
        t.fritt = True
    return rader


_DYGNSDEL = {"F": Tid(420, 720), "E": Tid(720, 1020), "K": Tid(1020, 1320), "N": Tid(1320, 420)}


def _enkoping(sida: dict, dagar: _Dagar, t: Tolkning) -> int:
    """Kryss per delområde, dag och dygnsdel (förmiddag, eftermiddag, kväll, natt)."""
    ordlista = sida.get("ord") or []
    # Rubriken: datumraden och raden med F E K N under
    fekn = [(o, x, y) for o, x, y in ordlista if o in _DYGNSDEL]
    rader: dict[float, int] = {}
    for _, _, y in fekn:
        rader[y] = rader.get(y, 0) + 1
    if not rader:
        return 0
    rad_y = max(rader, key=rader.get)
    kolumner = sorted((x, o) for o, x, y in fekn if abs(y - rad_y) < 2)
    if len(kolumner) != 28 or [o for _, o in kolumner] != list("FEKN") * 7:
        t.osaker("rutnätets rubrik har ändrats")
        return 0
    if not dagar.period or (dagar.period[1] - dagar.period[0]).days < 6:
        return 0
    mandag = dagar.period[0]
    if (dagar.period[1] - mandag).days == 6:
        dagar.sedda += [mandag, mandag + timedelta(days=6)]
    # Delområdena står längst till vänster
    vanster = kolumner[0][0] - 12
    slut_y = min((y for o, x, y in ordlista if o.startswith("Dygnsindelning")), default=1e9)
    namn = [(y, o) for o, x, y in ordlista if x < vanster and re.fullmatch(r"[A-P]", o) and rad_y < y < slut_y]
    if not namn:
        t.osaker("hittar inga delområden")
        return 0
    for o, x, y in ordlista:
        if o != "X" or not rad_y < y < slut_y:
            continue
        kol = min(range(28), key=lambda i: abs(kolumner[i][0] - x))
        if abs(kolumner[kol][0] - x) > 8:
            t.osaker("ett kryss ligger mellan kolumnerna")
            continue
        # Krysset står överst i rutan: närmaste delområde i höjdled
        omrade = min(namn, key=lambda n: abs(n[0] - y))
        if (dagar.period[1] - mandag).days != 6:
            t.osaker("kryss i ett anslag för flera veckor")
            continue
        start, slut = dt.intervall(mandag + timedelta(days=kol // 4), _DYGNSDEL[kolumner[kol][1]])
        t.avlysningar.append(Avlysning(start, slut, f"Delområde {omrade[1]}", FARLIG))
    return 7


def _inskannad(dok: dict, t: Tolkning, dagar: _Dagar) -> int:
    """Kungsängen skannar in anslaget: en översikt och sedan en sida per avlyst dag.

    Dagens sida har datum och klockslag i stor text och "Sida 1 (6)" i hörnet.
    Tolkningen är säker när alla sidorna är lästa och översikten inte säger emot.
    """
    oversikt: dict[date, Tid] = {}
    sidorna: dict[date, Tid] = {}
    antal: set[int] = set()
    for sida in dok["sidor"]:
        rader = [r.strip() for r in sida["text"].splitlines() if r.strip()]
        if m := re.search(r"\bSida\s+\d+\s*\((\d+)\)", sida["text"]):
            antal.add(int(m[1]))
        for i, rad in enumerate(rader):
            fynd = dt.hitta_datum(rad)
            if len(fynd) != 1 or len(rad) > 110:
                continue
            vd = dt.veckodag(rad)
            if fynd[0].ar and re.match(r"^\S{3,9}\s+20\d\d-\d\d-\d\d$", rad):  # "Tisdag 2027-01-12"
                nasta = next((x for r in rader[i + 1: i + 3] if re.match(r"K[lI1|]\b", r) for x in dt.hitta_tider(r)), None)
                if not nasta:
                    continue
                d = fynd[0].datum()
                if vd is not None and d.weekday() != vd:
                    t.osaker(f"{d}: veckodagen stämmer inte")
                if d in sidorna and sidorna[d] != nasta:
                    t.osaker(f"{d}: två olika tider")
                sidorna[d] = nasta
            elif vd is not None and (tider := dt.hitta_tider(rad[fynd[0].slut:])):
                d = dt.narmast(fynd[0], dagar._mitt(), vd)
                if d and d.weekday() == vd:
                    oversikt[d] = tider[0]
    if not sidorna or antal != {len(sidorna)}:
        t.osaker(f"läste {len(sidorna)} dagar men anslaget har {sorted(antal) or 'okänt antal'} sidor")
    for d in sorted(set(oversikt) | set(sidorna)):
        a, b = oversikt.get(d), sidorna.get(d)
        if a and b and a != b:
            t.osaker(f"{d}: översikten och dagens sida säger olika")
        if a and not b:
            t.osaker(f"{d}: finns bara i översikten")
        for tid in {x for x in (a, b) if x}:
            t.avlysningar.append(Avlysning(*dt.intervall(d, tid), "Enligt karta"))
    return len(sidorna)


def _bullervarning(text: str, dagar: _Dagar, t: Tolkning) -> int:
    """Boden: "Ökad risk för buller ... Vecka 02 ... Onsdag kl. 1000-1500" """
    rader = 0
    for rad in text.splitlines():
        if m := re.fullmatch(r"\s*vecka\s*(\d{1,4})\s*", rad, re.I):
            v = dt.veckonummer(m[1], dagar._mitt())
            dagar.vecka = dt.mandag(*v) if v else None
        elif dt.veckodag(rad) is not None and dt.hitta_tider(rad):
            dagar.satt(dt.INTERVALL.sub(" ", rad))
            if not dagar.nu:
                t.osaker("bullertid utan vecka")
                continue
            for tid in dt.hitta_tider(rad):
                t.avlysningar.append(Avlysning(*dt.intervall(dagar.nu, tid), "", BULLER, True))
            rader += 1
    return rader


# --- Hela anslaget -------------------------------------------------------------------

_SIDFALT = re.compile(r"^(?:tillträdesförbud\s+)?([A-ZÅÄÖ][A-ZÅÄÖ ]+?)\s+SKJUTFÄLT\s*$", re.M)


def _sidans_falt(dok: dict) -> list[str]:
    """Lomben/Orrträsk och Härnön/Skärsviken: ett skjutfält per sida, namnet i rubriken."""
    namn = []
    for sida in dok["sidor"]:
        m = _SIDFALT.search(re.sub(r"TILLTRÄDESFÖRBUD +", "", sida["text"]))
        namn.append(m[1].strip().capitalize() if m else "")
    olika = {n for n in namn if n}
    return namn if len(olika) > 1 else [""] * len(namn)



def _satt_mall(dok: dict, text: str) -> str:
    if dok.get("ocr"):
        return "inskannad"
    if "ökadriskförbuller" in hopp(text):
        return "buller"
    if any("ord" in s for s in dok["sidor"]):
        return "enkoping"
    for sida in dok["sidor"]:
        for tab in sida["tabeller"]:
            if not tab["rader"]:
                continue
            rubrik = [c or "" for c in tab["rader"][0]]
            hel = " ".join(rubrik).lower()
            if "tillträdesförbud" in hel and "öppet för allmänheten" in hel:
                return "gotland"
            if sum(1 for c in rubrik if "från" in c.lower() and "till" in c.lower()) >= 2:
                return "karlsborg"
            if "vecka" in hel and sum(1 for c in rubrik if dt.veckodag(c) is not None) == 7:
                return "alvdalen"
    return "tabell"


def tolka(dok: dict, namn: str, ref: date) -> Tolkning:
    """Tolkar ett inläst anslag. ref är ungefär när det skrevs (för årtal som saknas)."""
    t = Tolkning(status="tolkad")
    text = "\n".join(s["text"] for s in dok["sidor"])
    if len(text.strip()) < 40:
        t.status = "otolkad"
        t.anmarkningar.append("ingen text att läsa (inskannad?)")
        return t
    t.permanent = _permanent(text)
    t.mall = _satt_mall(dok, text)
    period = _period(dok, namn, ref, t) if t.mall != "alvdalen" else None
    dagar = _Dagar(period, ref, t)
    rader = 0
    vantade = None
    grund_dok = FARLIG if "planeradfarligverksamhet" in hopp(text) and "rådertillträdesförbud" not in hopp(text) else FORBUD

    if t.mall == "inskannad":
        rader = _inskannad(dok, t, dagar)
    elif t.mall == "enkoping":
        for sida in dok["sidor"]:
            rader += _enkoping(sida, dagar, t)
    elif t.mall == "buller":
        rader = _bullervarning(text, dagar, t)
    else:
        vantade = sum(_rakna_tider(s["text"]) for s in dok["sidor"])
        for sida, sidfalt in zip(dok["sidor"], _sidans_falt(dok)):
            stext = hopp(sida["text"])
            grund = FARLIG if "planeradfarligverksamhet" in stext and "rådertillträdesförbud" not in stext else (
                grund_dok if t.mall == "tabell" else FORBUD)
            fore = len(t.avlysningar)
            for tab in sida["tabeller"]:
                if not tab["rader"]:
                    continue
                hel = " ".join(c or "" for c in tab["rader"][0]).lower()
                if t.mall == "gotland" and "öppet för allmänheten" in hel:
                    rader += _gotland(tab, t, ref)
                    vantade = None
                elif t.mall == "karlsborg" and "från" in hel:
                    rader += _fran_till_kolumner(tab, dagar, t)
                    vantade = None
                elif t.mall == "alvdalen" and "vecka" in hel:
                    rader += _alvdalen(tab, dagar, t)
                    vantade = None
                elif t.mall == "tabell" and not _hopklumpad(tab):
                    rader += _tabell(tab, dagar, grund, t, sida["text"])
            if t.mall == "tabell" and len(t.avlysningar) == fore and _rakna_tider(sida["text"]):
                dagar.nu = dagar.vecka = None
                rader += _textrader(sida["text"], dagar, grund, t)
            if t.mall == "tabell" and len(t.avlysningar) == fore:
                rader += _spann_i_text(sida["text"], ref, dagar, t)
            if sidfalt:
                t.avlysningar[fore:] = [replace(a, falt=sidfalt) for a in t.avlysningar[fore:]]

    t.fritt = t.fritt or (not t.avlysningar and bool(FRITT.search(hopp(text))))

    # Kontroll: varje klockslag i texten ska ha blivit något.
    if vantade is not None:
        lasta = sum(1 for a in t.avlysningar if a.omrade != "Stängt") + _bullertider(dok)
        if lasta != vantade and not any((a.slut - a.start).days > 2 for a in t.avlysningar):
            t.osaker(f"texten har {vantade} tidsintervall men {lasta} blev lästa")

    _satt_perioder(t, period, dagar)
    if not t.avlysningar and not t.fritt and not rader:
        t.status = "otolkad"
        t.anmarkningar.append("hittar varken tider eller besked om att fältet är öppet")
    if not t.perioder and t.status == "tolkad":
        t.osaker("kan inte avgöra vilka dagar anslaget gäller")
    t.avlysningar = sla_ihop(t.avlysningar)
    return t


def _hopklumpad(tab: dict) -> bool:
    """Arvidsjaur: hela veckan ligger i en enda cell. Då läses texten rad för rad."""
    return any(c and len({dt.VECKODAGAR[m.group(0).lower()] for m in dt._VD_RE.finditer(c)}) >= 6 for r in tab["rader"] for c in r)


def _bullertider(dok: dict) -> int:
    """Kungsängens kolumner för buller och flyg har också klockslag."""
    antal = 0
    for sida in dok["sidor"]:
        for tab in sida["tabeller"]:
            kol = None
            for rad, x in zip(tab["rader"], tab["x"]):
                if any(c and "buller" in c.lower() and len(c) < 30 for c in rad):
                    kol = [(xx, "buller" in c.lower() or "flyg" in c.lower()) for xx, c in zip(x, rad) if c and xx]
                    continue
                if kol:
                    for xx, c in zip(x, rad):
                        if c and xx and len(c) < 40 and min(kol, key=lambda k: abs(k[0] - xx))[1]:
                            antal += len(dt.hitta_tider(c))
    return antal


def _satt_perioder(t: Tolkning, period: tuple[date, date] | None, dagar: _Dagar) -> None:
    if period:
        t.perioder = [period]
    elif dagar.sedda:
        t.perioder = [(min(dagar.sedda), max(dagar.sedda))]
    utanfor = [a for a in t.avlysningar if period and not (period[0] - timedelta(days=1) <= a.start.date() <= period[1] + timedelta(days=1))]
    if utanfor:
        t.osaker(f"{len(utanfor)} avlysningar ligger utanför anslagets period")


def sla_ihop(avlysningar: list[Avlysning]) -> list[Avlysning]:
    """Slår ihop samma område dygn efter dygn (0000–2400) till en sammanhängande tid."""
    ut: list[Avlysning] = []
    for a in sorted(set(avlysningar), key=lambda a: (a.falt, a.typ, a.omrade, a.buller, a.start, a.slut)):
        if ut:
            f = ut[-1]
            if (f.falt, f.typ, f.omrade, f.buller) == (a.falt, a.typ, a.omrade, a.buller) and a.start <= f.slut:
                ut[-1] = replace(f, slut=max(f.slut, a.slut))
                continue
        ut.append(a)
    return sorted(ut, key=lambda a: (a.start, a.slut, a.omrade))
