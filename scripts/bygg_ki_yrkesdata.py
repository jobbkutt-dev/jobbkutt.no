#!/usr/bin/env python3
"""Bygg det statiske datasettet til «Vil KI ta jobben min?».

Skriptet henter bare offentlige kilder og skriver data/ki-yrker.json.

Kilder:
  - Anthropic Economic Index, labor_market_impacts/2026_12
    (job_exposure.csv og task_penetration.csv), CC BY.
    https://huggingface.co/datasets/Anthropic/EconomicIndex
  - O*NET 27.2 Database, Task Statements og Occupation Data, CC BY 4.0.
    https://www.onetcenter.org/database.html
  - O*NET-SOC 2010 til 2019 og O*NET-SOC 2019 til 2018 SOC.
  - BLS-krysstabell ISCO-08 til 2010 SOC. Hvis bls.gov avviser nedlasting,
    brukes den lagrede kopien i data/kilder/isco08_til_soc2010.csv.
  - SSB Klass: STYRK-08, Yrkeskatalogen og korrespondansetabell 426.
  - SSB tabell 11418: median månedslønn per yrke, siste år i tabellen.

Jobbkutt-sakene ligger fortsatt i data/cases.json og data/brreg.json.
Siden kobler dem til yrke i nettleseren, med omtrentlig næringskart.

Kjør fra repo-roten:
  python3 scripts/bygg_ki_yrkesdata.py
"""

from __future__ import annotations

import csv
import io
import json
import re
import sys
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path("/tmp/ki-yrkesdata-cache")
OUT = ROOT / "data" / "ki-yrker.json"
BLS_FALLBACK = ROOT / "data" / "kilder" / "isco08_til_soc2010.csv"

UA = "jobbkutt.no-draft/ki-yrker (offentlig datainnhenting; kontakt via jobbkutt.no)"

URLS = {
    "job_exposure": "https://huggingface.co/datasets/Anthropic/EconomicIndex/resolve/main/labor_market_impacts/2026_12/job_exposure.csv",
    "task_penetration": "https://huggingface.co/datasets/Anthropic/EconomicIndex/resolve/main/labor_market_impacts/2026_12/task_penetration.csv",
    "onet_zip": "https://www.onetcenter.org/dl_files/database/db_27_2_text.zip",
    "onet_2010_2019": "https://www.onetcenter.org/taxonomy/2019/walk/2010_to_2019_Crosswalk.xlsx?fmt=xlsx",
    "onet_2019_soc": "https://www.onetcenter.org/taxonomy/2019/soc/2019_to_SOC_Crosswalk.csv?fmt=csv",
    "bls_isco": "https://www.bls.gov/soc/ISCO_SOC_Crosswalk.xls",
    "styrk": "https://data.ssb.no/api/klass/v1/versions/33.json?language=nb",
    "yrkeskat": "https://data.ssb.no/api/klass/v1/classifications/145/codesAt?date=2026-01-01&language=nb",
    "corr": "https://data.ssb.no/api/klass/v1/correspondencetables/426.json?language=nb",
    "lonn_meta": "https://data.ssb.no/api/v0/no/table/11418",
}

# Norske STYRK-08-koder som ikke finnes som egne ISCO-08-enhetsgrupper.
# Kartleggingen er dokumentert og merkes som tilnærming der den brukes.
# Når tittel-likhet velger feil hovedkode, låses den nærmeste SOC-koden her.
HOVED_SOC = {
    "4222": "43-4051",  # Kundesentermedarbeidere -> Customer Service Representatives
}

STYRK_TIL_ISCO = {
    "2223": "2221",  # Sykepleiere. SSB skiller 2221/2223; ISCO-08 har 2221.
    "2224": "2221",  # Vernepleiere ligger under sykepleiergruppen i STYRK-08.
    "3439": "3435",  # Andre yrker innen estetiske fag.
}

