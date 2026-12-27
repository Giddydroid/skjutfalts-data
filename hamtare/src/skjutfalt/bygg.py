"""Gör en datafil för appen av Försvarsmaktens lista och de tolkade anslagen."""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from importlib import resources
from urllib.parse import unquote

from . import kalla
from .tolka import Avlysning, Tolkning, period_ur_namn, sla_ihop

FORMAT = 1

# Dokument som inte är anslag med tider
_KARTA = re.compile(r"karta|omradeskatra|områdesindelning|omradesindelning|skyddsobjekt", re.I)
_INFO = re.compile(
    r"bestammelser|parkeringsforbud|trafikforeskrifter|training-area|information-revinge|bilaga-\d|rutin"
    r"|riskomrade|varning-for-att|ovningsfalt-information|finns-under-egen",
    re.I,
)


def dokumenttyp(url: str, titel: str) -> str:
    namn = _filnamn(url) + " " + (titel or "")
    if _INFO.search(namn):
        return "info"
    if _KARTA.search(namn):
        return "karta"
    return "anslag"


def _filnamn(url: str) -> str:
    return unquote(url).rsplit("/", 1)[-1]


def slug(text: str) -> str:
    text = text.lower().translate(str.maketrans("åäöéü", "aaoeu"))
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def las_register() -> list[dict]:
    """Fälten med läge och hur Försvarsmaktens poster delas upp (data/falt.json)."""
    return json.loads(resources.files("skjutfalt").joinpath("data/falt.json").read_text("utf-8"))["falt"]


def las_granser() -> dict:
    """Fältens gränser som GeoJSON, från OpenStreetMap (data/granser.json)."""
    fil = resources.files("skjutfalt").joinpath("data/granser.json")
    return json.loads(fil.read_text("utf-8")) if fil.is_file() else {"type": "FeatureCollection", "features": []}


@dataclass
class Dokument:
    url: str
    titel: str
    typ: str
    hash: str | None = None
    andrad: str | None = None  # HTTP Last-Modified
    http: int = 200
    tolkning: Tolkning | None = None

    @property
    def ref(self) -> date:
        if self.andrad:
            try:
                return parsedate_to_datetime(self.andrad).date()
            except (TypeError, ValueError):
                pass
        return date.today()


@dataclass
class Rapport:
    """Det som den som sköter appen behöver veta."""

    fel: list[str] = field(default_factory=list)
    varningar: list[str] = field(default_factory=list)
    nya_falt: list[str] = field(default_factory=list)


# --- Vilket fält gäller en avlysning? -----------------------------------------------


def _nyckel(text: str) -> str:
    text = text.lower().replace("k-na", "karlskrona").replace("övningsfält", "").replace("skjutfält", "")
    return re.sub(r"[^a-zåäö]", "", text)


def matchar_namn(omrade: str, namnen: dict[str, str]) -> tuple[set[str], list[str]]:
    """Fälten som nämns i områdestexten, och de delar som inte känns igen.

    namnen: {fältets id: namn}. Tål skrivfel ("Killrberget").
    """
    traffar: set[str] = set()
    okanda = []
    nycklar = {_nyckel(n): i for i, n in namnen.items()}
    for del_ in re.split(r"[,/&+]|\boch\b", omrade):
        k = _nyckel(del_)
        if not k:
            continue
        if k in nycklar:
            traffar.add(nycklar[k])
            continue
        nara = difflib.get_close_matches(k, nycklar, n=1, cutoff=0.84)
        if nara:
            traffar.add(nycklar[nara[0]])
        else:
            okanda.append(del_.strip())
    return traffar, okanda


def _forena(perioder: list[tuple[date, date]]) -> list[tuple[date, date]]:
    ut: list[tuple[date, date]] = []
    for a, b in sorted(perioder):
        if ut and a <= ut[-1][1] + timedelta(days=1):
            ut[-1] = (ut[-1][0], max(ut[-1][1], b))
        else:
            ut.append((a, b))
    return ut


ALLA_DAGAR = (date.min, date.max)