# Omtrentlig kobling fra yrke til næring. Jobbkutt-sakene har sektor, ikke yrke.
# Brreg-konkursene har næringskode (SN2007).
NAERING_2 = {
    "01": {"nokler": ["offentlig", "forsvar"], "nace": ["84"], "etikett": "offentlig administrasjon og forsvar"},
    "02": {"nokler": ["offentlig", "forsvar"], "nace": ["84"], "etikett": "offentlig administrasjon og forsvar"},
    "03": {"nokler": ["offentlig", "forsvar"], "nace": ["84"], "etikett": "offentlig administrasjon og forsvar"},
    "11": {"nokler": ["offentlig", "interesse"], "nace": ["84", "94"], "etikett": "offentlig administrasjon og organisasjoner"},
    "12": {"nokler": ["rådgivning", "bank", "finans"], "nace": ["64", "69", "70"], "etikett": "ledelse, økonomi og rådgivning"},
    "13": {"nokler": ["industri", "bygg", "transport", "olje"], "nace": ["10", "41", "42", "49"], "etikett": "produksjon, bygg og transport"},
    "14": {"nokler": ["varehandel", "servering", "hotell", "reiseliv"], "nace": ["47", "55", "56"], "etikett": "handel, overnatting og servering"},
    "21": {"nokler": ["industri", "forskning", "rådgivning", "olje", "energi"], "nace": ["71", "72"], "etikett": "teknisk rådgivning og forskning"},
    "22": {"nokler": ["helse", "omsorg", "sykehus"], "nace": ["86", "87"], "etikett": "helse og omsorg"},
    "23": {"nokler": ["utdanning", "skole", "barnehage", "høyskole", "opplæring"], "nace": ["85"], "etikett": "utdanning"},
    "24": {"nokler": ["rådgivning", "bank", "finans", "regnskap", "revisjon"], "nace": ["64", "66", "69", "70", "73"], "etikett": "økonomi, finans og rådgivning"},
    "25": {"nokler": ["programvare", "teknologi / programvare"], "sektor_start": ["Teknologi"], "nace": ["62", "63"], "etikett": "informasjon og kommunikasjon"},
    "26": {"nokler": ["rådgivning", "media", "kultur", "offentlig"], "nace": ["69", "72", "90", "91"], "etikett": "jus, kultur og samfunnsfag"},
    "31": {"nokler": ["industri", "bygg", "olje", "energi"], "nace": ["71", "41", "42"], "etikett": "teknikk, industri og bygg"},
    "32": {"nokler": ["helse", "omsorg", "sykehus"], "nace": ["86", "75"], "etikett": "helse"},
    "33": {"nokler": ["bank", "finans", "regnskap", "forsikring"], "nace": ["64", "65", "66", "69"], "etikett": "finans, regnskap og forretningstjenester"},
    "34": {"nokler": ["kultur", "idrett", "helse", "omsorg"], "nace": ["90", "93", "88"], "etikett": "kultur, idrett og sosialt arbeid"},
    "35": {"nokler": ["teknologi", "telekom", "media"], "nace": ["62", "61"], "etikett": "IKT og telekom"},
    "41": {"nokler": ["rådgivning", "offentlig"], "nace": ["82"], "etikett": "kontortjenester"},
    "42": {"nokler": ["kundesenter", "kundeservice"], "nace": ["82"], "etikett": "kundeservice og resepsjon"},
    "43": {"nokler": ["regnskap", "transport", "logistikk", "finans"], "nace": ["69", "52", "64"], "etikett": "økonomi- og logistikkmedarbeidere"},
    "44": {"nokler": ["transport", "offentlig"], "nace": ["53", "82"], "etikett": "post, arkiv og kontor"},
    "51": {"nokler": ["servering", "reiseliv", "frisering"], "nace": ["55", "56", "96"], "etikett": "personlig tjenesteyting og servering"},
    "52": {"nokler": ["varehandel", "dagligvare", "handel"], "nace": ["47"], "etikett": "varehandel"},
    "53": {"nokler": ["helse", "omsorg", "barnehage"], "nace": ["87", "88", "85"], "etikett": "pleie, omsorg og skolefritid"},
    "54": {"nokler": ["offentlig", "politi"], "nace": ["80", "84"], "etikett": "sikkerhet og beredskap"},
    "61": {"nokler": ["landbruk"], "nace": ["01"], "etikett": "jordbruk"},
    "62": {"nokler": ["sjømat", "havbruk", "fiskeri", "skog"], "nace": ["02", "03"], "etikett": "skogbruk, fiske og havbruk"},
    "71": {"nokler": ["bygg", "anlegg"], "nace": ["41", "43"], "etikett": "bygg og anlegg"},
    "72": {"nokler": ["industri", "bil"], "nace": ["25", "33", "45"], "etikett": "metall, maskin og verksted"},
    "73": {"nokler": ["industri", "grafisk", "kultur"], "nace": ["18", "32"], "etikett": "grafisk arbeid og håndverk"},
    "74": {"nokler": ["bygg", "energi", "industri"], "nace": ["43", "35"], "etikett": "elektro og installasjon"},
    "75": {"nokler": ["industri", "sjømat", "næringsmiddel"], "nace": ["10", "31"], "etikett": "næringsmiddel og håndverk"},
    "81": {"nokler": ["industri", "sjømat"], "nace": ["10", "20", "22"], "etikett": "prosessindustri"},
    "82": {"nokler": ["industri"], "nace": ["26", "27", "28"], "etikett": "industri og montasje"},
    "83": {"nokler": ["transport", "logistikk", "luftfart", "samferdsel"], "nace": ["49", "50", "51"], "etikett": "transport"},
    "91": {"nokler": ["renhold"], "nace": ["81"], "etikett": "renhold"},
    "92": {"nokler": ["sjømat", "havbruk", "landbruk"], "nace": ["01", "03"], "etikett": "jordbruk, skog og fiske"},
    "93": {"nokler": ["industri", "bygg", "transport"], "nace": ["41", "42", "52"], "etikett": "hjelpearbeid i bygg, industri og lager"},
    "94": {"nokler": ["servering"], "nace": ["56"], "etikett": "servering"},
    "95": {"nokler": ["varehandel"], "nace": ["73"], "etikett": "reklame og distribusjon"},
    "96": {"nokler": ["avfall", "miljø"], "nace": ["38", "81"], "etikett": "renovasjon og gjenvinning"},
}

NAERING_4 = {
    "1120": {"nokler": ["industri", "varehandel", "teknologi"], "nace": ["70"], "etikett": "ledelse i næringslivet"},
    "1211": {"nokler": ["bank", "finans", "rådgivning"], "nace": ["64", "69", "70"], "etikett": "økonomi og finans"},
    "1330": {"nokler": ["teknologi", "programvare", "telekom"], "nace": ["62", "63"], "etikett": "informasjon og kommunikasjon"},
    "1342": {"nokler": ["helse", "sykehus"], "nace": ["86"], "etikett": "helsetjenester"},
    "1345": {"nokler": ["utdanning", "skole"], "nace": ["85"], "etikett": "utdanning"},
    "2146": {"nokler": ["olje", "gass", "energi"], "nace": ["06", "09"], "etikett": "olje, gass og energi"},
    "2211": {"nokler": ["helse"], "nace": ["86"], "etikett": "helsetjenester"},
    "2212": {"nokler": ["helse", "sykehus"], "nace": ["86"], "etikett": "helsetjenester"},
    "2221": {"nokler": ["helse", "sykehus", "omsorg"], "nace": ["86", "87"], "etikett": "helse og omsorg"},
    "2223": {"nokler": ["helse", "sykehus", "omsorg"], "nace": ["86", "87"], "etikett": "helse og omsorg"},
    "2224": {"nokler": ["helse", "omsorg"], "nace": ["87", "88"], "etikett": "omsorg"},
    "2310": {"nokler": ["utdanning", "høyskole"], "nace": ["85"], "etikett": "høyere utdanning"},
    "2320": {"nokler": ["utdanning", "skole"], "nace": ["85"], "etikett": "videregående opplæring"},
    "2330": {"nokler": ["utdanning", "skole"], "nace": ["85"], "etikett": "videregående opplæring"},
    "2341": {"nokler": ["grunnskole"], "sektor_start": ["Utdanning", "Offentlig forvaltning / utdanning", "Offentlig / videregående opplæring"], "nace": ["85.2", "85.3"], "etikett": "grunnskole og annen skole"},
    "2342": {"nokler": ["utdanning", "barnehage"], "nace": ["85"], "etikett": "barnehage"},
    "2411": {"nokler": ["regnskap", "revisjon"], "nace": ["69.2"], "etikett": "regnskap og revisjon"},
    "2511": {"nokler": ["teknologi", "programvare"], "nace": ["62"], "etikett": "programvare og IT-tjenester"},
    "2512": {"nokler": ["programvare"], "sektor_start": ["Teknologi"], "nace": ["62"], "etikett": "programvare og IT-tjenester"},
    "2513": {"nokler": ["teknologi", "programvare", "media"], "nace": ["62", "63"], "etikett": "programvare og IT-tjenester"},
    "2514": {"nokler": ["programvare"], "sektor_start": ["Teknologi"], "nace": ["62"], "etikett": "programvare og IT-tjenester"},
    "2519": {"nokler": ["teknologi", "programvare"], "nace": ["62"], "etikett": "programvare og IT-tjenester"},
    "2521": {"nokler": ["teknologi", "programvare"], "nace": ["62", "63"], "etikett": "programvare og IT-tjenester"},
    "2522": {"nokler": ["teknologi", "programvare"], "nace": ["62"], "etikett": "programvare og IT-tjenester"},
    "2642": {"nokler": ["media"], "nace": ["58", "60"], "etikett": "media"},
    "3312": {"nokler": ["bank", "finans"], "nace": ["64"], "etikett": "bank og finans"},
    "3313": {"nokler": ["regnskap"], "nace": ["69.2"], "etikett": "regnskap"},
    "3322": {"nokler": ["varehandel", "industri"], "nace": ["46"], "etikett": "engroshandel"},
    "3512": {"nokler": ["teknologi", "telekom"], "nace": ["62"], "etikett": "IT-brukerstøtte"},
    "4110": {"nokler": ["rådgivning", "offentlig", "bank"], "nace": ["82"], "etikett": "kontortjenester"},
    "4211": {"nokler": ["bank", "finans"], "nace": ["64", "53"], "etikett": "bank og post"},
    "4222": {"nokler": ["kundesenter", "kundeservice"], "nace": ["82.2"], "etikett": "kundesentre"},
    "4223": {"nokler": ["kundesenter", "informasjon"], "nace": ["82"], "etikett": "kundesentre"},
    "4311": {"nokler": ["regnskap", "rådgivning"], "nace": ["69"], "etikett": "regnskap"},
    "5141": {"nokler": ["frisering", "frisør"], "nace": ["96.21"], "etikett": "frisering og barbering"},
    "5223": {"nokler": ["varehandel", "dagligvare", "handel"], "nace": ["47"], "etikett": "varehandel"},
    "5321": {"nokler": ["helse", "omsorg"], "nace": ["87"], "etikett": "pleie og omsorg"},
    "7115": {"nokler": ["bygg"], "nace": ["41", "43"], "etikett": "bygg og anlegg"},
    "7231": {"nokler": ["bil", "verksted"], "nace": ["45"], "etikett": "bilverksted"},
    "8332": {"nokler": ["transport", "logistikk"], "nace": ["49"], "etikett": "transport"},
}