def _utom(dagar: list[tuple[date, date]], osakra: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """Dagar som också täcks av ett anslag vi inte kunde läsa är inte kända, även om ett annat anslag gick bra."""
    for a, b in osakra:
        kvar = []
        for c, d in dagar:
            if b < c or a > d:
                kvar.append((c, d))
                continue
            if c < a:
                kvar.append((c, a - timedelta(days=1)))
            if b < d:
                kvar.append((b + timedelta(days=1), d))
        dagar = kvar
    return dagar


def _tid(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M")


def bygg(lista: list[dict], dokument: dict[str, Dokument], nu: datetime) -> tuple[dict, Rapport]:
    """lista: Försvarsmaktens poster. dokument: hämtade och tolkade dokument per adress."""
    rapport = Rapport()
    register = las_register()
    per_rubrik: dict[str, list[dict]] = {}
    for f in register:
        per_rubrik.setdefault(f["rubrik"], []).append(f)
    rubriker = {p["heading"].strip(): p for p in lista}
    for rubrik in per_rubrik:
        if rubrik not in rubriker:
            rapport.varningar.append(f"fältet finns inte längre i Försvarsmaktens lista: {rubrik}")

    ut = []
    grans = nu.date() - timedelta(days=7)  # äldre avlysningar behövs inte i appen
    for rubrik, post in rubriker.items():
        falt_i_post = per_rubrik.get(rubrik)
        if not falt_i_post:
            rapport.nya_falt.append(rubrik)
            falt_i_post = [{"id": slug(rubrik), "namn": rubrik, "rubrik": rubrik, "lan": "", "lat": None, "lon": None}]
        for f in falt_i_post:
            ut.append(_falt(f, post, register, dokument, grans, rapport))

    ut.sort(key=lambda f: _svensk(f["namn"]))
    data = {
        "format": FORMAT,
        "skapad": nu.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kalla": kalla.SIDA,
        "falt": ut,
    }
    return data, rapport


def _svensk(namn: str) -> str:
    """Sorteringsnyckel där å, ä och ö kommer sist."""
    return namn.lower().translate(str.maketrans({"å": "{", "ä": "|", "ö": "}"}))


def _falt(f: dict, post: dict, register: list[dict], dokument: dict[str, Dokument], grans: date, rapport: Rapport) -> dict:
    dok = [dokument[d["url"]] for d in (post.get("documents") or []) if d["url"] in dokument]
    if monster := f.get("dokument"):
        dok = [d for d in dok if d.typ != "anslag" or re.search(monster, _filnamn(d.url), re.I)]
    delar_anslag = [r for r in register if f.get("grupp") and r.get("grupp") == f["grupp"]]

    avlysningar: list[Avlysning] = []
    dagar: list[tuple[date, date]] = []
    permanent: list[str] = []
    osaker = False
    osakra: list[tuple[date, date]] = []
    dokut = []
    for d in dok:
        rad = {"titel": _titel(d), "url": kalla.absolut(d.url), "typ": d.typ}
        t = d.tolkning
        if d.typ == "anslag":
            if d.http != 200 or not t:
                rad["status"] = "otolkad"
                osaker = True
                osakra.append(period_ur_namn(_filnamn(d.url), d.ref) or ALLA_DAGAR)
            else:
                rad["status"] = t.status
                if t.perioder:
                    rad["fran"], rad["till"] = t.perioder[0][0].isoformat(), t.perioder[-1][1].isoformat()
                if t.status == "tolkad":
                    dagar += t.perioder
                elif not t.perioder or t.perioder[-1][1] >= grans:
                    osaker = True
                    osakra += t.perioder or [period_ur_namn(_filnamn(d.url), d.ref) or ALLA_DAGAR]
                for a in t.avlysningar:
                    if _galler(a, f, delar_anslag, rapport):
                        avlysningar.append(a)
                permanent += [p for p in t.permanent if p not in permanent]
        dokut.append(rad)

    if f.get("permanent"):
        permanent = [f["permanent"]]
    aktuella = [a for a in sla_ihop([_forenkla(a, f, delar_anslag) for a in avlysningar]) if a.slut.date() >= grans]
    har_anslag = any(d.typ == "anslag" for d in dok)
    return {
        "id": f["id"],
        "namn": f["namn"],
        "lan": f.get("lan", ""),
        "forband": (post.get("organizer") or "").strip(),
        "telefon": re.sub(r"\s+", " ", post.get("phone") or "").strip(),
        "epost": (post.get("email") or "").strip(),
        "lat": f.get("lat"),
        "lon": f.get("lon"),
        **({"ungefar": True} if f.get("ungefar") else {}),
        "status": "osaker" if osaker else ("ok" if har_anslag else "saknas"),
        **({"alltidStangt": True} if any(ALLTID.search(p) for p in permanent) else {}),
        "permanent": [_fristaende(p) for p in permanent[:3]],
        "dagar": [[a.isoformat(), b.isoformat()] for a, b in _utom(_forena(dagar), osakra) if b >= grans],
        "avlysningar": [
            {
                "fran": _tid(a.start),
                "till": _tid(a.slut),
                "typ": a.typ,
                **({"omrade": a.omrade} if a.omrade else {}),
                **({"buller": True} if a.buller else {}),
            }
            for a in aktuella
        ],
        "dokument": dokut,
    }


# "Det råder ständigt tillträdesförbud på skjutfältet". Förbud i vissa delområden räknas inte hit.
ALLTID = re.compile(r"ständigt\s+tillträdesförbud\s+på\s+skjutfältet|\bhela\s+(?:skjut)?fältet\s+är\s+permanent", re.I)


def _fristaende(text: str) -> str:
    """Meningen ska gå att förstå utan anslaget runt omkring."""
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^Observera att (.)", lambda m: m[1].upper(), text)
    text = re.sub(r"\s+enligt tider nedan", "", text)
    text = re.sub(r"\bpå markerade områden", "på områden som är markerade på anslagets karta,", text)
    text = re.sub(r"\bi nedan angivna delområden", "i de delområden som anges i anslaget", text)
    text = re.sub(r"mellan kl 0000-2400 under årets alla dagar", "dygnet runt hela året", text)
    text = re.sub(r"skjutfältet\(", "skjutfältet (", text)
    return text.rstrip(" .") + "."


def _forenkla(a: Avlysning, f: dict, grupp: list[dict]) -> Avlysning:
    """Området är bara intressant när det är en del av fältet."""
    omrade = re.sub(r"^Omr\b\.?", "Område", a.omrade)
    omrade = re.sub(r"\b\d+(?:, \d+){2,}\b", _spann, omrade)
    kant_falt = grupp and not matchar_namn(a.omrade, {g["id"]: g["namn"] for g in grupp})[1]
    if omrade == "Stängt" or kant_falt or f["namn"].lower() == omrade.lower():
        omrade = ""
    return Avlysning(a.start, a.slut, omrade, a.typ, a.buller)


def _spann(m: re.Match) -> str:
    """"2, 3, 4, 5" blir "2–5", men bara när inget nummer saknas."""
    tal = [int(x) for x in m[0].split(", ")]
    return f"{tal[0]}–{tal[-1]}" if tal == list(range(tal[0], tal[-1] + 1)) else m[0]


def _galler(a: Avlysning, f: dict, grupp: list[dict], rapport: Rapport) -> bool:
    """Gäller avlysningen det här fältet, när anslaget är gemensamt för flera?"""
    if a.falt and f.get("del"):
        return bool(re.search(f["del"], a.falt, re.I))
    if grupp:
        traffar, okanda = matchar_namn(a.omrade, {g["id"]: g["namn"] for g in grupp})
        if okanda or not traffar:
            # Hellre en varning för mycket: okänt område visas för alla i gruppen
            text = f"okänt område i gemensamt anslag: {a.omrade!r}"
            if text not in rapport.varningar:
                rapport.varningar.append(text)
            return True
        return f["id"] in traffar
    return True


def _titel(d: Dokument) -> str:
    """Rubrik för dokumentet i appen: "Vecka 51 2026–3 2027" är tydligare än filnamnet."""
    namn = _filnamn(d.url)
    if d.typ == "anslag" and d.tolkning and d.tolkning.perioder:
        a, b = d.tolkning.perioder[0][0], d.tolkning.perioder[-1][1]
        return f"{a.day} {_MAN[a.month]} {a.year if a.year != b.year else ''}".strip() + f" – {b.day} {_MAN[b.month]} {b.year}"
    text = re.sub(r"\.pdf$", "", namn, flags=re.I)
    text = re.sub(r"[_-]+", " ", text).strip()
    return text[:1].upper() + text[1:]


_MAN = ["", "jan", "feb", "mars", "april", "maj", "juni", "juli", "aug", "sep", "okt", "nov", "dec"]