# Ekstra søkeord som ikke alltid står som egen tittel i Yrkeskatalogen.
ALIAS = {
    "programmerer": ["2514", "2512"],
    "programmere": ["2512", "2514"],
    "utvikler": ["2512"],
    "koder": ["2512", "2514"],
    "lærer": ["2341", "2330", "2310", "2320", "2342"],
    "laerer": ["2341", "2330", "2310"],
    "sykepleier": ["2223", "2221"],
    "sjukepleier": ["2223"],
    "regnskapsfører": ["3313", "2411", "4311"],
    "regnskapsforer": ["3313", "2411"],
    "revisor": ["2411"],
    "frisør": ["5141"],
    "frisor": ["5141"],
    "kundebehandler": ["4222", "4211", "3312"],
    "kundeservice": ["4222"],
    "kundekonsulent": ["4222", "4211"],
}


def hent(url: str, dest: Path, timeout: int = 120) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        dest.write_bytes(resp.read())
    return dest


def hent_eller_cache(nokkel: str, filnavn: str) -> Path:
    dest = CACHE / filnavn
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    print(f"Henter {nokkel} …", file=sys.stderr)
    return hent(URLS[nokkel], dest)


def les_csv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def parse_isco_csv(path: Path) -> tuple[dict[str, list[str]], dict[str, str]]:
    kart = defaultdict(list)
    titler = {}
    for row in les_csv(path):
        isco = (row.get("isco08") or "").zfill(4)
        soc = (row.get("soc2010") or "").strip()
        if isco and soc and soc not in kart[isco]:
            kart[isco].append(soc)
        if isco and row.get("isco08_tittel_en"):
            titler[isco] = row["isco08_tittel_en"]
    return kart, titler


def last_bls() -> tuple[dict[str, list[str]], str]:
    dest = CACHE / "ISCO_SOC_Crosswalk.xls"
    try:
        print("Henter BLS ISCO-SOC …", file=sys.stderr)
        hent(URLS["bls_isco"], dest)
        raw = dest.read_bytes()[:20].lower()
        if raw.startswith(b"<!doctype") or raw.startswith(b"<html") or dest.stat().st_size < 1000:
            raise RuntimeError("bls.gov avviste nedlastingen")
        raise RuntimeError("nedlastet regneark erstatter ikke den lagrede CSV-kopien i dette bygget")
    except Exception as exc:
        print(f"BLS-nedlasting ikke brukt ({exc}). Bruker {BLS_FALLBACK.name}.", file=sys.stderr)
        if not BLS_FALLBACK.exists():
            raise
        kart, titler = parse_isco_csv(BLS_FALLBACK)
        return kart, titler, "BLS ISCO-08 til 2010 SOC, lagret i data/kilder/isco08_til_soc2010.csv"


def last_onet_2010_2019(path: Path) -> dict[str, list[str]]:
    try:
        import openpyxl
    except ImportError as exc:
        raise SystemExit("Installer openpyxl for å lese O*NET-krysstabellen: pip install openpyxl") from exc
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    kart = defaultdict(list)
    for row in ws.iter_rows(values_only=True):
        a, _, b, _ = (list(row) + [None, None, None, None])[:4]
        if not a or not b:
            continue
        a, b = str(a).strip(), str(b).strip()
        if not re.match(r"\d{2}-\d{4}\.\d{2}$", a):
            continue
        # Bare detaljkoden .00. Ellers dras snevre O*NET-yrker som
        # «Patient Representatives» (43-4051.03) inn i SOC-koden.
        if not a.endswith(".00"):
            continue
        soc2010 = a[:7]
        if b not in kart[soc2010]:
            kart[soc2010].append(b)
    return kart


def last_onet_2019_soc(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    kart = {}
    titler = {}
    for row in les_csv(path):
        kode = (row.get("O*NET-SOC 2019 Code") or "").strip()
        soc = (row.get("2018 SOC Code") or "").strip()
        tittel = (row.get("2018 SOC Title") or row.get("O*NET-SOC 2019 Title") or "").strip()
        if kode and soc:
            kart[kode] = soc
            if tittel:
                titler[soc] = tittel
    return kart, titler


def last_oppgaver(zip_path: Path) -> tuple[dict[str, list[dict]], dict[str, str]]:
    with zipfile.ZipFile(zip_path) as zf:
        navn = next(n for n in zf.namelist() if n.endswith("Task Statements.txt"))
        tekst = zf.read(navn).decode("utf-8")
        occ_navn = next(n for n in zf.namelist() if n.endswith("Occupation Data.txt"))
        occ_tekst = zf.read(occ_navn).decode("utf-8")
    oppgaver = defaultdict(list)
    for i, line in enumerate(tekst.splitlines()):
        if i == 0:
            continue
        deler = line.split("\t")
        if len(deler) < 4:
            continue
        oppgaver[deler[0]].append({"id": deler[1], "tekst": deler[2], "type": deler[3]})
    titler = {}
    for i, line in enumerate(occ_tekst.splitlines()):
        if i == 0:
            continue
        deler = line.split("\t")
        if len(deler) >= 2:
            titler[deler[0]] = deler[1]
    return oppgaver, titler


def siste_lonnsaar(meta: dict) -> str:
    for var in meta["variables"]:
        if var["code"] == "Tid":
            return sorted(var["values"])[-1]
    raise RuntimeError("Fant ikke år i tabell 11418")


def hent_lonn(aar: str) -> dict:
    sporring = {
        "query": [
            {"code": "MaaleMetode", "selection": {"filter": "item", "values": ["01"]}},
            {"code": "Yrke", "selection": {"filter": "all", "values": ["*"]}},
            {"code": "Sektor", "selection": {"filter": "item", "values": ["ALLE"]}},
            {"code": "Kjonn", "selection": {"filter": "item", "values": ["0"]}},
            {"code": "AvtaltVanlig", "selection": {"filter": "item", "values": ["0"]}},
            {"code": "ContentsCode", "selection": {"filter": "item", "values": ["Manedslonn"]}},
            {"code": "Tid", "selection": {"filter": "item", "values": [aar]}},
        ],
        "response": {"format": "json-stat2"},
    }
    req = urllib.request.Request(
        "https://data.ssb.no/api/v0/no/table/11418",
        data=json.dumps(sporring).encode(),
        headers={"User-Agent": UA, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def ord_i(tekst: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", (tekst or "").lower()) if len(w) > 3}


def velg_hoved_soc(soc2018: list[str], soc_tittel: dict, soc2018_tittel: dict, isco_navn: str) -> str | None:
    if not soc2018:
        return None
    maal = ord_i(isco_navn)
    best = soc2018[0]
    best_n = len(maal & ord_i(soc_tittel.get(best) or soc2018_tittel.get(best, "")))
    for s in soc2018[1:]:
        tittel = soc_tittel.get(s) or soc2018_tittel.get(s, "")
        n = len(maal & ord_i(tittel))
        if n > best_n:
            best, best_n = s, n
    return best


def naering_for(kode: str) -> dict:
    if kode in NAERING_4:
        rad = dict(NAERING_4[kode])
    else:
        rad = dict(NAERING_2.get(kode[:2], {"nokler": [], "nace": [], "etikett": "ukjent næring"}))
    rad["omtrentlig"] = True
    rad.setdefault("sektor_start", [])
    return rad


def bygg() -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    job_path = hent_eller_cache("job_exposure", "job_exposure.csv")
    pen_path = hent_eller_cache("task_penetration", "task_penetration.csv")
    zip_path = hent_eller_cache("onet_zip", "db_27_2_text.zip")
    xwalk_path = hent_eller_cache("onet_2010_2019", "onet_2010_2019.xlsx")
    soc_path = hent_eller_cache("onet_2019_soc", "onet_2019_soc.csv")
    styrk = json.loads(hent_eller_cache("styrk", "styrk08.json").read_text(encoding="utf-8"))
    yrkeskat = json.loads(hent_eller_cache("yrkeskat", "yrkeskat.json").read_text(encoding="utf-8"))
    corr = json.loads(hent_eller_cache("corr", "corr426.json").read_text(encoding="utf-8"))
    meta = json.loads(hent_eller_cache("lonn_meta", "lonn_meta.json").read_text(encoding="utf-8"))
    aar = siste_lonnsaar(meta)
    lonn_cache = CACHE / f"lonn_11418_{aar}.json"
    if not lonn_cache.exists():
        print(f"Henter SSB-lønn {aar} …", file=sys.stderr)
        lonn_cache.write_text(json.dumps(hent_lonn(aar)), encoding="utf-8")
    lonn = json.loads(lonn_cache.read_text(encoding="utf-8"))

    isco_soc, isco_tittel, bls_kilde = last_bls()
    soc2010_onet = last_onet_2010_2019(xwalk_path)
    onet_soc2018, soc2018_tittel = last_onet_2019_soc(soc_path)
    oppgaver, onet_titler = last_oppgaver(zip_path)

    eksponering = {}
    soc_tittel = {}
    for row in les_csv(job_path):
        kode = row["occ_code"].strip()
        eksponering[kode] = float(row["observed_exposure"])
        soc_tittel[kode] = row["title"].strip()

    penetrasjon = {}
    for row in les_csv(pen_path):
        penetrasjon[row["task"]] = float(row["penetration"])

    lonn_idx = lonn["dimension"]["Yrke"]["category"]["index"]
    lonn_verdi = lonn["value"]
    lonn_status = lonn.get("status") or {}

    def median_lonn(kode: str):
        if kode not in lonn_idx:
            return None, "mangler"
        i = lonn_idx[kode]
        verdi = lonn_verdi[i]
        st = lonn_status.get(str(i))
        if verdi is None:
            return None, st or "mangler"
        return int(verdi), None

    styrk_navn = {}
    styrk_forelder = {}
    for item in styrk["classificationItems"]:
        styrk_navn[item["code"]] = item["name"]
        styrk_forelder[item["code"]] = item.get("parentCode") or ""

    kat_til_styrk = {}
    for rad in corr["correspondenceMaps"]:
        kat_til_styrk[rad["sourceCode"]] = rad["targetCode"]

    titler = []
    titler_per_yrke = defaultdict(list)
    for rad in yrkeskat["codes"]:
        styrk_kode = kat_til_styrk.get(rad["code"])
        if not styrk_kode or len(styrk_kode) != 4:
            continue
        vis = visningsnavn(rad["name"])
        titler.append({"t": vis, "k": styrk_kode, "r": rad["name"]})
        if vis not in titler_per_yrke[styrk_kode]:
            titler_per_yrke[styrk_kode].append(vis)

    yrker = []
    mangler_kryss = []
    for item in styrk["classificationItems"]:
        if item.get("level") != "4":
            continue
        kode = item["code"]
        if kode == "0000":
            continue
        isco = STYRK_TIL_ISCO.get(kode, kode)
        soc2010 = list(isco_soc.get(isco) or isco_soc.get(isco[:3]) or [])
        onet_koder = []
        soc2018 = []
        lederyrke = kode.startswith("1")
        for soc in soc2010:
            for onet in soc2010_onet.get(soc, [soc + ".00"]):
                s18 = onet_soc2018.get(onet) or onet[:7]
                tittel = (soc_tittel.get(s18) or soc2018_tittel.get(s18) or "").lower()
                # BLS kobler ofte håndverksyrker også til arbeidsledere.
                # For yrker som ikke er lederyrker, behold fagkodene.
                if not lederyrke and ("supervisor" in tittel or "manager" in tittel):
                    continue
                if onet not in onet_koder:
                    onet_koder.append(onet)
                if s18 not in soc2018:
                    soc2018.append(s18)
        hoved = HOVED_SOC.get(kode) or velg_hoved_soc(soc2018, soc_tittel, soc2018_tittel, isco_tittel.get(isco, ""))
        if hoved and hoved not in soc2018:
            hoved = velg_hoved_soc(soc2018, soc_tittel, soc2018_tittel, isco_tittel.get(isco, ""))
        # Oppgaver og oppgaveandel følger den nærmeste SOC-koden.
        # Eksponeringen er fortsatt gjennomsnittet av alle koblede koder.
        oppg_koder = [k for k in onet_koder if k in oppgaver and (onet_soc2018.get(k) or k[:7]) == hoved]
        if not oppg_koder:
            oppg_koder = [k for k in onet_koder if k in oppgaver]
        if not oppg_koder:
            oppg_koder = [k for k in oppgaver if k[:7] == hoved] or [k for k in oppgaver if k[:7] in soc2018]
        sett = {}
        for ok in oppg_koder:
            for op in oppgaver[ok]:
                sett.setdefault(op["tekst"], op)
        oppg_liste = list(sett.values())
        med_bruk = [op for op in oppg_liste if penetrasjon.get(op["tekst"], 0) > 0]
        topp = sorted(
            (
                {
                    "tekst": op["tekst"],
                    "penetrasjon": round(penetrasjon.get(op["tekst"], 0), 4),
                    "type": op["type"],
                }
                for op in med_bruk
            ),
            key=lambda x: (-x["penetrasjon"], x["tekst"]),
        )[:8]
        eksp_verdier = [eksponering[s] for s in soc2018 if s in eksponering]
        lonn_kr, lonn_merke = median_lonn(kode)
        if not soc2010:
            mangler_kryss.append(kode)
        andel = (len(med_bruk) / len(oppg_liste)) if oppg_liste else None
        yrker.append(
            {
                "kode": kode,
                "navn": item["name"],
                "felt": styrk_navn.get(kode[0], ""),
                "isco": isco,
                "isco_tilnaermet": kode in STYRK_TIL_ISCO,
                "hoved_soc": hoved,
                "soc": [
                    {"kode": s, "tittel": soc_tittel.get(s) or soc2018_tittel.get(s, ""), "eksponering": eksponering.get(s)}
                    for s in soc2018
                ],
                "eksponering": round(sum(eksp_verdier) / len(eksp_verdier), 4) if eksp_verdier else None,
                "andel_oppgaver_med_bruk": round(andel, 4) if andel is not None else None,
                "oppgaver_totalt": len(oppg_liste),
                "oppgaver_med_bruk": len(med_bruk),
                "topp_oppgaver": topp,
                "lonn_median": lonn_kr,
                "lonn_merke": lonn_merke,
                "titler": titler_per_yrke.get(kode, [])[:40],
                "naering": naering_for(kode),
            }
        )

    ut = {
        "meta": {
            "bygget": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "utkast": True,
            "lonn_aar": aar,
            "lonn_tabell": "11418",
            "lonn_oppdatert": lonn.get("updated"),
            "aei_mappe": "labor_market_impacts/2026_12",
            "aei_oppdatert": "2026-12-15",
            "onet_versjon": "27.2",
            "bls_kilde": bls_kilde,
            "styrk_versjon": styrk.get("id"),
            "antall_yrker": len(yrker),
            "mangler_kryss": mangler_kryss,
            "merknad": (
                "Andel oppgaver med bruk er andelen av yrkets O*NET-oppgaver der "
                "task_penetration er større enn null. Observert eksponering er Anthropics "
                "eget yrkesmål, gjennomsnitt over koblede SOC-koder. Ingen av tallene "
                "sier at yrket forsvinner."
            ),
        },
        "alias": ALIAS,
        "yrker": yrker,
        "titler": titler,
    }
    return ut


def visningsnavn(navn: str) -> str:
    s = " ".join((navn or "").split()).strip()
    if not s:
        return s
    lav = s.lower()
    return lav[0].upper() + lav[1:]


def main():
    data = bygg()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Skrev {OUT} ({OUT.stat().st_size} byte, {data['meta']['antall_yrker']} yrker)")
    # Rask kontroll av vanlige yrker
    idx = {y["kode"]: y for y in data["yrker"]}
    for kode in ["2512", "2514", "3313", "2411", "2223", "2341", "5141", "4222", "4211"]:
        y = idx[kode]
        print(
            f"{kode} {y['navn']}: andel={y['andel_oppgaver_med_bruk']} "
            f"eksp={y['eksponering']} lønn={y['lonn_median']} "
            f"oppgaver={y['oppgaver_med_bruk']}/{y['oppgaver_totalt']} soc={[s['kode'] for s in y['soc']]}"
        )


if __name__ == "__main__":
    main()
