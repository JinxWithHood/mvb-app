"""
MVB Magdeburg Transit App - Flask Backend
==========================================
Production-quality backend serving the MVB transit app.
Provides station search, departures, journey details, connections,
and disruption scraping via HAFAS (NASA + OEBB profiles).

All endpoints return JSON. CORS is enabled globally.
The server also serves static files (frontend) from the same directory.
"""

import os
import random
import io
import re
import threading
import json
import time
import datetime
import traceback
import hashlib
import html

import requests
import pytz
from bs4 import BeautifulSoup

from flask import Flask, jsonify, request, send_from_directory, abort
from flask_cors import CORS
from pyhafas import HafasClient
from pyhafas.profile import NASAProfile, DBProfile
from pyhafas.types.fptf import Journey

# ---------------------------------------------------------------------------
# Monkeypatch pyhafas BaseParseLegHelper.parse_leg to fix KeyError: 'ctx'
# ---------------------------------------------------------------------------
from pyhafas.profile.base.helper.parse_leg import BaseParseLegHelper
from pyhafas.types.fptf import Leg, Mode

original_parse_leg = BaseParseLegHelper.parse_leg

def patched_parse_leg(self, journey, common, departure, arrival, date, jny_type="JNY", gis=None):
    if jny_type == "WALK" or jny_type == "TRSF":
        leg_origin = self.parse_lid_to_station(common['locL'][departure['locX']]['lid'])
        leg_destination = self.parse_lid_to_station(common['locL'][arrival['locX']]['lid'])
        gis_id = ""
        if gis and isinstance(gis, dict):
            gis_id = gis.get('ctx') or gis.get('id') or ""
        return Leg(
            id=gis_id,
            origin=leg_origin,
            destination=leg_destination,
            departure=self.parse_datetime(departure['dTimeS'], date),
            arrival=self.parse_datetime(arrival['aTimeS'], date),
            mode=Mode.WALKING,
            name=None,
            distance=gis.get('dist') if (gis and isinstance(gis, dict)) else None
        )
    leg = original_parse_leg(self, journey, common, departure, arrival, date, jny_type, gis)
    # pyhafas drops the terminus of the vehicle – keep it so the app shows the real direction
    try:
        leg.direction = (journey or {}).get('dirTxt') or None
    except Exception:
        pass
    # train category/number (Wagenreihung)
    try:
        prodL = (common or {}).get('prodL') or []
        px = (journey or {}).get('prodX')
        ctx = (prodL[px] if isinstance(px, int) and px < len(prodL) else {}).get('prodCtx') or {}
        leg.train_cat = (ctx.get('catOut') or ctx.get('catOutS') or '').strip() or None
        leg.train_num = str(ctx.get('num') or '').strip() or None
    except Exception:
        pass
    # who runs it (MVB, NJL, BördeBus, DB Regio …)
    try:
        prod = prodL[px] if isinstance(px, int) and px < len(prodL) else {}
        opL = (common or {}).get('opL') or []
        ox = prod.get('oprX')
        leg.operator_name = opL[ox].get('name') if isinstance(ox, int) and ox < len(opL) else None
    except Exception:
        leg.operator_name = None
    return leg

BaseParseLegHelper.parse_leg = patched_parse_leg

# Connections: also ask for the intermediate stops (pyhafas leaves the pass list off) –
# the app shows them as "N Zwischenhalte" in the Verbindungssuche.
try:
    from pyhafas.profile.base.requests.journeys import BaseJourneysRequest as _BJR
    _orig_fmt_journeys = _BJR.format_journeys_request

    # INSA (NASA) also knows the fares – marego, Sachsen-Anhalt-Tarif and DB long-distance (IC/ICE).
    # Switched off for a while by _nasa_connections if the endpoint refuses the tariff request.
    NASA_TARIFF = {'off_until': 0.0}

    def _fmt_journeys_with_passlist(self, *args, **kwargs):
        body = _orig_fmt_journeys(self, *args, **kwargs)
        try:
            body['req']['getPasslist'] = True
            stays = getattr(_VIA_STAY_TL, 'stays', None) if '_VIA_STAY_TL' in globals() else None
            for vl, st in zip(body['req'].get('viaLocL') or [], stays or []):
                if st:
                    vl['min'] = int(st)                      # minimum stay at the via stop
            if 'insa.de' in (getattr(self, 'baseUrl', '') or '') and time.time() > NASA_TARIFF['off_until']:
                body['req']['getTariff'] = True
                body['req']['trfReq'] = {'jnyCl': 2, 'cType': 'PK', 'tvlrProf': [{'type': 'E'}]}
        except Exception:
            pass
        return body
    _BJR.format_journeys_request = _fmt_journeys_with_passlist

    from pyhafas.profile.nasa.requests.journeys import NASAJourneysRequest as _NJR
    _orig_parse_nasa_journeys = _NJR.parse_journeys_request

    def _parse_nasa_journeys_with_tariff(self, data):
        journeys = _orig_parse_nasa_journeys(self, data)
        try:
            for j, raw in zip(journeys, data.res.get('outConL') or []):
                j.tariff = {'trfRes': raw.get('trfRes'), 'ovw': raw.get('ovwTrfRefL')}
        except Exception:
            pass
        return journeys
    _NJR.parse_journeys_request = _parse_nasa_journeys_with_tariff
except Exception as _ex:  # pragma: no cover
    NASA_TARIFF = {'off_until': 0.0}
    print(f"[WARN] pass list / tariff patch: {_ex}")

# ---------------------------------------------------------------------------
# Monkeypatch BaseProfile.format_products_filter to copy defaultProducts
# ---------------------------------------------------------------------------
from pyhafas.profile.base import BaseProfile

def patched_format_products_filter(self, requested_products: dict) -> dict:
    products = list(self.defaultProducts) # Copy list to prevent mutating profile defaultProducts in-place!
    for requested_product in requested_products:
        if requested_products[requested_product]:
            try:
                products.index(requested_product)
            except ValueError:
                products.append(requested_product)
        elif not requested_products[requested_product]:
            try:
                products.pop(products.index(requested_product))
            except ValueError:
                pass
    bitmask_sum = 0
    for product in products:
        try:
            for product_bitmask in self.availableProducts[product]:
                bitmask_sum += product_bitmask
        except KeyError:
            from pyhafas.exceptions.product import ProductNotAvailableError
            raise ProductNotAvailableError(
                'The product "{}" is not available in chosen profile.'.format(product))
    return {
        'type': 'PROD',
        'mode': 'INC',
        'value': str(bitmask_sum)
    }

BaseProfile.format_products_filter = patched_format_products_filter

# ---------------------------------------------------------------------------
# Monkeypatch BaseStationBoardRequest.parse_station_board_request
# ---------------------------------------------------------------------------
from pyhafas.profile.base import BaseStationBoardRequest

original_parse_station_board_request = BaseStationBoardRequest.parse_station_board_request

def patched_parse_station_board_request(self, data, departure_arrival_prefix: str):
    legs = original_parse_station_board_request(self, data, departure_arrival_prefix)
    if data and hasattr(data, 'res') and isinstance(data.res, dict):
        jnyL = data.res.get('jnyL', [])
        common = getattr(data, 'common', {}) or {}
        remL = common.get('remL', [])
        himL = common.get('himL', [])
        for i, leg in enumerate(legs):
            if i < len(jnyL):
                raw_leg = jnyL[i]
                leg_msgs = []
                leg_hims = []
                for m in raw_leg.get('msgL', []):
                    m_type = m.get('type')
                    if m_type == 'REM':
                        rx = m.get('remX')
                        if rx is not None and rx < len(remL):
                            rem_item = remL[rx]
                            leg_msgs.append(rem_item.get('txtN') or rem_item.get('txtL') or '')
                    elif m_type == 'HIM':
                        hx = m.get('himX')
                        if hx is not None and hx < len(himL):
                            him_item = himL[hx]
                            leg_hims.append(him_item)
                leg.messages = leg_msgs
                leg.him_messages = leg_hims
                leg.raw_jny = raw_leg
                try:
                    _attach_train_meta(leg, raw_leg, common)
                except Exception:
                    pass
    return legs

BaseStationBoardRequest.parse_station_board_request = patched_parse_station_board_request


def _attach_train_meta(leg, raw_leg, common):
    """Train category/number (for the Wagenreihung) and expected occupancy per class."""
    prodL = common.get('prodL') or []
    px = raw_leg.get('prodX')
    prod = prodL[px] if isinstance(px, int) and px < len(prodL) else {}
    ctx = prod.get('prodCtx') or {}
    leg.train_cat = (ctx.get('catOut') or ctx.get('catOutS') or '').strip() or None
    leg.train_num = str(ctx.get('num') or '').strip() or None
    occ = {}
    tcocL = common.get('tcocL') or []
    stop = raw_leg.get('stbStop') or {}
    for i in ((stop.get('dTrnCmpSX') or {}).get('tcocX') or []):
        if isinstance(i, int) and i < len(tcocL):
            t = tcocL[i] or {}
            k = {'FIRST': '1', 'SECOND': '2'}.get(t.get('c'))
            if k and t.get('r'):
                occ[k] = int(t['r'])
    leg.occupancy = occ or None


def get_profile_products(client, allowed_modes):
    """
    Map generalized allowed_modes keys to profile-specific product names.
    allowed_modes: dict of {'tram': bool, 'bus': bool, 'regional': bool, 'express': bool, 'sbahn': bool}
    """
    profile_class_name = client.profile.__class__.__name__
    products = {}
    
    tram = allowed_modes.get('tram', True)
    bus = allowed_modes.get('bus', True)
    regional = allowed_modes.get('regional', True)
    express = allowed_modes.get('express', True)
    sbahn = allowed_modes.get('sbahn', True)

    if "NASAProfile" in profile_class_name:
        products['tram'] = tram
        products['bus'] = bus
        products['regional'] = regional
        products['suburban'] = sbahn
        products['long_distance'] = express
        products['long_distance_express'] = express
    else:
        products['tram'] = tram
        products['bus'] = bus
        products['regional'] = regional
        products['regional_express'] = regional
        products['suburban'] = sbahn
        products['long_distance'] = express
        products['long_distance_express'] = express
        
    return products

# ---------------------------------------------------------------------------
# Timezone
# ---------------------------------------------------------------------------
local_tz = pytz.timezone("Europe/Berlin")

# ---------------------------------------------------------------------------
# Custom OEBB HAFAS Profile (national rail routing via Austrian endpoint)
# ---------------------------------------------------------------------------
class OEBBProfile(DBProfile):
    """
    Subclass of DBProfile that targets the ÖBB HAFAS endpoint.
    Used as a fallback / secondary client for national rail routing
    and stations outside the NASA (Saxony-Anhalt) network.
    """
    baseUrl = "https://fahrplan.oebb.at/bin/mgate.exe"
    defaultUserAgent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
    salt = None
    addChecksum = False
    locale = 'de-AT'
    timezone = pytz.timezone('Europe/Vienna')
    requestBody = {
        'client': {
            'id': 'OEBB',
            'type': 'WEB',
            'name': 'webapp',
            'l': 'vs_webapp'
        },
        'ver': '1.67',
        'lang': 'deu',
        'auth': {
            'type': 'AID',
            'aid': 'OWDL4fE4ixNiPBBm'
        }
    }

    def parse_journeys_request(self, data):
        """Override to handle OEBB-specific journey response structure."""
        journeys = []
        for jny in data.res.get('outConL', []):
            date = self.parse_date(jny['date'])
            journeys.append(
                Journey(
                    jny.get('ctxRecon', ''),
                    date=date,
                    duration=self.parse_timedelta(jny['dur']),
                    legs=self.parse_legs(jny, data.common, date)
                )
            )
        return journeys


# ---------------------------------------------------------------------------
# Flask App Initialisation
# ---------------------------------------------------------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PUBLIC_DIR = os.path.join(BASE_DIR, 'public')   # only this folder is served to the browser
CACHE_DIR = os.path.join(BASE_DIR, 'cache')     # runtime caches (not part of the repo)
os.makedirs(CACHE_DIR, exist_ok=True)

app = Flask(__name__, static_folder=PUBLIC_DIR, static_url_path='')
try:
    # gzip/brotli for HTML, JS, CSS and JSON – saves ~70 % of the (limited) free bandwidth
    from flask_compress import Compress
    Compress(app)

    @app.after_request
    def _allow_static_compression(resp):
        # static files are streamed (direct_passthrough), which flask-compress skips – buffer text files
        if resp.direct_passthrough and (resp.mimetype or '').startswith(('text/', 'application/javascript', 'application/json', 'application/manifest', 'image/svg')):
            resp.direct_passthrough = False
        return resp
except Exception:
    pass
CORS(app)

app.config['MAX_CONTENT_LENGTH'] = 64 * 1024   # API takes tiny JSON bodies only


@app.after_request
def add_header(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), payment=()')
    if request.is_secure or request.headers.get('X-Forwarded-Proto') == 'https':
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000')
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

# ---------------------------------------------------------------------------
# HAFAS Client Initialisation (graceful – app works even if clients fail)
# ---------------------------------------------------------------------------
try:
    nasa_client = HafasClient(NASAProfile())
except Exception as e:
    print(f"[WARN] Could not initialise NASA client: {e}")
    nasa_client = None

# The old DB HAFAS (reiseauskunft.bahn.de) was switched off by Deutsche Bahn – the host no longer
# exists, every call only produced "Failed to resolve" warnings. bahn.de data comes via dbweb.py.
db_client = None

try:
    oebb_client = HafasClient(OEBBProfile())
except Exception as e:
    print(f"[WARN] Could not initialise OEBB client: {e}")
    oebb_client = None

# Legacy alias
client = nasa_client

# ---------------------------------------------------------------------------
# LINE_COLORS – canonical hex colours for every MVB line
# ---------------------------------------------------------------------------
LINE_COLORS = {
    # Tram lines
    '1':  '#B22052',
    '2':  '#5566A4',
    '3':  '#F5D300',
    '4':  '#7FC600',
    '5':  '#BA832C',
    '6':  '#6E3B90',
    '8':  '#F0A500',
    '9':  '#006651',
    '10': '#2796B6',
    '13': '#3A4136',
    # SEV lines (MVB Schienenersatzverkehr)
    '40': '#FF6F00',
    '41': '#B22052',
    '42': '#5566A4',
    '43': '#F5D300',
    '44': '#7FC600',
    '45': '#BA832C',
    '46': '#6E3B90',
    '47': '#E70097',
    '48': '#F0A500',
    '49': '#006651',
    # Bus lines
    '51': '#5566A4',
    '52': '#F0A500',
    '53': '#F5D300',
    '54': '#7FC600',
    '55': '#BA832C',
    '56': '#E1C700',
    '57': '#E70097',
    '58': '#008B8B',
    '59': '#006651',
    '61': '#2796B6',
    '66': '#B13507',
    '69': '#6E3B90',
    '71': '#CC1F2F',
    '72': '#006EB7',
    '73': '#3A4136',
    # S-Bahn
    'S1': '#00975F',
    'S':  '#00975F',
    # HSB
    'HSB': '#8B0000',
    # KVG
    'KVG9': '#ADB9A6',
    # Night lines
    'N1': '#B22052',
    'N2': '#6E3B90',
    'N3': '#CC1F2F',
    'N4': '#007757',
    'N5': '#F5D300',
    'N6': '#F0A500',
    'N7': '#2796B6',
    'N8': '#C7066E',
    'N9': '#E73F0C',
}

# ---------------------------------------------------------------------------
# FALLBACK_ROUTES – stop sequences for Magdeburg tram + select bus lines
# Used when HAFAS journey-detail calls fail, to still show useful data.
# ---------------------------------------------------------------------------
FALLBACK_ROUTES = {
    "1": [
        "Lerchenwuhne", "Kastanienweg", "Milchweg", "Neustädter Platz", "Krähenstieg",
        "Kastanienstraße", "Zoo", "S-Bahnhof Neustadt", "Mittagstraße", "Lübecker Straße",
        "Alte Neustadt", "Universitätsbibliothek", "Opernhaus", "Katharinenturm",
        "Alter Markt", "Goldschmiedebrücke", "Domplatz", "Hasselbachplatz", "Planckstraße",
        "AMO/Kulturhaus", "Leipziger Straße", "Schleiermacherstraße", "Semmelweisstraße",
        "Südfriedhof", "Sudenburg"
    ],
    "2": [
        "Westerhüsen", "Salbke", "Buckau Wasserwerk", "S-Bahnhof Buckau", "Warschauer Straße",
        "Hasselbachplatz", "Domplatz", "Goldschmiedebrücke", "Alter Markt", "Katharinenturm",
        "Opernhaus", "Universitätsbibliothek", "Alte Neustadt", "Pfälzer Straße", "Neustädter Bierweg"
    ],
    "3": [
        "Olvenstedter Platz", "Klinikum Olvenstedt", "Bruno-Beye-Ring", "Sternstraße",
        "Damaschkeplatz", "Hauptbahnhof", "Alter Markt", "Domplatz", "Hasselbachplatz",
        "Leipziger Straße", "Südfriedhof", "Reform"
    ],
    "4": [
        "Klinikum Olvenstedt", "Klinikum Nord", "Albert-Vater-Straße", "Damaschkeplatz",
        "Hauptbahnhof", "Alter Markt", "Goldschmiedebrücke", "Allee-Center", "Zollhaus",
        "Cracau"
    ],
    "5": [
        "Klinikum Olvenstedt", "Klinikum Nord", "Albert-Vater-Straße", "Damaschkeplatz",
        "Hauptbahnhof", "Alter Markt", "Goldschmiedebrücke", "Allee-Center", "Zollhaus",
        "Messegelände"
    ],
    "6": [
        "Diesdorf", "Schleibnitzstraße", "Westring", "Spielhagenstraße", "Damaschkeplatz",
        "Hauptbahnhof", "Alter Markt", "Opernhaus", "Universität", "Jerichower Platz",
        "Herrenkrug"
    ],
    "8": [
        "Westerhüsen", "Salbke", "Buckau Wasserwerk", "S-Bahnhof Buckau", "Hasselbachplatz",
        "Domplatz", "Alter Markt", "Katharinenturm", "Opernhaus", "Neustädter See"
    ],
    "9": [
        "Reform", "Kirschweg", "Werner-von-Siemens-Ring", "Planetenweg", "Bördepark",
        "Flugplatz", "Hopfengarten", "Leipziger Straße", "Hasselbachplatz", "Domplatz",
        "Alter Markt", "Katharinenturm", "Opernhaus", "Universität", "Alte Neustadt",
        "Neustädter See"
    ],
    "10": [
        "Sudenburg", "Ambrosiusplatz", "Westring", "Spielhagenstraße", "Braunlager Straße",
        "Jordanstraße", "Hasselbachplatz", "Domplatz", "Goldschmiedebrücke", "Alter Markt",
        "Katharinenturm", "Opernhaus", "Universität", "Alte Neustadt", "Barleber See"
    ],
    "13": [
        "Gentechnologielabor", "Kastanienstraße", "S-Bahnhof Neustadt", "Mittagstraße",
        "Lübecker Straße", "Universitätsbibliothek", "Opernhaus", "Katharinenturm", "Alter Markt"
    ],
    "57": [
        "Reform", "Bördepark Ost", "Pallasweg", "Merkurweg",
        "Flugplatz/Technisches Hilfswerk (Lindenhof)",
        "Am Hopfengarten", "Weinbrennerallee", "Leipziger Chaussee", "Freibad Süd",
        "Brenneckestr.", "Universitätsklinikum", "Fermersleber Weg", "Südfriedhof",
        "Raiffeisenstr.", "Dodendorfer Str.", "S-Bahnhof Buckau/Puppentheater",
        "Benediktinerstr./Gesellschaftshaus", "AMO/Steubenallee"
    ],
}


# ===================================================================
#  HELPER FUNCTIONS
# ===================================================================

def parse_hafas_time(time_str: str) -> int:
    """
    Parse a HAFAS time string (HHMMSS or HHMM) into total minutes since midnight.
    Handles day-overflow times like '250000' (01:00 next day → 1500 min).
    """
    if not time_str:
        return 0
    try:
        _, _, total_mins = parse_hafas_time_string(time_str)
        return total_mins
    except Exception:
        return 0


def parse_hafas_time_string(s: str):
    """
    Parses any HAFAS time string (8-digit DDHHMMSS, 7-digit DHHMMSS, 6-digit HHMMSS, or 4-digit HHMM)
    into:
    - time_str: 'HH:MM' (formatted 24h time, e.g. '00:05')
    - day_offset: int (number of days added, e.g. 0 or 1)
    - total_minutes: int (minutes from midnight of start date, e.g. 1445)
    """
    if not s:
        return None, 0, 0
    s = s.strip()
    day_offset = 0
    hour = 0
    minute = 0

    try:
        if len(s) == 8:
            # DDHHMMSS format (e.g. '01000500' -> day 1, 00:05)
            day_offset = int(s[0:2])
            hour = int(s[2:4])
            minute = int(s[4:6])
        elif len(s) == 7:
            # DHHMMSS format (e.g. '1000500' -> day 1, 00:05)
            day_offset = int(s[0:1])
            hour = int(s[1:3])
            minute = int(s[3:5])
        elif len(s) >= 4:
            # HHMMSS or HHMM format (e.g. '234000' or '250500')
            raw_hour = int(s[0:2])
            day_offset = raw_hour // 24
            hour = raw_hour % 24
            minute = int(s[2:4])
        else:
            return None, 0, 0

        time_fmt = f"{hour:02d}:{minute:02d}"
        total_mins = day_offset * 1440 + hour * 60 + minute
        return time_fmt, day_offset, total_mins
    except Exception:
        return None, 0, 0


def clean_db_line_name(name: str) -> str:
    """
    Clean up DB train names (e.g. 'S S5 (Zug-Nr. 5575)' -> 'S5', 'RE3 (Zug-Nr. 3309)' -> 'RE3').
    Supports non-breaking spaces (\xa0) and multiple spaces.
    """
    if not name:
        return ""
    # Normalize all whitespaces (including non-breaking spaces \xa0) to single space
    name = re.sub(r'\s+', ' ', name).strip()
    # Remove "(Zug-Nr. ...)"
    name = re.sub(r'\s*\(Zug-Nr\..*?\)', '', name)
    name = re.sub(r'\s*Zug-Nr\..*$', '', name)
    # Remove leading DB prefix like "DB S1" -> "S1", "DB RE1" -> "RE1", "DB IC" -> "IC"
    name = re.sub(r'^DB\s+', '', name, flags=re.IGNORECASE)
    # Remove double S prefix like "S S3" -> "S3"
    name = re.sub(r'^S\s+S(\d+)', r'S\1', name)
    # Remove "Bus " prefix from train replacement buses (e.g. "Bus S1" -> "S1", "Bus RE1" -> "RE1")
    name = re.sub(r'^bus\s+(s\d+|re\d+|rb\d+)', r'\1', name, flags=re.IGNORECASE)
    return name.strip()


def normalize_line_name(name: str) -> str:
    """
    Strip common transit prefixes (Str, Tram, Bus, etc.) from a line name
    and return the bare number/identifier.
    """
    if not name:
        return ""
    result = re.sub(r'^(?:Str|STR|str|Tram|TRAM|tram|Bus|BUS|bus|Nachtbus|Linie|LINIE|linie|Line|LINE|line|SEV|sev)\s*', '', name, flags=re.IGNORECASE).strip()
    return result


SEV_INFO_MAP = {
    "40": "Schienenersatzverkehr",
    "41": "Schienenersatzverkehr",
    "42": "Schienenersatzverkehr",
    "43": "Schienenersatzverkehr Sperrung Hallische Str.",
    "44": "Schienenersatzverkehr",
    "45": "Schienenersatzverkehr",
    "46": "Schienenersatzverkehr",
    "47": "Schienenersatzverkehr",
    "48": "Schienenersatzverkehr Sperrung Alter Markt",
    "49": "Schienenersatzverkehr",
}


def classify_line_type(line_name: str, mode_name: str = None, operator_name: str = None) -> str:
    """
    Classify a transit line into one of: 'tram', 'bus', 'sbahn', 'regional', 'express', 'hsb', 'sev', 'walk'.
    Uses heuristics based on line name, operator, and optional HAFAS mode string.
    Lines 40-49 are classified as 'sev' ONLY for MVB (Magdeburger Verkehrsbetriebe).
    """
    if not line_name:
        return "walk"
    if mode_name == 'WALKING':
        return "walk"

    line_lower = line_name.lower().strip()
    op_lower = (operator_name or "").lower().strip()

    # HSB (Harzer Schmalspurbahnen / Brockenbahn)
    if any(k in line_lower or k in op_lower for k in ["hsb", "harzer schmalspur", "brocken", "selketal", "harzquer", "dampf"]):
        return "hsb"

    # Express: ICE, IC, EC, ECE, TGV, RJ, RJX, etc.
    express_keywords = ["ice", "ic", "ec", "ece", "tgv", "rj", "rjx"]
    if any(k == line_lower or line_lower.startswith(k + " ") or line_lower.startswith(k)
           for k in express_keywords):
        return "express"

    # S-Bahn: S1, S 1, S-Bahn, DB S1, etc. (MUST NOT match Str / Tram)
    if not line_lower.startswith("str") and not line_lower.startswith("tram"):
        if (line_lower.startswith("s-bahn") or
            line_lower.startswith("sbahn") or
            line_lower.startswith("s ") or
            bool(re.search(r'\b(s|sbahn|s-bahn)\s*\d+\b', line_lower)) or
            bool(re.match(r'^s\s*\d+', line_lower)) or
            (line_lower.startswith('s') and len(line_lower) > 1 and line_lower[1:].isdigit())):
            return "sbahn"

    # Regional: RE, RB, ERB, etc.
    is_regional = (
        any(line_lower.startswith(k) for k in ["re", "rb", "erb"]) or
        "regional" in line_lower
    )
    if is_regional:
        return "regional"

    # Digits extraction
    clean_num = (line_name.replace(" ", "")
                 .replace("Str", "").replace("STR", "").replace("str", "")
                 .replace("Tram", "").replace("TRAM", "").replace("tram", "")
                 .replace("Bus", "").replace("BUS", "").replace("bus", "")
                 .replace("Linie", "").replace("LINIE", "").replace("linie", "")
                 .replace("SEV", "").replace("sev", "")
                 .replace("Line", "").strip())
    is_num = clean_num.isdigit()

    # Check MVB SEV: lines 40-49 ONLY for MVB (Magdeburg)
    is_mvb = (not operator_name or "mvb" in op_lower or "magdeburg" in op_lower)
    if is_num and 40 <= int(clean_num) <= 49 and is_mvb:
        return "sev"

    # Tram: Tram, Str, or numeric <= 15 (MVB city network)
    is_tram = (
        any(x in line_lower for x in ["str", "tram"]) or
        (is_num and int(clean_num) <= 15 and is_mvb) or
        (line_lower.startswith("n") and clean_num.replace("n", "").replace("N", "").isdigit() and is_mvb)
    )
    if is_tram:
        return "tram"

    return "bus"


def clean_request_stop_note(note_text: str, stop_name: str = "") -> str:
    """Clean and deduplicate raw HAFAS Bedarfshalt notes."""
    if not note_text:
        return "Halt bei Bedarf"
    t = note_text.strip()
    
    # Strip any trailing parenthesized expressions at the very end
    # e.g., (Zeddenick (Sachsen-Anhalt) (Bus))
    while t.endswith(')'):
        paren_depth = 0
        cut_idx = -1
        for i in range(len(t) - 1, -1, -1):
            if t[i] == ')':
                paren_depth += 1
            elif t[i] == '(':
                paren_depth -= 1
                if paren_depth == 0:
                    cut_idx = i
                    break
        if cut_idx != -1:
            t = t[:cut_idx].strip()
        else:
            break

    # Deduplicate repeated sentences or phrases
    parts = [p.strip() for p in t.split('.') if p.strip()]
    seen = []
    for p in parts:
        p_low = p.lower()
        if not any(p_low == s.lower() or p_low in s.lower() for s in seen):
            seen.append(p)
    
    if seen:
        t = '. '.join(seen)
        if not t.endswith('.'):
            t += '.'

    t = re.sub(r'\s+', ' ', t).strip()
    return t


def normalize_station_name(name: str) -> str:
    """Normalize station names for comparison and route matching."""
    if not name:
        return ""
    n = name.lower().replace("magdeburg,", "").replace("magdeburg", "")
    n = re.sub(r'\(.*?\)', '', n)
    n = n.replace("straße", "str.").replace("strasse", "str.")
    n = n.replace("hauptbahnhof", "hbf").replace("s-bahnhof", "s-bf")
    return re.sub(r'\s+', ' ', n).strip()


def detect_diversion(line_name: str, direction: str, messages: list = None,
                     him_messages: list = None, station_name: str = None) -> dict:
    """
    Detects if a trip or departure is affected by an active diversion (Umleitung).
    Returns a dictionary with full diversion parameters or None.
    """
    messages = messages or []
    him_messages = him_messages or []
    line_norm = normalize_line_name(line_name)
    stat_norm = normalize_station_name(station_name or "")

    # Generic HIM / Umleitung parsing (only real HAFAS messages, no hard-coded routes)
    for him in him_messages:
        head = him.get('head', '')
        text = him.get('text', '')
        comb = head + " " + text
        if 'umleitung' in comb.lower() or 'gesperrt' in comb.lower():
            m_route = re.search(
                r'Die\s+(?:Linie\s+|Str\s+|Bus\s*)?(\d+|[A-Z0-9]+)\s+fährt\s+ab\s+([A-Za-z0-9\.\-\s]+?)\s+Umleitung(?:\s+als\s+Ringfahrt)?\s+über\s+(.+?)\s+zur\s+Haltestelle\s+([^,\.]+)',
                comb, re.IGNORECASE
            )
            if m_route and normalize_line_name(m_route.group(1)) == line_norm:
                from_st = m_route.group(2).strip()
                via_str = m_route.group(3).strip()
                to_st = m_route.group(4).strip()
                
                cancelled_list = []
                m_canc = re.search(r'Die\s+Haltestellen\s+(.+?)\s+entfallen', comb, re.IGNORECASE)
                if m_canc:
                    cancelled_list = [s.strip() for s in re.split(r'[,und]+', m_canc.group(1)) if s.strip()]
                    
                repl_str = ""
                m_repl = re.search(r'Ersatzverkehr(?:\s+Richtung\s+[^:]+)?:?\s*(.+)', comb, re.IGNORECASE)
                if m_repl:
                    repl_str = m_repl.group(1).strip()
                    
                st_canc = any(normalize_station_name(cs) in stat_norm for cs in cancelled_list if stat_norm)
                return {
                    "isDiverted": True,
                    "title": head or "Umleitung",
                    "text": re.sub(r'<[^>]+>', ' ', text).strip(),
                    "line": line_norm,
                    "fromStation": from_st,
                    "originalDirection": direction,
                    "newDirection": to_st,
                    "cancelledStops": cancelled_list,
                    "diversionStops": [s.strip() for s in re.split(r'[,und]+', via_str) if s.strip()] + [to_st],
                    "replacement": repl_str,
                    "stationCancelled": st_canc
                }

    return None



def get_line_color(line_name: str, operator_name: str = None) -> str:
    """
    Look up the canonical hex colour for a transit line.
    If operator_name is not 'MVB', returns standard colors for that operator.
    For MVB, returns the canonical line color from LINE_COLORS.
    """
    if not line_name:
        return '#888888'

    raw_clean = line_name.strip()
    norm_key = normalize_line_name(line_name)
    line_lower = line_name.lower().replace(" ", "")
    op_clean = operator_name.upper().replace(" ", "") if operator_name else ""

    # 1. Direct LINE_COLORS lookup first (matches '1', '2', '9', 'Str 9', '48', 'N1', etc.)
    for k in [norm_key, norm_key.replace(" ", ""), raw_clean, raw_clean.replace(" ", "")]:
        if k in LINE_COLORS:
            return LINE_COLORS[k]

    digits = ''.join(c for c in norm_key if c.isdigit())
    if digits and digits in LINE_COLORS:
        return LINE_COLORS[digits]

    # HSB (Harzer Schmalspurbahnen / Brockenbahn)
    if "HSB" in op_clean or any(k in line_lower for k in ["hsb", "brocken", "harzer", "selketal", "harzquer", "dampf"]):
        return '#8B0000'

    # S-Bahn (e.g. S1, S2, but NEVER Str / Tram)
    if not line_lower.startswith('str') and not line_lower.startswith('tram'):
        if (line_lower.startswith('s-bahn') or
            line_lower.startswith('sbahn') or
            re.match(r'^s\s*\d+', line_lower) or
            line_lower == 's'):
            return '#00975F'

    # 2. Enforce operator-specific coloring for non-MVB trains/buses
    if "ODEG" in op_clean:
        return '#2C6930'
    elif "PVGS" in op_clean:
        return '#0A356A'
    elif "BÖRDE" in op_clean or "BOERDE" in op_clean:
        return '#2C7E9C'
    elif "NJL" in op_clean:
        return '#10355C'
    elif "KVG" in op_clean:
        return '#EE9A00'
    elif "FLIX" in op_clean:
        return '#73C000'
    elif "HAVAG" in op_clean:
        return '#D01B13'
    elif "METRONOM" in op_clean:
        return '#004F9F'
    elif "DB" in op_clean or "DEUTSCHEBAHN" in op_clean:
        if line_name.lower().startswith('s'):
            return '#00975F'
        return '#C00000'

    # 3. Fallback color
    if line_lower.startswith('str') or line_lower.startswith('tram'):
        return '#006651'  # Default MVB tram green
    elif line_lower.startswith('s') and any(c.isdigit() for c in line_lower) and not line_lower.startswith('str'):
        return '#00975F'  # Default S-Bahn green
    elif line_lower.startswith('re') or line_lower.startswith('rb'):
        return '#C00000'  # Default RE/RB red
    return '#5F7D95'  # Default bus slate blue


def _compute_estimated_time(time_str: str, delay: int) -> str:
    """
    Given a planned time string 'HH:MM' and delay in minutes,
    return the estimated arrival/departure time string.
    Only meaningful when delay >= 5.
    """
    if not time_str or delay is None:
        return None
    try:
        parts = time_str.split(":")
        h, m = int(parts[0]), int(parts[1])
        total = h * 60 + m + delay
        return f"{(total // 60) % 24:02d}:{total % 60:02d}"
    except Exception:
        return None


def _realtime_status(delay, cancelled: bool = False) -> str:
    """Derive a human-friendly realtime status label."""
    if cancelled:
        return "cancelled"
    if delay is None:
        return "noData"
    if delay <= 1:
        return "onTime"
    return "delayed"


def generate_fallback_journey(line: str, direction: str, start_time_str: str,
                              delay: int, station_name: str = None, date_str: str = None):
    """
    Build a synthetic journey response from FALLBACK_ROUTES when HAFAS
    journey-detail calls fail.  Returns a Flask JSON response.
    """
    line_norm = normalize_line_name(line)
    stops_list = FALLBACK_ROUTES.get(line_norm)

    if not stops_list:
        origin_name = station_name if station_name else "Start"
        dest_name = direction if direction else "Ziel"
        stops_list = [origin_name]
        if dest_name.lower().replace("magdeburg,", "").strip() != origin_name.lower().replace("magdeburg,", "").strip():
            stops_list.append(dest_name)
    else:
        stops_list = list(stops_list)  # copy so we can reverse safely

    # Prefix "Magdeburg, " to bare stop names
    stops_list = [s if s.startswith("Magdeburg") else f"Magdeburg, {s}" for s in stops_list]

    # Try to orient the list so it ends at the direction
    dir_lower = direction.lower() if direction else ""
    if len(stops_list) > 1:
        start_stop = stops_list[0].lower()
        end_stop = stops_list[-1].lower()
        start_words = start_stop.replace("magdeburg,", "").strip().split()
        end_words = end_stop.replace("magdeburg,", "").strip().split()
        if (any(w in dir_lower for w in start_words) and
                not any(w in dir_lower for w in end_words)):
            stops_list.reverse()

    # Find the index of the current station in the list
    idx = 0
    if station_name:
        stat_lower = station_name.lower().replace("magdeburg,", "").strip()
        for i, stop in enumerate(stops_list):
            stop_clean = stop.lower().replace("magdeburg,", "").strip()
            if stat_lower in stop_clean or stop_clean in stat_lower:
                idx = i
                break

    # Build time anchors
    try:
        parts = start_time_str.split(":")
        h, m = int(parts[0]), int(parts[1])
        now = datetime.datetime.now(local_tz)
        anchor_dt = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if date_str:
            try:
                d = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
                anchor_dt = anchor_dt.replace(year=d.year, month=d.month, day=d.day)
            except ValueError:
                pass
    except Exception:
        anchor_dt = datetime.datetime.now(local_tz)

    now_ts = datetime.datetime.now(local_tz).timestamp()
    total_stops = len(stops_list)
    vehicle_pos = 0  # will be updated below

    stops = []
    for i, name in enumerate(stops_list):
        diff_min = (i - idx) * 2
        stop_dt = anchor_dt + datetime.timedelta(minutes=diff_min)

        # Slight delay variations along the route
        stop_delay = delay
        if i < idx:
            stop_delay = max(0, delay - (idx - i) // 2)
        elif i > idx:
            stop_delay = delay + (i - idx) // 3

        actual_dt = stop_dt + datetime.timedelta(minutes=stop_delay)
        passed = actual_dt.timestamp() < now_ts
        time_str = stop_dt.strftime('%H:%M')
        day_offset = (stop_dt.date() - datetime.datetime.now(local_tz).date()).days

        estimated = _compute_estimated_time(time_str, stop_delay) if stop_delay >= 5 else None
        if passed:
            vehicle_pos = i

        stops.append({
            "name": name,
            "time": time_str,
            "delay": stop_delay,
            "passed": passed,
            "platform": "",
            "cancelled": False,
            "day_offset": day_offset,
            "estimatedTime": estimated,
            "isVehicleHere": False,  # will be set below
            "isRequestStop": False,
            "requestStopNote": None
        })

    # Mark the vehicle position
    if 0 <= vehicle_pos < len(stops):
        stops[vehicle_pos]["isVehicleHere"] = True

    line_color = get_line_color(line)
    progress = int((vehicle_pos / max(total_stops - 1, 1)) * 100)

    j_line_clean = line.lower().replace(" ", "")
    if any(k in j_line_clean for k in ['hsb', 'brocken', 'harzer', 'selketal', 'harzquer', 'dampf']):
        operator_name = "HSB"
    elif j_line_clean == 're1':
        operator_name = "ODEG"
    elif j_line_clean.startswith('str') or j_line_clean.startswith('tram') or j_line_clean.startswith('bus'):
        operator_name = "MVB"
    elif j_line_clean.startswith('re') or j_line_clean.startswith('rb') or j_line_clean.startswith('s') or j_line_clean.startswith('ice') or j_line_clean.startswith('ic'):
        operator_name = "DB"
    else:
        operator_name = "MVB"

    line_type = classify_line_type(line, operator_name=operator_name)
    line_color = get_line_color(line, operator_name=operator_name)

    clean_j_num = normalize_line_name(line)
    sev_info = SEV_INFO_MAP.get(clean_j_num, "Schienenersatzverkehr") if line_type == "sev" else None
    messages = []
    if sev_info:
        messages.append({"text": sev_info, "warning": False, "is_sev": True})

    return jsonify({
        "line": line,
        "direction": direction if direction else (stops_list[-1] if stops_list else "Endstation"),
        "lineColor": line_color,
        "vehiclePosition": vehicle_pos,
        "progressPercent": progress,
        "totalStops": total_stops,
        "trip_num": None,
        "messages": messages,
        "stops": stops,
        "type": line_type,
        "isSEV": (line_type == "sev"),
        "sev_info": sev_info,
        "operator": operator_name
    })


# ===================================================================
#  ROUTES
# ===================================================================

@app.route('/')
def index():
    """Serve the frontend SPA."""
    return send_from_directory(PUBLIC_DIR, 'index.html')


# -------------------------------------------------------------------
# GET /api/search  —  Station search
# -------------------------------------------------------------------
# DB station numbers (EVA) of train stations by name. INSA hands out its own numbers for some of them.
_EVA_BY_NAME = {
    'magdeburg hbf': '8010224', 'magdeburg-neustadt': '8010226', 'magdeburg herrenkrug': '8013455',
    'magdeburg-buckau': '8013456', 'biederitz': '8010047',
}
_eva_lock = threading.Lock()


def _eva_key(name):
    return re.sub(r'\s+', ' ', str(name or '').strip().lower())


def _eva_lookup(name):
    key = _eva_key(name)
    with _eva_lock:
        if key in _EVA_BY_NAME:
            return _EVA_BY_NAME[key]
    eva = None
    try:
        for loc in (nasa_client.locations(name) if nasa_client else [])[:6]:
            cand = formation.eva_from_station_id(getattr(loc, 'id', None))
            if cand and _eva_key(getattr(loc, 'name', '')) == key:
                eva = cand
                break
    except Exception as ex:
        print(f"[WARN] eva lookup {name}: {ex}")
        return None                      # try again next time
    with _eva_lock:
        _EVA_BY_NAME[key] = eva          # also remember "none" so we don't ask again
    return eva


def _fill_missing_eva(stops):
    todo = [st for st in stops if not st.get('eva') and st.get('name')]
    if not todo:
        return
    from concurrent.futures import ThreadPoolExecutor, wait as _fwait
    ex = ThreadPoolExecutor(max_workers=4)
    futs = {ex.submit(_eva_lookup, st['name']): st for st in todo[:12]}
    done, _ = _fwait(futs, timeout=4)          # slow lookups finish in the background and are cached
    ex.shutdown(wait=False)
    for f in done:
        try:
            if f.result():
                futs[f]['eva'] = f.result()
        except Exception:
            pass


@app.route('/api/search')
def search_station():
    """
    Search for stations by name.
    Queries local Magdeburg stations first, then queries HAFAS clients in parallel.
    Prioritizes Magdeburg stations at the top of the list.
    """
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify([])

    # 1. Local Magdeburg stations list with verified HAFAS IDs
    stations = [
        {"id": "7393", "name": "Magdeburg, Hauptbahnhof/Willy-Brandt-Platz"},
        {"id": "8010224", "name": "Magdeburg Hbf"},
        {"id": "6929", "name": "Magdeburg, Hauptbahnhof/Kölner Platz"},
        {"id": "7333", "name": "Magdeburg, Alter Markt"},
        {"id": "7330", "name": "Magdeburg, Hasselbachplatz (Tram/Bus)"},
        {"id": "3846", "name": "Magdeburg, City Carré"},
        {"id": "2985", "name": "Magdeburg, ZOB"},
        {"id": "7306", "name": "Magdeburg, Sudenburg, Braunlager Str."},
        {"id": "7308", "name": "Magdeburg, Sudenburg, Kroatenweg"},
        {"id": "3666", "name": "Magdeburg, Reform"},
        {"id": "7343", "name": "Magdeburg, Reform, Werner-Seelenbinder-Str."},
        {"id": "7349", "name": "Magdeburg, Neustädter See"},
        {"id": "7414", "name": "Magdeburg, Buckau (Wasserwerk)"},
        {"id": "7320", "name": "Magdeburg, Diesdorf"},
        {"id": "7520", "name": "Magdeburg, Herrenkrug (Tram)"},
        {"id": "7517", "name": "Magdeburg, Kastanienstr."},
        {"id": "7389", "name": "Magdeburg, Olvenstedter Platz"},
        {"id": "5251", "name": "Magdeburg, Messegelände/Elbauenpark"},
        {"id": "7483", "name": "Magdeburg, Arenen"},
        {"id": "7528", "name": "Magdeburg, Barleber See (Tram/Bus)"}
    ]
    query_lower = query.lower()
    local_matches = [s for s in stations if query_lower in s["name"].lower()]

    results = list(local_matches)
    seen_ids = {item["id"] for item in local_matches}
    seen_names = {item["name"].strip().lower() for item in local_matches}

    try:
        def query_nasa():
            if not nasa_client:
                return []
            try:
                out = []
                for loc in nasa_client.locations(query):
                    if not loc.id:
                        continue
                    item = {"id": loc.id, "name": loc.name}
                    if getattr(loc, 'latitude', None) is not None:
                        item["_pt"] = (float(loc.latitude), float(loc.longitude))
                    out.append(item)
                return out
            except Exception as ex:
                print(f"[WARN] NASA location search failed: {ex}")
                return []

        def query_db():
            if dbweb.is_blocked():
                return []
            try:
                out = []
                for loc in dbweb.locations(query, limit=10):
                    if loc.get('type') not in ('ST', 'ADR', 'POI'):
                        continue
                    out.append({"id": loc['id'], "name": loc['name'],
                                "kind": {'ST': 'stop', 'ADR': 'address', 'POI': 'poi'}[loc['type']],
                                "src": "db"})
                return out
            except Exception as ex:
                print(f"[WARN] bahn.de location search failed: {ex}")
                return []

        def query_oebb():
            if not oebb_client:
                return []
            try:
                return [{"id": loc.id, "name": loc.name} for loc in oebb_client.locations(query) if loc.id]
            except Exception as ex:
                print(f"[WARN] OEBB location search failed: {ex}")
                return []

        from concurrent.futures import ThreadPoolExecutor
        def _name_key(n):
            parts = [x.strip() for x in re.sub(r'\s+', ' ', (n or '').lower()).split(',') if x.strip()]
            return '|'.join(sorted(parts))
        seen_names = {_name_key(n) for n in seen_names}
        def query_tr():
            try:
                # Transitous (DELFI) spells it out: "Gera Hauptbahnhof", not "Gera Hbf"
                q_tr = re.sub(r'\bhbf\b\.?', 'Hauptbahnhof', query, flags=re.I)
                return [{"id": loc['id'], "name": loc['name'], "kind": "stop", "src": "tr"}
                        for loc in transitous.geocode(q_tr, limit=10)]
            except Exception as ex:
                print(f"[WARN] Transitous search failed: {ex}")
                return []

        tasks = [query_nasa, query_db, query_tr]
        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = [executor.submit(task) for task in tasks]
            db_had_results = False
            for ti, future in enumerate(futures):
                try:
                    task_results = future.result(timeout=3)
                    if ti == 1 and task_results:
                        db_had_results = True
                    if ti == 2 and db_had_results:
                        continue   # bahn.de works: no need for the Transitous duplicates
                    for item in task_results:
                        iid = item.get("id")
                        norm_name = _name_key(item.get("name", ""))
                        if iid and iid not in seen_ids and norm_name not in seen_names:
                            results.append(item)
                            seen_ids.add(iid)
                            seen_names.add(norm_name)
                except Exception as ex:
                    print(f"[WARN] Parallel search task failed or timed out: {ex}")

    except Exception as e:
        print(f"[ERROR] Search API: {e}")

    def _fold(s):
        s = (s or '').lower()
        for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('ß', 'ss'), ('straße', 'str'), ('strasse', 'str'),
                     ('hauptbahnhof', 'hbf')):
            s = s.replace(a, b)
        return re.sub(r'[^a-z0-9]+', ' ', s).strip()
    q_tokens = [t for t in _fold(query).replace('strasse', 'str').split() if t]

    def _tier(name):
        n = _fold(name)
        if not q_tokens:
            return 0
        hits = sum(1 for t in q_tokens if t in n)
        return 2 if hits == len(q_tokens) else (1 if hits else 0)

    # Outside Mitteldeutschland NASA only knows the trains – prefer the full stops from Transitous there,
    # but never throw away an exact hit ("Gera Süd") that Transitous doesn't have under that name
    tr_names = {_fold(r['name']) for r in results if r.get('src') == 'tr'}
    if tr_names:
        results = [r for r in results if not (r.get('_pt') and not _in_nasa_area(r['_pt'])
                                              and not (_tier(r['name']) == 2 and _fold(r['name']) not in tr_names))]
    # Transitous also knows Switzerland & co. – this is a German app
    results = [r for r in results if not (r.get('src') == 'tr' and not str(r.get('id', '')).startswith('tr:de-'))]
    for r in results:
        r.pop('_pt', None)

    # Relevance: real matches first (all query words in the name), fuzzy HAFAS guesses last,
    # Magdeburg stations first within each tier
    ranked = sorted(enumerate(results), key=lambda p: (
        -_tier(p[1]["name"]), 0 if "magdeburg" in p[1]["name"].lower() else 1, p[0]))
    results = [r for _, r in ranked]
    if sum(1 for r in results if _tier(r["name"]) == 2) >= 3:
        results = [r for r in results if _tier(r["name"]) > 0]
    return jsonify(results[:20])


# -------------------------------------------------------------------
# GET /api/departures  —  Station departure board
# -------------------------------------------------------------------
_stop_id_cache = {}


_nearby_cache = {}


def _dist_m(lat1, lon1, lat2, lon2):
    import math
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742000 * math.asin(math.sqrt(a))


@app.route('/api/nearby')
def nearby_stops():
    """Nächste Haltestellen zu einem Standort (nur für die Suche, wird nicht gespeichert)."""
    try:
        lat, lon = float(request.args.get('lat')), float(request.args.get('lon'))
    except (TypeError, ValueError):
        return jsonify({'error': 'lat/lon fehlt'}), 400
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify({'error': 'lat/lon ungültig'}), 400
    key = (round(lat, 3), round(lon, 3))                    # ~100 m cells
    hit = _nearby_cache.get(key)
    if hit and time.time() - hit[0] < 600:
        raw = hit[1]
    else:
        raw = []
        from pyhafas.types.nearby import LatLng
        for client in [c for c in (nasa_client, oebb_client) if c]:      # second source if the first doesn't answer
            try:
                near = client.nearby(LatLng(lat, lon), max_walking_distance=2000, max_locations=20)
                for st in near or []:
                    if getattr(st, 'id', None) and getattr(st, 'latitude', None) is not None:
                        raw.append({'id': str(st.id), 'name': st.name, 'lat': st.latitude, 'lon': st.longitude})
            except Exception as ex:
                print(f"[WARN] nearby: {ex}")
            if raw:
                break
        if not raw:
            return jsonify({'error': 'Haltestellen in der Nähe gerade nicht abrufbar'}), 502
        if len(_nearby_cache) > 2000:
            _nearby_cache.clear()
        _nearby_cache[key] = (time.time(), raw)
    out, seen = [], set()
    for st in raw:
        d = _dist_m(lat, lon, st['lat'], st['lon'])
        out.append(dict(st, dist=int(round(d)), walk=max(1, int(round(d * 1.25 / 80)))))   # ~4.8 km/h, streets aren't straight
    out.sort(key=lambda x: x['dist'])
    res = []
    for st in out:
        k = st['id']
        if k in seen:
            continue
        seen.add(k)
        res.append(st)
    try:
        n = max(1, min(10, int(request.args.get('n', 5))))
    except ValueError:
        n = 5
    resp = jsonify({'stops': res[:n]})
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/api/stop-id')
def stop_id_for_map():
    """Live map: the HAFAS station behind a stop sign (name + position) – for its departures."""
    name = (request.args.get('name') or '').strip()[:120]
    try:
        lat, lon = float(request.args.get('lat')), float(request.args.get('lon'))
    except (TypeError, ValueError):
        return jsonify({'error': 'lat/lon fehlt'}), 400
    target = re.sub(r'\s*\((tram|bus|tram/bus)\)', '', _norm_station(name))
    key = (target, round(lat, 4), round(lon, 4))
    if key in _stop_id_cache:
        return jsonify(_stop_id_cache[key])
    found = None
    try:
        from pyhafas.types.nearby import LatLng
        near = (nasa_client or oebb_client).nearby(LatLng(lat, lon), max_walking_distance=500, max_locations=15)
        cands = [(s, re.sub(r'(tram|bus|trambus)$', '', _norm_station(s.name))) for s in near or []]
        for s, n in cands:
            if target and n and (n == target or target in n or n in target):
                found = s
                break
        if found is None and cands:
            found = cands[0][0]                     # closest stop
    except Exception as ex:
        print(f"[WARN] stop-id nearby: {ex}")
    if found is None and name:
        # fallback: search by name (the nearby request isn't always answered)
        try:
            clean = re.sub(r'\s*\((tram|bus|tram/bus)\)', '', name, flags=re.I).strip()
            q = clean if clean.lower().startswith('magdeburg') else f'Magdeburg, {clean}'
            locs = [l for l in (nasa_client.locations(q) or []) if getattr(l, 'id', None)]
            best = None
            for l in locs:
                n = re.sub(r'(tram|bus|trambus)$', '', _norm_station(l.name))
                if target and n and (n == target or target in n or n in target):
                    best = l
                    break
            found = best or (locs[0] if locs else None)
        except Exception as ex:
            print(f"[WARN] stop-id search: {ex}")
    if found is None:
        return jsonify({'error': 'Haltestelle nicht gefunden'}), 404
    out = {'id': str(found.id), 'name': found.name}
    if len(_stop_id_cache) > 2000:
        _stop_id_cache.clear()
    _stop_id_cache[key] = out
    return jsonify(out)


@app.route('/api/departures')
def get_departures():
    """
    Return upcoming departures for a given station.
    Enhanced with lineColor, realtimeStatus, estimatedTime, platform, cancelled.
    """
    station_id = request.args.get('station_id')
    if not station_id:
        return jsonify({"error": "station_id required"}), 400
    if station_id.startswith('db:'):
        return _db_departures_response(station_id)
    if station_id.startswith('tr:'):
        return _tr_departures_response(station_id)

    date_param = request.args.get('date')       # YYYY-MM-DD
    time_param = request.args.get('time')       # HH:MM
    duration_param = request.args.get('duration', '60')

    try:
        duration = int(duration_param)
    except ValueError:
        duration = 60

    # Build search datetime
    search_dt = datetime.datetime.now(local_tz)
    if date_param and time_param:
        try:
            naive_dt = datetime.datetime.strptime(f"{date_param} {time_param}", "%Y-%m-%d %H:%M")
            search_dt = local_tz.localize(naive_dt)
        except Exception as e:
            print(f"[WARN] Departures date parse error: {e}")

    # Prioritise NASA client for all regional / central German stations (including DB 8010224 Magdeburg Hbf)
    # as NASA has live real-time delays for DB, RE, RB, IC, ICE, S1 and MVB
    client_order = [nasa_client, db_client, oebb_client]
    client_order = [c for c in client_order if c is not None]

    departures = None
    active_client = None
    db_deps = []

    # Map Magdeburg local plazas and NASA station IDs to DB main station IDs
    MAIN_STATION_MAP = {
        # Local Magdeburg plaza IDs
        "7393": "8010224",  # Magdeburg Willy-Brandt-Platz -> Magdeburg Hbf
        "6929": "8010224",  # Magdeburg Kölner Platz -> Magdeburg Hbf
        "7392": "8010224",  # Magdeburg Hbf local -> Magdeburg Hbf
        
        # NASA (INSA) station IDs mapped to DB station IDs
        "9000001": "8010224",   # Magdeburg Hbf -> Magdeburg Hbf
        "009000001": "8010224",
        "9000002": "8010226",   # Magdeburg-Neustadt -> Magdeburg-Neustadt
        "009000002": "8010226",
        "9000003": "8010225",   # Magdeburg-Buckau -> Magdeburg-Buckau
        "009000003": "8010225",
        "9000004": "8010228",   # Magdeburg-Sudenburg -> Magdeburg-Sudenburg
        "009000004": "8010228",
        "9000015": "8012282",   # Magdeburg-Herrenkrug -> Magdeburg-Herrenkrug
        "009000015": "8012282",
        "9000016": "8012281",   # Magdeburg-Eichenweiler -> Magdeburg-Eichenweiler
        "009000016": "8012281",
    }
    db_station_id = MAIN_STATION_MAP.get(str(station_id))

    def fetch_primary(client_candidate):
        try:
            return client_candidate.departures(
                station=station_id,
                date=search_dt,
                duration=duration,
                max_trips=40
            )
        except Exception as ex:
            print(f"[WARN] Departures call failed for client {client_candidate.profile.__class__.__name__}: {ex}")
            return None

    def fetch_db_aux():
        if not db_client or not db_station_id:
            return []
        try:
            return db_client.departures(
                station=db_station_id,
                date=search_dt,
                duration=duration,
                max_trips=40
            )
        except Exception as ex:
            print(f"[WARN] DB aux departures call failed: {ex}")
            return []

    # If the primary client is NASA and we have a DB station ID, query them in parallel
    if client_order and client_order[0] == nasa_client and db_station_id and db_client:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as executor:
            future_prim = executor.submit(fetch_primary, client_order[0])
            future_db = executor.submit(fetch_db_aux)
            departures = future_prim.result()
            db_deps = future_db.result()
        if departures is not None:
            active_client = client_order[0]

    # Fallback cascade if departures is still None
    if departures is None:
        for client_candidate in client_order:
            departures = fetch_primary(client_candidate)
            if departures is not None:
                active_client = client_candidate
                break

    # If still None or empty, try auto-resolving station_id via NASA locations
    if departures is None and nasa_client:
        try:
            locs = nasa_client.locations(station_id)
            if locs and locs[0].id != station_id:
                print(f"[INFO] Auto-resolved invalid station_id {station_id} -> {locs[0].id} ({locs[0].name})")
                resolved_id = locs[0].id
                departures = nasa_client.departures(
                    station=resolved_id,
                    date=search_dt,
                    duration=duration,
                    max_trips=40
                )
                if departures is not None:
                    active_client = nasa_client
        except Exception as ex:
            print(f"[WARN] Auto-resolution failed for {station_id}: {ex}")

    try:
        if active_client and departures is not None:
            result = []
            for dep in departures:
                # Delay in minutes
                delay = None
                if dep.dateTime and dep.delay is not None:
                    delay = int(dep.delay.total_seconds() / 60)

                line_name = clean_db_line_name(dep.name)
                
                # Operator detection
                dep_op = getattr(dep, 'operator', None)
                if not dep_op and hasattr(dep, 'product') and dep.product:
                    dep_op = getattr(dep.product, 'operator', None)
                
                line_lower_check = line_name.lower().replace(" ", "")
                if any(k in line_lower_check for k in ['hsb', 'brocken', 'harzer', 'selketal', 'harzquer', 'dampf']):
                    dep_op = "HSB"

                line_type = classify_line_type(line_name, operator_name=dep_op)

                # Try to merge real-time delay from DB departures for national rail trips
                if delay is None and line_type in ["regional", "express", "sbahn"] and db_deps:
                    cleaned_prim_line = line_name.lower().replace(" ", "")
                    
                    # Safe local timezone conversion helper
                    def to_local_tz(dt, tz):
                        if dt is None:
                            return None
                        if dt.tzinfo is None:
                            return tz.localize(dt)
                        return dt.astimezone(tz)

                    prim_time = to_local_tz(dep.dateTime, local_tz)
                    for db_dep in db_deps:
                        cleaned_db_line = clean_db_line_name(db_dep.name).lower().replace(" ", "")
                        if cleaned_prim_line == cleaned_db_line or cleaned_prim_line in cleaned_db_line or cleaned_db_line in cleaned_prim_line:
                            db_time = to_local_tz(db_dep.dateTime, local_tz)
                            if prim_time and db_time:
                                time_diff = abs((prim_time - db_time).total_seconds())
                                if time_diff < 300: # 5 minutes window
                                    if db_dep.delay is not None:
                                        delay = int(db_dep.delay.total_seconds() / 60)
                                    else:
                                        delay = 0
                                    break

                line_color = get_line_color(line_name, operator_name=dep_op)

                # Cancelled detection
                cancelled = getattr(dep, 'cancelled', False)
                if not cancelled:
                    cancelled = getattr(dep, 'dCncl', False)

                # Realtime status
                rt_status = _realtime_status(delay, cancelled)

                # Diversion detection & handling
                dep_msgs = getattr(dep, 'messages', [])
                dep_hims = getattr(dep, 'him_messages', [])
                req_station_name = request.args.get('station_name', '')
                if not req_station_name and hasattr(dep, 'station') and dep.station:
                    req_station_name = getattr(dep.station, 'name', '')

                div_info = detect_diversion(
                    line_name=line_name,
                    direction=dep.direction,
                    messages=dep_msgs,
                    him_messages=dep_hims,
                    station_name=req_station_name
                )

                is_diverted = False
                original_direction = None
                dep_direction = dep.direction
                if div_info:
                    is_diverted = True
                    original_direction = dep.direction
                    dep_direction = div_info["newDirection"]
                    if not div_info.get("stationCancelled", False):
                        cancelled = False
                    else:
                        cancelled = True
                    rt_status = _realtime_status(delay, cancelled)

                # Day offset
                # Day offset – counted from TODAY (the app adds it to today's date)
                day_offset = 0
                if dep.dateTime:
                    dep_date = dep.dateTime.astimezone(local_tz).date()
                    today_date = datetime.datetime.now(local_tz).date()
                    day_offset = (dep_date - today_date).days

                # Time string
                time_str = dep.dateTime.strftime('%H:%M') if dep.dateTime else ""

                # Estimated time (shown for all non-zero real-time delays)
                estimated = _compute_estimated_time(time_str, delay) if (delay is not None and delay != 0) else None

                # Platform
                platform = ""
                if hasattr(dep, 'platform') and dep.platform:
                    platform = str(dep.platform)
                dep_raw_id = str(dep.id) if hasattr(dep, 'id') and dep.id else f"mock_j_{line_name.replace(' ', '')}_{time_str.replace(':', '')}_{idx}"
                is_sev = (line_type == "sev")
                clean_dep_num = normalize_line_name(line_name)
                sev_info = SEV_INFO_MAP.get(clean_dep_num, "Schienenersatzverkehr") if is_sev else None

                result.append({
                    "id": dep_raw_id,
                    "journey_id": dep_raw_id,
                    "line": line_name,
                    "raw_line": line_name,
                    "direction": re.sub(r'\s+', ' ', dep_direction or '').strip(),
                    "originalDirection": original_direction if is_diverted else None,
                    "isDiverted": is_diverted,
                    "diversion": div_info if is_diverted else None,
                    "diversionInfo": (div_info["title"] + ": " + div_info["text"]) if is_diverted else None,
                    "time": time_str,
                    "delay": delay,
                    "type": line_type,
                    "isSEV": is_sev,
                    "sevInfo": sev_info,
                    "day_offset": day_offset,
                    "cancelled": cancelled,
                    "lineColor": line_color,
                    "realtimeStatus": rt_status,
                    "estimatedTime": estimated,
                    "platform": platform,
                    "operator": dep_op or ("HSB" if line_type == "hsb" else None),
                    **_train_fields(line_type, line_name, getattr(dep, 'train_cat', None),
                                    getattr(dep, 'train_num', None), getattr(dep, 'occupancy', None)),
                })

            return jsonify(result)
    except Exception as e:
        print(f"[ERROR] HAFAS departures: {e}")
        traceback.print_exc()

    return jsonify([])


# -------------------------------------------------------------------
# GET /api/journey  —  Journey detail (stop-by-stop)
# -------------------------------------------------------------------
@app.route('/api/journey')
def get_journey():
    """
    Return detailed stop-by-stop journey information for a given journey ID.
    Enhanced with vehiclePosition, progressPercent, totalStops, lineColor,
    estimatedTime per stop, and isVehicleHere.
    """
    now = datetime.datetime.now(local_tz)
    journey_id = request.args.get('journey_id')
    fallback_line = request.args.get('line', 'Tram')
    fallback_direction = request.args.get('direction', 'Endstation')
    fallback_time = request.args.get('time', '12:00')
    delay_param = request.args.get('delay', '0')
    station_name = request.args.get('station_name', '')

    fallback_delay = 0
    if delay_param and delay_param.lower() not in ('null', 'none', ''):
        try:
            fallback_delay = int(delay_param)
        except ValueError:
            pass

    if not journey_id:
        return jsonify({"error": "journey_id required"}), 400

    if journey_id.startswith('tr|'):
        try:
            return jsonify(_tr_journey_response(journey_id, station_name, request.args.get('line') or None,
                                                request.args.get('direction') or None,
                                                request.args.get('color') or None))
        except Exception as ex:
            print(f"[WARN] transitous journey: {ex}")
            return generate_fallback_journey(fallback_line, fallback_direction, fallback_time,
                                             fallback_delay, station_name, request.args.get('date'))

    if journey_id.startswith(DB_PREFIX):
        try:
            return jsonify(_db_journey_response(journey_id, station_name, request.args.get('line') or None,
                                                request.args.get('direction') or None,
                                                request.args.get('color') or None))
        except Exception as ex:
            print(f"[WARN] bahn.de journey: {ex}")
            return generate_fallback_journey(fallback_line, fallback_direction, fallback_time,
                                             fallback_delay, station_name, request.args.get('date'))

    # Handle mock journeys immediately
    if journey_id.startswith("mock_j_"):
        return generate_fallback_journey(
            fallback_line, fallback_direction, fallback_time,
            fallback_delay, station_name, request.args.get('date')
        )

    # ---- Try HAFAS JourneyDetails ----
    req_data = {
        'req': {'jid': journey_id},
        'meth': 'JourneyDetails'
    }

    res = None
    active_client = None

    # Prioritise NASA client for live journey details in Saxony-Anhalt
    client_order = [nasa_client, oebb_client]
    client_order = [c for c in client_order if c is not None]

    for client_candidate in client_order:
        try:
            temp_res = client_candidate.profile.request(req_data).res
            if temp_res and temp_res.get('journey'):
                res = temp_res
                active_client = client_candidate
                break
        except Exception as e:
            print(f"[WARN] {client_candidate.profile.__class__.__name__} JourneyDetails failed for {journey_id}: {e}")

    if res is None:
        print(f"[INFO] All HAFAS clients failed for journey {journey_id}. Using fallback.")
        return generate_fallback_journey(
            fallback_line, fallback_direction, fallback_time,
            fallback_delay, station_name, request.args.get('date')
        )

    # ---- Parse raw HAFAS response ----
    try:
        journey = res.get('journey', {})
        common = res.get('common', {})
        journey_date_str = journey.get('date')
        if not journey_date_str:
            journey_date_str = datetime.datetime.now(local_tz).strftime('%Y%m%d')
        # HAFAS counts days from the service day; the app counts from today (trip tomorrow -> +1)
        try:
            journey_day_shift = (datetime.datetime.strptime(journey_date_str, '%Y%m%d').date()
                                 - datetime.datetime.now(local_tz).date()).days   # -1 = started yesterday
        except ValueError:
            journey_day_shift = 0
        locL = common.get('locL', [])

        # Extract trip number from product context
        prod_list = journey.get('prodL', [])
        trip_num = None
        if prod_list and len(common.get('prodL', [])) > 0:
            prod_idx = prod_list[0].get('prodX', 0)
            if prod_idx < len(common['prodL']):
                product = common['prodL'][prod_idx]
                prod_ctx = product.get('prodCtx', {})
                trip_num = prod_ctx.get('num')

        # Resolve line name from journey product
        journey_line = fallback_line
        if prod_list:
            first_prod = prod_list[0]
            journey_line = clean_db_line_name(first_prod.get('name', fallback_line))

        # Resolve operator (Verkehrsunternehmen)
        operator_name = None
        opL = common.get('opL', [])
        prodL = common.get('prodL', [])
        
        # Try to resolve operator from the first product
        if prod_list:
            first_prod = prod_list[0]
            prod_idx = first_prod.get('prodX', 0)
            if prod_idx < len(prodL):
                product = prodL[prod_idx]
                opr_idx = product.get('oprX')
                if opr_idx is not None and opr_idx < len(opL):
                    operator_name = opL[opr_idx].get('name', opL[opr_idx].get('code'))
                
                if not operator_name:
                    prod_ctx = product.get('prodCtx', {})
                    operator_name = prod_ctx.get('op')
        
        if operator_name:
            op_low = operator_name.lower()
            if any(k in op_low or k in journey_line.lower() for k in ['hsb', 'brocken', 'harzer', 'selketal', 'harzquer', 'dampf']):
                operator_name = "HSB"
        else:
            j_line_clean = journey_line.lower().replace(" ", "")
            if any(k in j_line_clean for k in ['hsb', 'brocken', 'harzer', 'selketal', 'harzquer', 'dampf']):
                operator_name = "HSB"
            elif j_line_clean.startswith('str') or j_line_clean.startswith('tram'):
                operator_name = "MVB"
            elif j_line_clean == 're1':
                operator_name = "ODEG"
            elif j_line_clean.startswith('re') or j_line_clean.startswith('rb') or j_line_clean.startswith('s') or j_line_clean.startswith('ice') or j_line_clean.startswith('ic'):
                operator_name = "DB"
            elif j_line_clean.startswith('bus'):
                digits = ''.join(c for c in j_line_clean if c.isdigit())
                if digits and int(digits) <= 99:
                    operator_name = "MVB"
                else:
                    operator_name = "BUS_OTHER"
            else:
                if "odeg" in j_line_clean:
                    operator_name = "ODEG"
                elif "pvgs" in j_line_clean:
                    operator_name = "PVGS"
                elif "börde" in j_line_clean or "boerde" in j_line_clean:
                    operator_name = "BördeBus"
                elif "njl" in j_line_clean or "jerichow" in j_line_clean:
                    operator_name = "NJL"
                elif "kvg" in j_line_clean or "salzland" in j_line_clean:
                    operator_name = "KVG"
                elif "flix" in j_line_clean:
                    operator_name = "FlixBus"
                elif "havag" in j_line_clean or "halle" in j_line_clean:
                    operator_name = "HAVAG"
                elif "metronom" in j_line_clean:
                    operator_name = "metronom"
                else:
                    operator_name = "MVB"

        # Explicit override for RE1 (which is operated by ODEG)
        if journey_line.lower().replace(" ", "") == 're1':
            operator_name = "ODEG"

        journey_direction = journey.get('dirTxt', fallback_direction)
        line_color = get_line_color(journey_line, operator_name)

        # Parse stops
        stops_raw = journey.get('stopL', [])
        lPassSt_raw = journey.get('lPassSt')
        lPassSt = -1
        if isinstance(lPassSt_raw, dict):
            lPassSt = lPassSt_raw.get('idx', -1)
        elif isinstance(lPassSt_raw, int):
            lPassSt = lPassSt_raw

        stops = []
        vehicle_pos = 0
        total_stops = len(stops_raw)

        for s in stops_raw:
            loc_idx = s.get('locX', 0)
            name = locL[loc_idx].get('name') if loc_idx < len(locL) else "Unknown"
            stop_eva = None
            if loc_idx < len(locL):
                _loc = locL[loc_idx]
                stop_eva = formation.eva_from_station_id(_loc.get('extId'))
                if not stop_eva:
                    _m_lid = re.search(r'@L=(\d{7})@', _loc.get('lid') or '')
                    stop_eva = _m_lid.group(1) if _m_lid and _m_lid.group(1)[:2] in ('80', '81') else None
            idx = s.get('idx', 0)

            # Time fields
            d_time_s = s.get('dTimeS')
            d_time_r = s.get('dTimeR')
            a_time_s = s.get('aTimeS')
            a_time_r = s.get('aTimeR')

            # Parse arrival time
            arr_time_str, arr_day_offset, arr_mins_s = parse_hafas_time_string(a_time_s)
            arr_delay = None
            if a_time_s and a_time_r:
                _, _, arr_mins_r = parse_hafas_time_string(a_time_r)
                arr_delay = arr_mins_r - arr_mins_s
                if arr_delay < -1000: arr_delay += 1440
                elif arr_delay > 1000: arr_delay -= 1440

            # Parse departure time
            dep_time_str, dep_day_offset, dep_mins_s = parse_hafas_time_string(d_time_s)
            dep_delay = None
            if d_time_s and d_time_r:
                _, _, dep_mins_r = parse_hafas_time_string(d_time_r)
                dep_delay = dep_mins_r - dep_mins_s
                if dep_delay < -1000: dep_delay += 1440
                elif dep_delay > 1000: dep_delay -= 1440

            planned = d_time_s if d_time_s else a_time_s
            actual = d_time_r if d_time_r else a_time_r

            time_str, day_offset, planned_mins = parse_hafas_time_string(planned)
            if not day_offset:
                day_offset = dep_day_offset or arr_day_offset or 0

            # Delay calculation
            delay = None
            if planned and actual:
                delay = parse_hafas_time(actual) - parse_hafas_time(planned)
                if delay < -1000:
                    delay += 1440
                elif delay > 1000:
                    delay -= 1440

            passed = idx <= lPassSt
            # Calculate passed state dynamically using actual delayed departure/arrival time if available
            stop_time_raw = s.get('dTimeR', s.get('dTimeS', s.get('aTimeR', s.get('aTimeS'))))
            if stop_time_raw and journey_date_str:
                try:
                    base_dt = datetime.datetime.strptime(journey_date_str, '%Y%m%d')
                    base_dt = local_tz.localize(base_dt)
                    h = int(stop_time_raw[0:2])
                    m = int(stop_time_raw[2:4])
                    s_sec = int(stop_time_raw[4:6]) if len(stop_time_raw) >= 6 else 0
                    days_add = h // 24
                    h = h % 24
                    stop_dt = base_dt + datetime.timedelta(days=days_add, hours=h, minutes=m, seconds=s_sec)
                    if stop_dt:
                        passed = stop_dt < now
                except Exception as e:
                    print(f"[WARN] Failed to parse HAFAS stop time {stop_time_raw} with date {journey_date_str}: {e}")

            # Get the line name and color for this stop
            stop_line = journey_line
            prodL = common.get('prodL', [])
            prod_idx = s.get('dProdX', s.get('aProdX'))
            if prod_idx is not None and prod_idx < len(prodL):
                raw_prod = prodL[prod_idx].get('name', journey_line)
                cleaned_prod = clean_db_line_name(raw_prod)
                if cleaned_prod and any(c.isdigit() for c in cleaned_prod):
                    stop_line = cleaned_prod
                else:
                    stop_line = journey_line

            stop_color = get_line_color(stop_line, operator_name)
            if stop_color == '#8E8E93' or stop_color == '#5F7D95':
                stop_color = line_color

            # Track vehicle position
            if passed:
                vehicle_pos = len(stops)

            # Platform
            pltf = ""
            pltf_s = s.get('dPltfS', s.get('aPltfS'))
            if pltf_s:
                pltf = pltf_s.get('txt', '')

            # Cancelled
            cancelled = s.get('dCncl', False) or s.get('aCncl', False)

            # Estimated time (shown for all non-zero real-time delays)
            estimated = _compute_estimated_time(time_str, delay) if (delay is not None and delay != 0) else None

            # Check request stop / Halt bei Bedarf flags & remarks (only for non-MVB regional carriers)
            is_mvb = (not operator_name or "mvb" in operator_name.lower() or "magdeburg" in operator_name.lower() or stop_line.lower().startswith("str") or stop_line.lower().startswith("tram"))
            stop_req_note = None
            is_req_stop = False
            
            if not is_mvb:
                is_req_stop = bool(s.get('dReqStop') or s.get('aReqStop') or s.get('requestStop') or s.get('type') == 'R')
                stop_msg_list = s.get('msgL', [])
                remL_common = common.get('remL', [])
                for s_msg in stop_msg_list:
                    remX = s_msg.get('remX')
                    if remX is not None and remX < len(remL_common):
                        rem_item = remL_common[remX]
                        txt_val = rem_item.get('txtN', rem_item.get('txtL', ''))
                        if txt_val:
                            txt_lower = txt_val.lower()
                            if any(kw in txt_lower for kw in ['bedarf', 'request', 'verlangen', 'rufbus', 'anrufbus']):
                                is_req_stop = True
                                stop_req_note = txt_val
                                break
                if is_req_stop and not stop_req_note:
                    stop_req_note = "Halt bei Bedarf"

            stops.append({
                "name": name,
                "time": time_str,
                "delay": delay,
                "arrTime": arr_time_str,
                "arrDelay": arr_delay,
                "depTime": dep_time_str,
                "depDelay": dep_delay,
                "passed": passed,
                "platform": pltf,
                "cancelled": cancelled,
                "day_offset": (day_offset or 0) + journey_day_shift,
                "estimatedTime": estimated,
                "isVehicleHere": False,  # set below
                "line": stop_line,
                "lineColor": stop_color,
                "isRequestStop": is_req_stop,
                "requestStopNote": stop_req_note,
                "eva": stop_eva,
            })

        # Train stops in the INSA area (Magdeburg Hbf, Neustadt, Herrenkrug, Biederitz …) come with INSA's own
        # numbers instead of the DB station number – the Wagenreihung needs the latter: look it up by name.
        if any(st.get('eva') for st in stops):
            _fill_missing_eva(stops)

        # Mark the vehicle's current stop
        if 0 <= vehicle_pos < len(stops):
            stops[vehicle_pos]["isVehicleHere"] = True

        # Progress percentage
        progress = int((vehicle_pos / max(total_stops - 1, 1)) * 100) if total_stops > 0 else 0

        # ---- Parse messages ----
        msgL = journey.get('msgL', [])
        remL = common.get('remL', [])
        messages = []
        for msg in msgL:
            remX = msg.get('remX')
            if remX is not None and remX < len(remL):
                rem = remL[remX]
                code = rem.get('code', '')
                if code == 'OPERATOR':
                    continue
                text = rem.get('txtN', rem.get('txtL', ''))
                if text:
                    text_lower = text.lower()
                    is_warning = any(kw in text_lower for kw in [
                        "ausfall", "umleitung", "ersatzverkehr",
                        "gesperrt", "störung", "verspätung"
                    ])
                    messages.append({
                        "text": text,
                        "warning": is_warning
                    })

        is_mvb_trip = (not operator_name or "mvb" in operator_name.lower() or "magdeburg" in operator_name.lower())
        if not is_mvb_trip:
            for msg in messages:
                txt = msg.get('text', '')
                txt_lower = txt.lower()
                if any(kw in txt_lower for kw in ['rufbus', 'anrufbus', 'voranmeldung']) and any(c.isdigit() for c in txt):
                    for s_item in stops:
                        clean_s_name = s_item['name'].lower().replace("magdeburg,", "").strip()
                        if clean_s_name and clean_s_name in txt_lower:
                            s_item['isRequestStop'] = True
                            s_item['requestStopNote'] = clean_request_stop_note(txt, s_item['name'])

        # ---- Detect Line Transitions from Stop-Level and Journey Messages ----
        transition_info = None
        transition_color = None
        initial_line = fallback_line if fallback_line else journey_line
        
        def _stop_names_match(n1: str, n2: str) -> bool:
            c1 = n1.lower().replace("magdeburg,", "").replace(" ", "").strip()
            c2 = n2.lower().replace("magdeburg,", "").replace(" ", "").strip()
            return c1 in c2 or c2 in c1

        # 1. First priority: check messages attached directly to individual stops
        for i, s_raw in enumerate(stops_raw):
            s_msgs = s_raw.get('msgL', [])
            for sm in s_msgs:
                rx = sm.get('remX')
                if rx is not None and rx < len(remL):
                    txt = remL[rx].get('txtN', remL[rx].get('txtL', ''))
                    # e.g. "Verkehrt ab hier als Str 5 in Richtung Klinikum Olvenstedt"
                    m = re.search(r'verkehrt\s+ab\s+hier\s+als\s+(Str\s*\d+|Bus\s*\d+|Linie\s*\d+|\d+)(?:\s+in\s+Richtung\s+([^\.]+))?', txt, re.IGNORECASE)
                    if m:
                        cand_line = m.group(1).strip()
                        cand_dir = m.group(2).strip() if m.group(2) else None
                        if i == 0:
                            initial_line = cand_line
                        else:
                            transition_info = {
                                "stopIndex": i,
                                "newLine": cand_line,
                                "newDirection": cand_dir
                            }
                            break
            if transition_info:
                break

        # 2. Second priority: check journey-level messages
        if not transition_info:
            all_msg_texts = []
            for jm in msgL:
                rx = jm.get('remX')
                if rx is not None and rx < len(remL):
                    all_msg_texts.append(remL[rx].get('txtN', remL[rx].get('txtL', '')))
            for rem in remL:
                all_msg_texts.append(rem.get('txtN', rem.get('txtL', '')))

            for txt in all_msg_texts:
                if not txt:
                    continue
                # Match: "verkehrt ab <stop> als <line> [in Richtung <dir>]" or "weiter ab <stop> als <line>"
                m1 = re.search(r'(?:verkehrt|weiter)\s+ab\s+(.+?)\s+als\s+(Str\s*\d+|Bus\s*\d+|Linie\s*\d+|\d+)(?:\s+in\s+Richtung\s+([^\.]+))?', txt, re.IGNORECASE)
                if m1 and m1.group(1).strip().lower() != 'hier':
                    stop_name_target = m1.group(1).strip()
                    cand_line = m1.group(2).strip()
                    cand_dir = m1.group(3).strip() if m1.group(3) else None
                    for idx, s in enumerate(stops):
                        if idx > 0 and _stop_names_match(stop_name_target, s["name"]):
                            transition_info = {
                                "stopIndex": idx,
                                "newLine": cand_line,
                                "newDirection": cand_dir
                            }
                            break
                    if transition_info:
                        break
                # Match: "als <line> ab <stop>"
                m2 = re.search(r'als\s+(Str\s*\d+|Bus\s*\d+|Linie\s*\d+|\d+)\s+ab\s+(.+)', txt, re.IGNORECASE)
                if m2:
                    stop_name_target = m2.group(2).strip()
                    cand_line = m2.group(1).strip()
                    for idx, s in enumerate(stops):
                        if idx > 0 and _stop_names_match(stop_name_target, s["name"]):
                            transition_info = {
                                "stopIndex": idx,
                                "newLine": cand_line,
                                "newDirection": None
                            }
                            break
                    if transition_info:
                        break

        if transition_info:
            trans_idx = transition_info["stopIndex"]
            transition_color = get_line_color(transition_info["newLine"])
            
            if 0 <= trans_idx < len(stops):
                stops[trans_idx]["transitionLine"] = transition_info["newLine"]
                if transition_info.get("newDirection"):
                    stops[trans_idx]["transitionDirection"] = transition_info["newDirection"]

                line_after = normalize_line_name(transition_info["newLine"])
                line_before = normalize_line_name(initial_line)

                for i, s in enumerate(stops):
                    if i < trans_idx:
                        s["line"] = line_before
                        s["lineColor"] = get_line_color(line_before)
                    else:
                        s["line"] = line_after
                        s["lineColor"] = get_line_color(line_after)

        j_type = classify_line_type(journey_line, operator_name=operator_name)
        clean_j_num = normalize_line_name(journey_line)
        sev_info = SEV_INFO_MAP.get(clean_j_num, "Schienenersatzverkehr") if j_type == "sev" else None
        if sev_info and not any(sev_info.lower() in m.get("text", "").lower() for m in messages):
            messages.insert(0, {"text": sev_info, "warning": False, "is_sev": True})

        # ---- Detect and Handle Diversions (Umleitungen) ----
        himL = common.get('himL', [])
        journey_hims = []
        for m in msgL:
            if m.get('type') == 'HIM':
                hx = m.get('himX')
                if hx is not None and hx < len(himL):
                    journey_hims.append(himL[hx])

        div_info = detect_diversion(
            line_name=journey_line,
            direction=journey_direction,
            messages=[m.get('text', '') for m in messages],
            him_messages=journey_hims or himL,
            station_name=station_name
        )

        is_diverted = False
        if div_info:
            is_diverted = True
            journey_direction = div_info["newDirection"]

            # Filter out cancelled / ghost stops from the regular schedule that occur after deviation point
            dev_station_norm = normalize_station_name(div_info["fromStation"])
            
            cleaned_stops = []
            dev_reached = False
            dev_idx = -1
            
            for s_idx, s in enumerate(stops):
                s_name_norm = normalize_station_name(s["name"])
                
                if dev_station_norm in s_name_norm or s_name_norm in dev_station_norm:
                    dev_reached = True
                
                # Check if this stop is one of the explicitly cancelled stops
                is_cancelled_target = any(normalize_station_name(cs) in s_name_norm or s_name_norm in normalize_station_name(cs) for cs in div_info.get("cancelledStops", []))
                if is_cancelled_target:
                    continue
                
                # Skip duplicate / scheduled ghost stops after the diversion point that were cancelled
                if dev_reached and s.get("cancelled", False):
                    continue
                
                cleaned_stops.append(s)
                if dev_reached and dev_idx == -1 and (dev_station_norm in s_name_norm or s_name_norm in dev_station_norm):
                    dev_idx = len(cleaned_stops) - 1

            if len(cleaned_stops) > 0:
                stops = cleaned_stops

            # Tag only the diversion loop stops with isDiversion = True
            div_names_norm = [normalize_station_name(ds) for ds in div_info.get("diversionStops", [])]
            for s in stops:
                s_name_norm = normalize_station_name(s["name"])
                if any(dn in s_name_norm or s_name_norm in dn for dn in div_names_norm):
                    s["isDiversion"] = True
                else:
                    s["isDiversion"] = False

            # Recompute vehicle position and progress
            vehicle_pos = 0
            for i, s in enumerate(stops):
                if s.get("passed", False):
                    vehicle_pos = i
                s["isVehicleHere"] = False
            if 0 <= vehicle_pos < len(stops):
                stops[vehicle_pos]["isVehicleHere"] = True
            total_stops = len(stops)
            progress = int((vehicle_pos / max(total_stops - 1, 1)) * 100) if total_stops > 0 else 0

            # Informative diversion banner built from the real HAFAS message
            cancelled_txt = ', '.join(div_info.get('cancelledStops', []))
            div_alert_text = f"Umleitung: Fahrt verkehrt ab {div_info.get('fromStation', '')} über eine geänderte Strecke zur {journey_direction}."
            if cancelled_txt:
                div_alert_text += f" Haltestellen {cancelled_txt} entfallen."
            if div_info.get('replacement'):
                div_alert_text += f" {div_info['replacement']}"
            messages = [{"text": div_alert_text, "warning": True, "is_diversion": True}] + messages

        return jsonify({
            "line": journey_line,
            "direction": journey_direction,
            "lineColor": line_color,
            "vehiclePosition": vehicle_pos,
            "progressPercent": progress,
            "totalStops": total_stops,
            "trip_num": trip_num,
            "messages": messages,
            "stops": stops,
            "type": j_type,
            "isSEV": (j_type == "sev"),
            "sev_info": sev_info,
            "transitionColor": transition_color,
            "isDiverted": is_diverted,
            "diversion": div_info if is_diverted else None,
            "cancelledStops": div_info.get("cancelledStops") if is_diverted else None,
            "operator": operator_name
        })

    except Exception as e:
        print(f"[ERROR] HAFAS raw journey parse: {e}")
        traceback.print_exc()
        return generate_fallback_journey(
            fallback_line, fallback_direction, fallback_time,
            fallback_delay, station_name, request.args.get('date')
        )


# -------------------------------------------------------------------
# GET /api/connections  —  Route planning (A → B)
# -------------------------------------------------------------------
@app.route('/api/connections')
def get_connections():
    """
    Plan a journey from origin to destination.
    Enhanced with lineColor, realtimeStatus, intermediateStops, transfers.
    """
    origin = request.args.get('origin')
    destination = request.args.get('destination')

    tram = request.args.get('tram', 'true').lower() == 'true'
    bus = request.args.get('bus', 'true').lower() == 'true'
    regional = request.args.get('regional', 'true').lower() == 'true'
    express = request.args.get('express', 'true').lower() == 'true'
    sbahn = request.args.get('sbahn', 'true').lower() == 'true'

    allowed_modes = {
        'tram': tram,
        'bus': bus,
        'regional': regional,
        'express': express,
        'sbahn': sbahn
    }

    if not origin or not destination:
        return jsonify({"error": "origin and destination required"}), 400

    try:
        date_param = request.args.get('date')   # YYYY-MM-DD
        time_param = request.args.get('time')   # HH:MM

        search_dt = datetime.datetime.now(local_tz)
        if date_param and time_param:
            try:
                naive_dt = datetime.datetime.strptime(
                    f"{date_param} {time_param}", "%Y-%m-%d %H:%M"
                )
                search_dt = local_tz.localize(naive_dt)
            except Exception as e:
                print(f"[WARN] Connections date parse error: {e}")

        # ---- Resolve station names to IDs if needed ----
        resolved_origin = origin
        resolved_dest = destination

        def _resolve_location(name: str) -> str:
            """Try NASA, DB, then OEBB to resolve a station name to an ID."""
            if name.isdigit():
                return name
            if nasa_client:
                try:
                    locs = nasa_client.locations(name)
                    if locs:
                        return locs[0].id
                except Exception:
                    pass
            if db_client:
                try:
                    locs = db_client.locations(name)
                    if locs:
                        return locs[0].id
                except Exception:
                    pass
            if oebb_client:
                try:
                    locs = oebb_client.locations(name)
                    if locs:
                        return locs[0].id
                except Exception:
                    pass
            return name

        if nasa_client or db_client or oebb_client:
            try:
                resolved_origin = _resolve_location(origin)
            except Exception as e:
                print(f"[WARN] Error resolving origin '{origin}': {e}")
            try:
                resolved_dest = _resolve_location(destination)
            except Exception as e:
                print(f"[WARN] Error resolving destination '{destination}': {e}")

        # Choose the appropriate client (cascading fallback query)
        client_order = [nasa_client, db_client, oebb_client]
        client_order = [c for c in client_order if c is not None]

        journeys = None
        active_client = None

        for client_candidate in client_order:
            try:
                journeys = client_candidate.journeys(
                    origin=resolved_origin,
                    destination=resolved_dest,
                    date=search_dt,
                    max_changes=3,
                    max_journeys=5,
                    products=get_profile_products(client_candidate, allowed_modes)
                )
                if journeys is not None:
                    active_client = client_candidate
                    break
            except Exception as ex:
                print(f"[WARN] Journeys planning failed for client {client_candidate.profile.__class__.__name__}: {ex}")

        if active_client and journeys is not None:
            result = []
            for j in journeys:
                legs = []
                non_walk_count = 0
                has_disallowed_mode = False

                for leg in j.legs:
                    # Delays
                    dep_delay = None
                    if leg.departureDelay is not None:
                        dep_delay = int(leg.departureDelay.total_seconds() / 60)
                    arr_delay = None
                    if leg.arrivalDelay is not None:
                        arr_delay = int(leg.arrivalDelay.total_seconds() / 60)

                    line_name = clean_db_line_name(leg.name) if leg.name else "Fußweg"
                    line_type = classify_line_type(line_name, leg.mode.name)

                    if line_type == "tram" and not tram:
                        has_disallowed_mode = True
                    if (line_type == "bus" or line_type == "sev") and not bus:
                        has_disallowed_mode = True
                    if line_type == "sbahn" and not sbahn:
                        has_disallowed_mode = True
                    if (line_type == "regional" or line_type == "hsb") and not regional:
                        has_disallowed_mode = True
                    if line_type == "express" and not express:
                        has_disallowed_mode = True

                    line_color = get_line_color(line_name)
                    cancelled = getattr(leg, 'cancelled', False)
                    rt_status = _realtime_status(dep_delay, cancelled)

                    if line_type != "walk":
                        non_walk_count += 1

                    # Day offsets
                    dep_day_offset = 0
                    arr_day_offset = 0
                    search_date = search_dt.astimezone(local_tz).date()
                    if leg.departure:
                        leg_dep_date = leg.departure.astimezone(local_tz).date()
                        if leg_dep_date > search_date:
                            dep_day_offset = (leg_dep_date - search_date).days
                    if leg.arrival:
                        leg_arr_date = leg.arrival.astimezone(local_tz).date()
                        if leg_arr_date > search_date:
                            arr_day_offset = (leg_arr_date - search_date).days

                    # Intermediate stops count
                    intermediate_stops = 0
                    if hasattr(leg, 'stopovers') and leg.stopovers:
                        intermediate_stops = max(0, len(leg.stopovers) - 2)
                    elif hasattr(leg, 'intermediateStops') and leg.intermediateStops:
                        intermediate_stops = len(leg.intermediateStops)

                    # Platform
                    platform = ""
                    if hasattr(leg, 'departurePlatform') and leg.departurePlatform:
                        platform = str(leg.departurePlatform)

                    is_sev = (line_type == "sev")
                    display_line = line_name
                    if is_sev and not line_name.upper().startswith("SEV"):
                        display_line = f"SEV {line_name}"

                    legs.append({
                        "line": display_line,
                        "raw_line": line_name,
                        "origin": leg.origin.name,
                        "destination": leg.destination.name,
                        "departure_time": leg.departure.strftime('%H:%M') if leg.departure else "",
                        "departure_delay": dep_delay,
                        "departure_day_offset": dep_day_offset,
                        "arrival_time": leg.arrival.strftime('%H:%M') if leg.arrival else "",
                        "arrival_delay": arr_delay,
                        "arrival_day_offset": arr_day_offset,
                        "type": line_type,
                        "isSEV": is_sev,
                        "platform": platform,
                        "cancelled": cancelled,
                        "journey_id": getattr(leg, 'id', None),
                        "lineColor": line_color,
                        "intermediateStops": intermediate_stops,
                        "realtimeStatus": rt_status,
                    })

                if has_disallowed_mode:
                    continue

                duration_min = int(j.duration.total_seconds() / 60) if j.duration else 0
                transfers = max(0, non_walk_count - 1)

                result.append({
                    "duration": duration_min,
                    "transfers": transfers,
                    "legs": legs,
                })
            return jsonify(result)

    except Exception as e:
        print(f"[ERROR] Connections API: {e}")
        traceback.print_exc()

    # ---- Fallback connections ----
    print(f"[INFO] No HAFAS connections found, returning empty result.")
    return jsonify([])


# -------------------------------------------------------------------
# Störungen (Verkehrsmelder) + MVB-News: siehe news_api.py
# -------------------------------------------------------------------
import news_api as _news_api
from news_api import get_disruptions  # noqa: E402  (used by the push watcher)
app.register_blueprint(_news_api.bp)


# ===================================================================
#  SERVER STARTUP
# ===================================================================
# ===================================================================
#  LIVE-NETZKARTE: Tram network geometry + live vehicle positions
# ===================================================================
NETWORK_BBOX = (52.03, 11.50, 52.23, 11.78)  # south, west, north, east
NETWORK_CACHE_FILE = os.path.join(CACHE_DIR, 'network_cache.json')
NETWORK_CACHE_MAX_AGE = 7 * 24 * 3600
OVERPASS_ENDPOINTS = [
    'https://overpass-api.de/api/interpreter',
    'https://overpass.kumi.systems/api/interpreter',
    'https://overpass.private.coffee/api/interpreter',
]
NETWORK_LINES_WANTED = ['1N', '1S', '1', '2', '3', '4', '5', '6', '8', '9', '10', '13']


def _dp_simplify(points, eps):
    """Douglas-Peucker polyline simplification (points = [[lat, lon], ...])."""
    if len(points) < 3:
        return points
    ax, ay = points[0]
    bx, by = points[-1]
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    dmax, idx = 0.0, 0
    for i in range(1, len(points) - 1):
        px, py = points[i]
        t = ((px - ax) * dx + (py - ay) * dy) / length_sq if length_sq else 0
        t = max(0.0, min(1.0, t))
        ex, ey = ax + t * dx - px, ay + t * dy - py
        d = (ex * ex + ey * ey) ** 0.5
        if d > dmax:
            dmax, idx = d, i
    if dmax > eps:
        left = _dp_simplify(points[:idx + 1], eps)
        right = _dp_simplify(points[idx:], eps)
        return left[:-1] + right
    return [points[0], points[-1]]


def _chain_ways(ways):
    """Join ordered OSM way geometries of a route relation into continuous polylines."""
    def same(p, q):
        return abs(p[0] - q[0]) < 1e-6 and abs(p[1] - q[1]) < 1e-6

    segments, cur, first_len = [], None, None
    for w in ways:
        if cur is None:
            cur, first_len = list(w), len(w)
            continue
        if same(cur[-1], w[0]):
            cur += w[1:]
        elif same(cur[-1], w[-1]):
            cur += list(reversed(w))[1:]
        elif len(cur) == first_len and same(cur[0], w[0]):
            cur = list(reversed(cur)) + w[1:]
        elif len(cur) == first_len and same(cur[0], w[-1]):
            cur = list(reversed(cur)) + list(reversed(w))[1:]
        else:
            segments.append(cur)
            cur, first_len = list(w), len(w)
    if cur:
        segments.append(cur)
    return [[[round(p[0], 5), round(p[1], 5)] for p in _dp_simplify(seg, 0.00002)] for seg in segments]


def _build_network_from_overpass():
    s, w, n, e = NETWORK_BBOX
    query = (
        f'[out:json][timeout:120];'
        f'rel["route"="tram"]({s},{w},{n},{e})->.r;'
        f'.r out geom;'
        f'node(r.r)["name"];'
        f'out tags;'
        f'way["railway"="tram"]({s},{w},{n},{e});'
        f'out geom;'
    )
    data = None
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            resp = requests.post(endpoint, data={'data': query}, timeout=90,
                                 headers={'User-Agent': 'MagdeburgMobil/6 (private hobby project)'})
            if resp.ok:
                data = resp.json()
                break
            print(f"[WARN] Overpass {endpoint} -> HTTP {resp.status_code}")
        except Exception as ex:
            print(f"[WARN] Overpass {endpoint} failed: {ex}")
    if not data:
        return None

    names = {el['id']: el.get('tags', {}).get('name', '')
             for el in data.get('elements', []) if el.get('type') == 'node'}

    lines, seen = [], set()
    stops_by_id = {}
    for el in data.get('elements', []):
        if el.get('type') != 'relation':
            continue
        tags = el.get('tags', {})
        ref = (tags.get('ref') or '').strip()
        if ref not in NETWORK_LINES_WANTED or ref in seen:
            continue
        if tags.get('route') != 'tram':
            continue
        seen.add(ref)
        ways = [[[g['lat'], g['lon']] for g in m['geometry']]
                for m in el.get('members', [])
                if m.get('type') == 'way' and m.get('geometry') and m.get('role', '') in ('', 'forward', 'backward')]
        line_key = re.sub(r'[NS]$', '', ref)  # "1N"/"1S" -> "1"
        for m in el.get('members', []):
            if m.get('type') == 'node' and 'stop' in (m.get('role') or '') and 'lat' in m:
                sid = m['ref']
                st = stops_by_id.setdefault(sid, {
                    'id': sid, 'lat': round(m['lat'], 5), 'lon': round(m['lon'], 5),
                    'name': names.get(sid, ''), 'lines': []
                })
                if line_key not in st['lines']:
                    st['lines'].append(line_key)
        lines.append({
            'ref': line_key,
            'variant': ref,
            'color': LINE_COLORS.get(line_key, '#888888'),
            'from': tags.get('from', ''),
            'to': tags.get('to', ''),
            'segs': _chain_ways(ways),
        })

    # merge stop positions with the same name (both platforms) into one station dot
    stations = {}
    for st in stops_by_id.values():
        key = st['name'] or f"#{st['id']}"
        if key in stations:
            s0 = stations[key]
            s0['_n'] += 1
            s0['lat'] += (st['lat'] - s0['lat']) / s0['_n']
            s0['lon'] += (st['lon'] - s0['lon']) / s0['_n']
            s0['lines'] = sorted(set(s0['lines']) | set(st['lines']), key=lambda x: int(re.sub(r'\D', '', x) or 0))
        else:
            stations[key] = dict(st, _n=1)
    station_list = [{'name': v['name'], 'lat': round(v['lat'], 5), 'lon': round(v['lon'], 5), 'lines': v['lines']}
                    for v in stations.values() if v['name']]

    # Physical track network (every railway=tram way, incl. Wendeschleifen and depots)
    tracks = []
    for el in data.get('elements', []):
        if el.get('type') == 'way' and el.get('geometry') and (el.get('tags') or {}).get('railway') == 'tram':
            pts = [[g['lat'], g['lon']] for g in el['geometry']]
            simp = _dp_simplify(pts, 0.000008)
            tracks.append([[round(p[0], 5), round(p[1], 5)] for p in simp])

    lines.sort(key=lambda l: int(re.sub(r'\D', '', l['ref']) or 0))
    return {
        'v': 2,
        'tracks': tracks,
        'generated': datetime.datetime.now(local_tz).isoformat(),
        'source': '© OpenStreetMap-Mitwirkende (ODbL)',
        'bbox': NETWORK_BBOX,
        'lines': lines,
        'stations': station_list,
    }


@app.route('/api/network')
def get_network():
    """Tram network geometry (from OpenStreetMap via Overpass), cached on disk for 7 days."""
    force = request.args.get('refresh') == '1'
    cached = None
    if not os.path.exists(NETWORK_CACHE_FILE) and not force:
        remote = _kv_get('network')
        if remote and remote.get('v') == 2:
            try:
                with open(NETWORK_CACHE_FILE, 'w', encoding='utf-8') as f:
                    json.dump(remote, f, ensure_ascii=False)
            except Exception:
                pass
            return jsonify(remote)
    if os.path.exists(NETWORK_CACHE_FILE):
        try:
            with open(NETWORK_CACHE_FILE, 'r', encoding='utf-8') as f:
                cached = json.load(f)
        except Exception:
            cached = None
        age = time.time() - os.path.getmtime(NETWORK_CACHE_FILE)
        if cached and cached.get('v') == 2 and age < NETWORK_CACHE_MAX_AGE and not force:
            return jsonify(cached)

    fresh = _build_network_from_overpass()
    if fresh and fresh.get('lines'):
        try:
            with open(NETWORK_CACHE_FILE, 'w', encoding='utf-8') as f:
                json.dump(fresh, f, ensure_ascii=False)
        except Exception as ex:
            print(f"[WARN] Could not write network cache: {ex}")
        _kv_set('network', fresh)
        return jsonify(fresh)
    if cached:
        return jsonify(cached)
    return jsonify({'error': 'Netzdaten derzeit nicht verfügbar', 'lines': [], 'stations': []}), 503


def _decode_hafas_polyline(encoded, precision=5):
    """Decode a Google-encoded polyline (HAFAS crdEncYX) to [[lat, lon], ...]."""
    coords, index, lat, lon = [], 0, 0, 0
    factor = 10 ** precision
    length = len(encoded)
    while index < length:
        for which in (0, 1):
            shift, result = 0, 0
            while True:
                b = ord(encoded[index]) - 63
                index += 1
                result |= (b & 0x1f) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if (result & 1) else (result >> 1)
            if which == 0:
                lat += delta
            else:
                lon += delta
        coords.append([lat / factor, lon / factor])
    return coords


def _point_along(poly, cum, frac):
    """Point at fraction (0..1) of the total length of a polyline."""
    if not poly:
        return None
    if len(poly) == 1 or cum[-1] <= 0:
        return poly[0]
    target = max(0.0, min(1.0, frac)) * cum[-1]
    for i in range(1, len(cum)):
        if cum[i] >= target:
            seg = cum[i] - cum[i - 1]
            t = (target - cum[i - 1]) / seg if seg > 0 else 0
            return [poly[i - 1][0] + (poly[i][0] - poly[i - 1][0]) * t,
                    poly[i - 1][1] + (poly[i][1] - poly[i - 1][1]) * t]
    return poly[-1]


def _classify_radar_product(prod, operator=''):
    name = (prod.get('name') or '').strip()
    low = name.lower()
    ctx = prod.get('prodCtx') or {}
    cat = (ctx.get('catOut') or ctx.get('catOutS') or '').strip().lower()
    op = (operator or '').lower()
    cls = prod.get('cls')
    # long-distance coaches (FlixBus & co.) – never a tram, even with line numbers like "N300"
    if 'flix' in op or 'flix' in low or cat in ('flx', 'fernbus', 'fb') or 'fernbus' in cat:
        return 'fernbus'
    if low.startswith('str') or low.startswith('tram') or cat in ('str', 'tram') or cls == 32:
        return 'tram'
    if low.startswith('bus') or low.startswith('ruf') or cat.startswith('bus') or cls == 64:
        return 'bus'
    if low.startswith('s') and re.match(r'^s\s*\d', low):
        return 'sbahn'
    if any(low.startswith(k) for k in ('re', 'rb', 'hex', 'erb')):
        return 'regional'
    if any(low.startswith(k) for k in ('ice', 'ic', 'ec')):
        return 'express'
    guess = classify_line_type(name, operator_name=operator or None)
    # without an explicit tram marker we don't trust a "tram" guess (e.g. coach line "N881")
    return 'bus' if guess == 'tram' else guess


_radar_cache = {'ts': 0, 'data': None}


_radar_seg_paths = {}     # (from, to) stop coords -> real path between two neighbouring stops


def _radar_seg_path(o, d):
    key = (round(o[0], 5), round(o[1], 5), round(d[0], 5), round(d[1], 5))
    if key not in _radar_seg_paths:
        path = None
        try:
            g = routesnap.tram_graph(_snap_network())
            path = g.path(o, d) if g else None
        except Exception:
            path = None
        if len(_radar_seg_paths) > 3000:
            _radar_seg_paths.clear()
        _radar_seg_paths[key] = path or [list(o), list(d)]
    return _radar_seg_paths[key]


def _radar_fix_detour(track, m_sec, proc, f_loc, t_loc, loc_crd):
    """New track if any frame lies on a detour between its two stops, else None."""
    if len(track) != len(m_sec):
        return None
    bad = False
    for i, fr in enumerate(track):
        o, d = loc_crd(f_loc[i]), loc_crd(t_loc[i] if i < len(t_loc) else None)
        if not o or not d:
            return None
        p = [fr[1], fr[2]]
        direct = routesnap.dist(o, d)
        if routesnap.dist(o, p) + routesnap.dist(p, d) > max(direct * 2.0, direct + 500):
            bad = True
            break
    if not bad:
        return None
    out = []
    for i, t_ms in enumerate(m_sec):
        o, d = loc_crd(f_loc[i]), loc_crd(t_loc[i])
        path = _radar_seg_path(o, d)
        cum = [0.0]
        for k in range(1, len(path)):
            cum.append(cum[-1] + routesnap.dist(path[k - 1], path[k]))
        target = max(0.0, min(1.0, (proc[i] or 0) / 100.0)) * cum[-1]
        k = 1
        while k < len(path) - 1 and cum[k] < target:
            k += 1
        seg = max(1e-6, cum[k] - cum[k - 1])
        f = max(0.0, min(1.0, (target - cum[k - 1]) / seg))
        a, b = path[k - 1], path[k]
        out.append([int(t_ms), round(a[0] + (b[0] - a[0]) * f, 6), round(a[1] + (b[1] - a[1]) * f, 6)])
    return out


@app.route('/api/radar')
def get_radar():
    """Live vehicle positions in Magdeburg via HAFAS JourneyGeoPos (with short animation tracks)."""
    debug_raw = request.args.get('raw') == '1'
    now_ts = time.time()
    if not debug_raw and _radar_cache['data'] and now_ts - _radar_cache['ts'] < 8:
        return jsonify(_radar_cache['data'])

    client = nasa_client or oebb_client
    if client is None:
        return jsonify({'error': 'Kein HAFAS-Client verfügbar', 'vehicles': []}), 503

    s, w, n, e = NETWORK_BBOX
    now = datetime.datetime.now(local_tz)
    duration_s = 40
    base_req = {
        'maxJny': 400,
        'onlyRT': False,
        'date': now.strftime('%Y%m%d'),
        'time': now.strftime('%H%M%S'),
        'rect': {
            'llCrd': {'x': int(w * 1e6), 'y': int(s * 1e6)},
            'urCrd': {'x': int(e * 1e6), 'y': int(n * 1e6)},
        },
        'perSize': duration_s * 1000,
        'perStep': 5000,
        'ageOfReport': True,
        'trainPosMode': 'CALC',
    }

    res, last_err = None, None
    for extra in ({},):  # polylines are delivered via common.polyL anyway
        try:
            req_body = dict(base_req, **extra)
            res = client.profile.request({'meth': 'JourneyGeoPos', 'req': req_body}).res
            if res is not None:
                break
        except Exception as ex:
            last_err = ex
            print(f"[WARN] JourneyGeoPos failed ({'with' if extra else 'without'} polyline): {ex}")
    if res is None:
        return jsonify({'error': f'Live-Positionen nicht verfügbar: {last_err}', 'vehicles': []}), 502

    if debug_raw:
        match = request.args.get('match')
        jl = res.get('jnyL') or []
        sample = [j for j in jl if match and match in (j.get('jid') or '')][:2] if match else jl[:2]
        loc_names = [l.get('name') for l in (res.get('common') or {}).get('locL', [])]
        for j in sample:
            j['_stopNames'] = [loc_names[st['locX']] if st.get('locX') is not None and st['locX'] < len(loc_names) else None
                               for st in j.get('stopL') or []]
            j.pop('ani', None)
        return jsonify({'keys': list(res.keys()), 'commonKeys': list((res.get('common') or {}).keys()),
                        'count': len(res.get('jnyL') or []), 'sample': sample,
                        'prodSample': (res.get('common') or {}).get('prodL', [])[:3],
                        'polySample': (res.get('common') or {}).get('polyL', [])[:1]})

    common = res.get('common') or {}
    prod_l = common.get('prodL') or []
    poly_l = common.get('polyL') or []
    loc_l = common.get('locL') or []
    vehicles = []

    for jny in res.get('jnyL') or []:
        try:
            prod = prod_l[jny['prodX']] if 'prodX' in jny and jny['prodX'] < len(prod_l) else {}
            name = (prod.get('name') or prod.get('nameS') or '').strip()
            if not name:
                continue
            op_l = common.get('opL') or []
            op_x = prod.get('oprX')
            operator = (op_l[op_x].get('name') or '') if isinstance(op_x, int) and op_x < len(op_l) else ''
            vtype = _classify_radar_product(prod, operator)
            short = (prod.get('nameS') or (prod.get('prodCtx') or {}).get('line') or re.sub(r'^(Str|Bus|Tram)\s*', '', name)).strip()
            pos = jny.get('pos') or {}
            if 'x' not in pos or 'y' not in pos:
                continue
            lat, lon = pos['y'] / 1e6, pos['x'] / 1e6

            # Animation track: HAFAS gives, per frame, the segment (from-stop -> to-stop)
            # and the progress in percent on that segment; we map it onto the polyline.
            track = []
            ani = jny.get('ani') or {}
            poly = None
            if ani.get('poly') and ani['poly'].get('crdEncYX'):
                poly = _decode_hafas_polyline(ani['poly']['crdEncYX'])
            elif ani.get('polyG') and ani['polyG'].get('polyXL'):
                px = ani['polyG']['polyXL'][0]
                if px < len(poly_l) and poly_l[px].get('crdEncYX'):
                    poly = _decode_hafas_polyline(poly_l[px]['crdEncYX'])
            m_sec = ani.get('mSec') or []
            proc = ani.get('proc') or []
            f_loc = ani.get('fLocX') or []
            t_loc = ani.get('tLocX') or []

            def loc_crd(ix):
                if ix is None or ix < 0 or ix >= len(loc_l):
                    return None
                c = loc_l[ix].get('crd') or {}
                if 'x' in c and 'y' in c:
                    return [c['y'] / 1e6, c['x'] / 1e6]
                return None

            def nearest_idx(pt, start=0):
                best, best_i = None, None
                for i in range(start, len(poly)):
                    d = (poly[i][0] - pt[0]) ** 2 + ((poly[i][1] - pt[1]) * 0.615) ** 2
                    if best is None or d < best:
                        best, best_i = d, i
                return best_i

            proc_abs = ani.get('procAbs') or []
            if poly and len(poly) > 1 and m_sec and len(proc_abs) == len(m_sec):
                # The movement polyline covers exactly the path driven during the period
                # (starts at the current position). procAbs grows monotonically along it.
                cum = [0.0]
                for k in range(1, len(poly)):
                    dl = poly[k][0] - poly[k - 1][0]
                    dn = (poly[k][1] - poly[k - 1][1]) * 0.615
                    cum.append(cum[-1] + (dl * dl + dn * dn) ** 0.5)
                p0, p1 = proc_abs[0], proc_abs[-1]
                span = (p1 - p0) if p1 != p0 else 0
                for t_ms, pa in zip(m_sec, proc_abs):
                    frac = ((pa - p0) / span) if span else 0.0
                    pt = _point_along(poly, cum, frac)
                    if pt:
                        track.append([int(t_ms), round(pt[0], 6), round(pt[1], 6)])
            elif m_sec and len(proc) == len(m_sec):
                for i, t_ms in enumerate(m_sec):
                    frac = max(0.0, min(1.0, proc[i] / 100.0))
                    o = loc_crd(f_loc[i]) if i < len(f_loc) else None
                    d = loc_crd(t_loc[i]) if i < len(t_loc) else None
                    pt = None
                    if poly and len(poly) > 1 and o and d:
                        io = nearest_idx(o)
                        idd = nearest_idx(d, io) if io is not None else None
                        if io is not None and idd is not None and idd > io:
                            sub = poly[io:idd + 1]
                            cum = [0.0]
                            for k in range(1, len(sub)):
                                dl = sub[k][0] - sub[k - 1][0]
                                dn = (sub[k][1] - sub[k - 1][1]) * 0.615
                                cum.append(cum[-1] + (dl * dl + dn * dn) ** 0.5)
                            pt = _point_along(sub, cum, frac)
                    if pt is None and o and d:
                        pt = [o[0] + (d[0] - o[0]) * frac, o[1] + (d[1] - o[1]) * frac]
                    if pt:
                        track.append([int(t_ms), round(pt[0], 6), round(pt[1], 6)])

            # HAFAS computes positions along its own (sometimes broken) polyline: a tram can then
            # appear on a 5 km loop it never drives (e.g. line 10 at the Nordbrückenzug). Positions
            # off the way between the two stops are recomputed on the real track between them.
            if vtype == 'tram' and track and m_sec and len(proc) == len(m_sec) and len(f_loc) == len(m_sec):
                try:
                    fixed = _radar_fix_detour(track, m_sec, proc, f_loc, t_loc, loc_crd)
                    if fixed:
                        track = fixed
                        lat, lon = track[0][1], track[0][2]
                except Exception as ex:
                    print(f"[WARN] radar detour fix: {ex}")

            # Next stop + current delay from the stop list.
            # HAFAS sometimes reports nonsense for a single stop (e.g. +39 at one stop, -1 at the next),
            # so a stop only counts if its realtime is not later than the following stop's realtime.
            now_hms = now.strftime('%H%M%S')
            next_stop, delay_min = '', None
            rt_state = 'ok'
            cancelled_stops = []
            trip_start, trip_origin = '', ''

            def to_sec(v):
                v = str(v)[-6:]
                return int(v[0:2]) * 3600 + int(v[2:4]) * 60 + int(v[4:6] or 0)

            def stop_delay(st):
                t_r = st.get('dTimeR') or st.get('aTimeR')
                t_s = st.get('dTimeS') or st.get('aTimeS')
                if not (t_r and t_s):
                    return None
                diff = to_sec(t_r) - to_sec(t_s)
                if diff > 43200:
                    diff -= 86400
                elif diff < -43200:
                    diff += 86400
                return diff

            def stop_rt(st):
                t = st.get('aTimeR') or st.get('dTimeR') or st.get('aTimeS') or st.get('dTimeS')
                return to_sec(t) if t else None

            try:
                stops_l = jny.get('stopL') or []
                # planned departure at the first stop: together with line + direction this identifies
                # the trip in the timetable (same every Werktag / Samstag / Sonntag) – Fahrtenschreiber
                if stops_l:
                    t0 = str(stops_l[0].get('dTimeS') or stops_l[0].get('aTimeS') or '')
                    if len(t0) >= 6:
                        trip_start = f"{t0[-6:-4]}:{t0[-4:-2]}"
                    lx0 = stops_l[0].get('locX')
                    if lx0 is not None and lx0 < len(loc_l):
                        trip_origin = loc_l[lx0].get('name', '')
                # stops this trip doesn't serve (Ausfall) – the whole trip when HAFAS says so
                for st in stops_l:
                    if jny.get('isCncl') or st.get('aCncl') or st.get('dCncl'):
                        lx_c = st.get('locX')
                        if lx_c is not None and lx_c < len(loc_l):
                            cancelled_stops.append(loc_l[lx_c].get('name', ''))
                upcoming = [st for st in stops_l
                            if (st.get('aTimeR') or st.get('dTimeR') or st.get('aTimeS') or st.get('dTimeS') or '')[-6:] >= now_hms]
                chosen = None
                for k, st in enumerate(upcoming):
                    nxt = upcoming[k + 1] if k + 1 < len(upcoming) else None
                    a, b = stop_rt(st), (stop_rt(nxt) if nxt else None)
                    if a is not None and b is not None and a > b + 60:
                        continue  # implausible realtime at this stop
                    chosen = st
                    break
                if chosen is None and upcoming:
                    chosen = upcoming[-1]
                if chosen is not None:
                    lx = chosen.get('locX')
                    if lx is not None and lx < len(loc_l):
                        next_stop = loc_l[lx].get('name', '')
                    diff = stop_delay(chosen)
                    if diff is not None:
                        # round to whole minutes like the departure boards (< 30 s counts as on time)
                        delay_min = int(diff / 60.0 + (0.5 if diff >= 0 else -0.5)) if abs(diff) >= 30 else 0
                    # big deviations are cross-checked against the stop's board (see _rt_checked_delay)
                    if delay_min is not None and abs(delay_min) >= RT_VERIFY_MIN and vtype in ('tram', 'bus', 'sev'):
                        loc = loc_l[lx] if lx is not None and lx < len(loc_l) else {}
                        ext_id = loc.get('extId')
                        if not ext_id:
                            m_l = re.search(r'@L=(\d+)@', loc.get('lid') or '')
                            ext_id = m_l.group(1) if m_l else None
                        planned_dt = _hafas_dt(jny.get('date') or now.strftime('%Y%m%d'),
                                               chosen.get('dTimeS') or chosen.get('aTimeS'))
                        is_last = chosen is stops_l[-1] or not (chosen.get('dTimeS') or chosen.get('dTimeR'))
                        delay_min, rt_state = _rt_checked_delay(jny.get('jid'), delay_min, ext_id, planned_dt, is_last)
            except Exception:
                delay_min = None

            line_key = normalize_line_name(name)
            color = get_line_color(name) if vtype in ('tram', 'bus', 'sev') else LINE_COLORS.get(line_key, '#64748b')
            if vtype == 'sbahn':
                color = '#00975F'
            elif vtype in ('regional', 'express'):
                color = '#E30513'
            elif vtype == 'fernbus':
                color = '#5f9e1f'

            # run by the MVB? (the statistics only count MVB trams/buses; regional buses like 613/720 don't)
            stop_names = [loc_l[st['locX']].get('name', '') for st in (jny.get('stopL') or [])
                          if isinstance(st.get('locX'), int) and st['locX'] < len(loc_l)]
            is_mvb = _is_mvb_line(vtype, short, operator, (trip_origin, next_stop, *stop_names[-1:], *stop_names[:1]))

            vehicles.append({
                'id': jny.get('jid'),
                'mvb': is_mvb,
                'operator': _short_operator(operator) if operator else ('MVB' if is_mvb else None),
                'line': name,
                'short': short,
                'type': 'sev' if vtype == 'sev' else vtype,
                'direction': jny.get('dirTxt', ''),
                'lat': round(lat, 6),
                'lon': round(lon, 6),
                'color': color,
                'track': track,
                'nextStop': next_stop,
                'delay': delay_min,
                'rtState': rt_state,
                'cancelled': [c for c in cancelled_stops if c][:60],
                'start': trip_start,
                'origin': trip_origin,
            })
        except Exception as ex:
            print(f"[WARN] radar parse: {ex}")

    payload = {'ts': int(now_ts * 1000), 'duration': duration_s * 1000, 'vehicles': vehicles}
    _radar_cache['ts'] = now_ts
    _radar_cache['data'] = payload
    return jsonify(payload)



# -------------------------------------------------------------------
# Trip geometry (current real route incl. line changes) via JourneyDetails
# -------------------------------------------------------------------
import threading

_trip_cache = {}
_TRIP_CACHE_TTL = 45


# -------------------------------------------------------------------
# Realtime cross-check for the live map
# HAFAS' position service (JourneyGeoPos) sometimes carries a stale or bogus
# prognosis for a trip (e.g. +38 while the station board says -2, or "ghost"
# trips whose delay keeps growing). Big deviations are therefore checked
# against the departure/arrival board of the vehicle's next stop – the same
# source the departure list in the app uses – before they are shown.
# -------------------------------------------------------------------
from concurrent.futures import ThreadPoolExecutor as _RtPool

RT_VERIFY_MIN = 6          # |delay| from which a value gets verified
RT_VERIFY_TTL = 75         # seconds a verification result stays valid
_rt_verify = {}            # jid -> {'ts', 'delay' (int|None), 'found' (bool)}
_rt_board_cache = {}       # (extId, kind, minute) -> (ts, {zi: delay})
_rt_pending = set()
_rt_lock = threading.Lock()
_rt_pool = _RtPool(max_workers=3)


def _jid_zi(jid):
    m = re.search(r'#ZI#(\d+)#', jid or '')
    return m.group(1) if m else None


def _rt_board(ext_id, when, span_min, kind):
    """Board around `when` -> {ZI: delay_minutes|None}. Cached briefly."""
    key = (ext_id, kind, when.strftime('%H%M'), span_min)
    hit = _rt_board_cache.get(key)
    if hit and time.time() - hit[0] < 45:
        return hit[1]
    client = nasa_client or oebb_client
    fn = client.arrivals if kind == 'arr' else client.departures
    legs = fn(station=ext_id, date=when, duration=span_min, max_trips=80) or []
    out = {}
    for lg in legs:
        zi = _jid_zi(str(getattr(lg, 'id', '') or ''))
        if not zi:
            continue
        d = getattr(lg, 'delay', None)
        out[zi] = int(round(d.total_seconds() / 60)) if d is not None else None
    _rt_board_cache[key] = (time.time(), out)
    if len(_rt_board_cache) > 300:
        for k in sorted(_rt_board_cache, key=lambda k: _rt_board_cache[k][0])[:100]:
            _rt_board_cache.pop(k, None)
    return out


def _rt_verify_job(jid, ext_id, planned_dt, delay, is_last):
    try:
        span = min(150, max(30, abs(delay) + 20))
        start = planned_dt - datetime.timedelta(minutes=2)
        board = _rt_board(ext_id, start, span, 'arr' if is_last else 'dep')
        zi = _jid_zi(jid)
        if zi in board:
            res = {'ts': time.time(), 'delay': board[zi], 'found': True}
        else:
            res = {'ts': time.time(), 'delay': None, 'found': False}
    except Exception as ex:
        print(f"[WARN] rt verify {jid[:30]}: {ex}")
        res = {'ts': time.time(), 'delay': None, 'found': False, 'error': True}
    with _rt_lock:
        _rt_verify[jid] = res
        _rt_pending.discard(jid)
        if len(_rt_verify) > 800:
            for k in sorted(_rt_verify, key=lambda k: _rt_verify[k]['ts'])[:200]:
                _rt_verify.pop(k, None)


def _trip_with_checked_rt(jid, trip):
    """Keep the trip view consistent with the (board-verified) value on the map."""
    if not isinstance(trip, dict) or not trip.get('stops'):
        return trip
    v = _rt_verify.get(jid)
    if not v or time.time() - v['ts'] > 3 * RT_VERIFY_TTL or v.get('error'):
        return trip
    upcoming = [st for st in trip['stops'] if not st.get('passed')]
    if not upcoming:
        return trip
    cur = upcoming[0].get('delay')
    want = v['delay'] if v.get('found') else None
    if cur is not None and want is not None and abs(cur - want) < 3:
        return trip
    if cur is None and want is None:
        return trip
    fixed = dict(trip)
    stops = []
    now = datetime.datetime.now(local_tz)
    now_min = now.hour * 60 + now.minute
    for st in trip['stops']:
        st = dict(st)
        if not st.get('passed'):
            st['delay'] = want
            try:
                h, m = map(int, st['time'].split(':'))
                t = (h * 60 + m + (want or 0)) % 1440
                st['rt'] = f"{t // 60:02d}:{t % 60:02d}" if want is not None else None
                ahead = (t - now_min + 720) % 1440 - 720   # minutes from now, -720..719
                st['passed'] = ahead < 0
            except Exception:
                if want is None:
                    st['rt'] = None
        stops.append(st)
    fixed['stops'] = stops
    fixed['rtCorrected'] = True
    return fixed


def _rt_checked_delay(jid, delay, ext_id, planned_dt, is_last):
    """Returns (delay_to_show, state). state: 'ok' | 'checked' | 'pending' | 'unsure'."""
    if delay is None or abs(delay) < RT_VERIFY_MIN or not ext_id or planned_dt is None:
        return delay, 'ok'
    now_ts = time.time()
    with _rt_lock:
        v = _rt_verify.get(jid)
        fresh = v is not None and now_ts - v['ts'] < RT_VERIFY_TTL
        if not fresh and jid not in _rt_pending:
            _rt_pending.add(jid)
            _rt_pool.submit(_rt_verify_job, jid, ext_id, planned_dt, delay, is_last)
    if v is None:
        return None, 'pending'
    if v.get('found'):
        return v['delay'], 'checked'
    if v.get('error'):
        return delay, 'ok'          # board not reachable: keep HAFAS' own value
    return None, 'unsure'           # trip not on the board -> don't show a made-up delay


def _hafas_dt(date_str, time_str):
    """Combine HAFAS date (YYYYMMDD) and time (HHMMSS / DDHHMMSS) to an aware datetime."""
    if not date_str or not time_str:
        return None
    try:
        base = datetime.datetime.strptime(date_str, '%Y%m%d')
        t = str(time_str)
        days = 0
        if len(t) > 6:
            days = int(t[:-6])
            t = t[-6:]
        t = t.zfill(6)
        dt = base + datetime.timedelta(days=days, hours=int(t[0:2]), minutes=int(t[2:4]), seconds=int(t[4:6]))
        return local_tz.localize(dt) if hasattr(local_tz, 'localize') else dt.replace(tzinfo=local_tz)
    except Exception:
        return None


# ---- Linienwege: HAFAS shapes onto real tracks / roads (routesnap.py) ----
import routesnap
routesnap.init(os.path.join(CACHE_DIR, 'routesnap_v1.json'),
               remote_get=lambda: _kv_get('routesnap_v1'), remote_put=lambda packed: _kv_set('routesnap_v1', packed))
ROUTESNAP_ON = os.environ.get('ROUTESNAP', '1') != '0'
_snap_net = {'mtime': None, 'data': None, 'next': 0.0}
_snap_net_lock = threading.Lock()


def _snap_network():
    """Tram track network for snapping (the /api/network cache; never builds it here)."""
    try:
        if os.path.exists(NETWORK_CACHE_FILE):
            mt = os.path.getmtime(NETWORK_CACHE_FILE)
            if mt != _snap_net['mtime']:
                with open(NETWORK_CACHE_FILE, 'r', encoding='utf-8') as f:
                    _snap_net['data'] = json.load(f)
                _snap_net['mtime'] = mt
        elif _snap_net['data'] is None and time.time() > _snap_net['next']:
            with _snap_net_lock:                       # others wait for it: without the tracks no diversion can be drawn
                if _snap_net['data'] is None and time.time() > _snap_net['next']:
                    remote = _kv_get('network')
                    if remote and remote.get('v') == 2:
                        _snap_net['data'] = remote
                    else:                              # try again soon, not never
                        _snap_net['next'] = time.time() + 30
    except Exception as ex:
        print(f"[WARN] snap network: {ex}")
    return _snap_net['data']


def _snap_kind(vtype):
    return 'tram' if vtype == 'tram' else ('bus' if vtype in ('bus', 'sev') else None)


def _snap_shape(shape, vtype, fill_roads=False):
    """Long straight HAFAS pieces -> along the tram tracks / the roads. Never makes it worse:
    on any problem the original shape is returned."""
    kind = _snap_kind(vtype)
    if not ROUTESNAP_ON or not kind or len(shape or []) < 2:
        return shape
    try:
        if kind == 'bus':
            if fill_roads:
                routesnap.fill_roads(shape)
            else:
                routesnap.queue_roads(shape)
        return routesnap.snap(shape, kind, _snap_network() if kind == 'tram' else None)
    except Exception as ex:
        print(f"[WARN] snap: {ex}")
        return shape


def _clean_shape(shape, coords, vtype):
    """HAFAS shape -> loops between neighbouring stops removed, long straight pieces on tracks/roads."""
    kind = _snap_kind(vtype)
    if not ROUTESNAP_ON or not kind or len(shape or []) < 2:
        return shape
    try:
        net = _snap_network() if kind == 'tram' else None
        shape, _ = routesnap.fix_detours(shape, _fit_stops_to_shape(shape, coords), kind, net)
    except Exception as ex:
        print(f"[WARN] detour fix: {ex}")
    return _snap_shape(shape, vtype)


def _resnap_trip(trip):
    """Line-shape builder: wait for the road pieces of a bus trip, then refit the stops."""
    if _snap_kind(trip.get('type')) != 'bus' or not ROUTESNAP_ON:
        return trip
    shape = trip.get('shape') or []
    new = _snap_shape(shape, trip.get('type'), fill_roads=True)
    if len(new) == len(shape):
        return trip
    trip = dict(trip, shape=[[round(p[0], 6), round(p[1], 6)] for p in new])
    stops = [dict(st) for st in trip.get('stops') or []]
    idxs = _fit_stops_to_shape(new, [(st['lat'], st['lon']) if st.get('lat') else None for st in stops])
    for st, ix in zip(stops, idxs):
        st['shapeIdx'] = ix
    trip['stops'] = stops
    return trip


def _fit_stops_to_shape(shape, coords):
    """Monotonic assignment of stops to shape points minimising the total distance."""
    m = len(shape)
    INF = float('inf')
    prev = None
    back = []
    for c in coords:
        if c is None:
            back.append(None)
            continue
        lat, lon = c
        cost = [(((p[0] - lat) * 111.0) ** 2 + ((p[1] - lon) * 68.3) ** 2) ** 0.5 for p in shape]
        cur = [INF] * m
        arg = [0] * m
        if prev is None:
            cur = cost
        else:
            best, best_j = INF, 0
            for j in range(m):
                if prev[j] < best:
                    best, best_j = prev[j], j
                cur[j] = cost[j] + best
                arg[j] = best_j
        back.append(arg if prev is not None else None)
        prev = cur
    if prev is None:
        return [None] * len(coords)
    # backtrack
    j = min(range(m), key=lambda k: (prev[k], k))
    out = [None] * len(coords)
    real = [i for i, c in enumerate(coords) if c is not None]
    for pos in range(len(real) - 1, -1, -1):
        i = real[pos]
        out[i] = j
        arg = back[i]
        if arg is not None:
            j = arg[j]
    return out


def _fetch_trip(jid, want_raw=False):
    if jid and jid.startswith('db|'):
        return _db_trip(jid)
    if jid and jid.startswith('tr|'):
        return _tr_trip(jid)
    now_ts = time.time()
    hit = _trip_cache.get(jid)
    if hit and not want_raw and now_ts - hit[0] < _TRIP_CACHE_TTL:
        return hit[1]

    res, last_err = None, None
    for client in [c for c in (nasa_client, oebb_client) if c is not None]:
        for req in ({'jid': jid, 'getPolyline': True}, {'jid': jid}):
            try:
                r = client.profile.request({'meth': 'JourneyDetails', 'req': req}).res
                if r and r.get('journey'):
                    res = r
                    break
            except Exception as ex:
                last_err = ex
        if res:
            break
    if res is None:
        raise RuntimeError(f'JourneyDetails fehlgeschlagen: {last_err}')
    if want_raw:
        j = res.get('journey', {})
        c = res.get('common', {})
        return {'journeyKeys': list(j.keys()), 'stop0': (j.get('stopL') or [None])[0],
                'polyG': j.get('polyG'), 'polyKeys': list((c.get('polyL') or [{}])[0].keys()) if c.get('polyL') else None,
                'ppLocRefL': ((c.get('polyL') or [{}])[0].get('ppLocRefL') or [])[:5] if c.get('polyL') else None,
                'nStops': len(j.get('stopL') or []),
                # diagnostics: the shape exactly as HAFAS sends it (before snapping)
                'rawShape': [_decode_hafas_polyline(pl['crdEncYX']) for pl in (c.get('polyL') or []) if pl.get('crdEncYX')]}

    journey = res.get('journey', {})
    common = res.get('common', {})
    prod_l = common.get('prodL') or []
    loc_l = common.get('locL') or []
    poly_l = common.get('polyL') or []
    date_str = journey.get('date')
    now = datetime.datetime.now(local_tz)

    def prod_info(px):
        prod = prod_l[px] if px is not None and 0 <= px < len(prod_l) else {}
        name = (prod.get('name') or prod.get('nameS') or '').strip()
        short = (prod.get('nameS') or (prod.get('prodCtx') or {}).get('line') or re.sub(r'^(Str|Bus|Tram)\s*', '', name)).strip()
        vtype = _classify_radar_product(prod) if prod else 'bus'
        color = get_line_color(name) if name else '#64748b'
        if vtype == 'sbahn':
            color = '#00975F'
        elif vtype in ('regional', 'express'):
            color = '#E30513'
        return name, short, vtype, color

    main_name, main_short, main_type, main_color = prod_info(journey.get('prodX'))

    shape, pp_refs = [], []
    poly_entry = None
    if (journey.get('polyG') or {}).get('polyXL'):
        px = journey['polyG']['polyXL'][0]
        if px < len(poly_l):
            poly_entry = poly_l[px]
    elif journey.get('poly'):
        poly_entry = journey['poly']
    if poly_entry and poly_entry.get('crdEncYX'):
        shape = _decode_hafas_polyline(poly_entry['crdEncYX'])
        pp_refs = poly_entry.get('ppLocRefL') or []

    stops = []
    for st in journey.get('stopL') or []:
        lx = st.get('locX')
        loc = loc_l[lx] if lx is not None and lx < len(loc_l) else {}
        crd = loc.get('crd') or {}
        px = st.get('dProdX', st.get('aProdX', journey.get('prodX')))
        name, short, vtype, color = prod_info(px)
        planned = st.get('dTimeS') or st.get('aTimeS')
        real = st.get('dTimeR') or st.get('aTimeR')
        dt_p = _hafas_dt(date_str, planned)
        dt_r = _hafas_dt(date_str, real) if real else None
        ref_dt = dt_r or dt_p
        delay = int(round((dt_r - dt_p).total_seconds() / 60)) if (dt_r and dt_p) else None
        stops.append({
            'name': (loc.get('name') or '').replace('Magdeburg, ', ''),
            'lat': crd.get('y', 0) / 1e6 if crd else None,
            'lon': crd.get('x', 0) / 1e6 if crd else None,
            'time': dt_p.strftime('%H:%M') if dt_p else '',
            'rt': dt_r.strftime('%H:%M') if dt_r else None,
            'delay': delay,
            'passed': bool(ref_dt and ref_dt < now),
            'line': name or main_name,
            'short': short or main_short,
            'color': color,
            'cancelled': bool(st.get('aCncl') or st.get('dCncl')),
            '_locX': lx,
            '_type': vtype,
        })

    # Map every stop to an index in the shape. HAFAS polylines sometimes contain extra
    # bits (a second pass or the next circulation), so we do a monotonic best fit:
    # stops must appear in order along the shape, ties go to the earliest point.
    if shape:
        coords = [(st['lat'], st['lon']) if st['lat'] else None for st in stops]
        shape = _clean_shape(shape, coords, main_type)
        idxs = _fit_stops_to_shape(shape, coords)
        for st, ix in zip(stops, idxs):
            st['shapeIdx'] = ix
        valid = [ix for ix in idxs if ix is not None]
        if valid:
            a, b = min(valid), max(valid)
            if a > 0 or b < len(shape) - 1:
                shape = shape[a:b + 1]
                for st in stops:
                    if st.get('shapeIdx') is not None:
                        st['shapeIdx'] -= a
    for st in stops:
        st.pop('_locX', None)

    trip = {
        'id': jid,
        'line': main_name,
        'short': main_short,
        'type': main_type,
        'color': main_color,
        'direction': journey.get('dirTxt', ''),
        'types': {st['short']: st.pop('_type', main_type) for st in stops},
        'stops': stops,
        'shape': [[round(p[0], 6), round(p[1], 6)] for p in shape],
    }
    _trip_cache[jid] = (now_ts, trip)
    if len(_trip_cache) > 400:
        for k in sorted(_trip_cache, key=lambda k: _trip_cache[k][0])[:100]:
            _trip_cache.pop(k, None)
    return trip


@app.route('/api/trip')
def get_trip():
    jid = request.args.get('jid', '')
    if not jid:
        return jsonify({'error': 'jid fehlt'}), 400
    try:
        trip = _fetch_trip(jid, want_raw=request.args.get('raw') == '1')
        return jsonify(_trip_with_checked_rt(jid, trip))
    except Exception as ex:
        print(f"[WARN] trip {jid[:40]}: {ex}")
        return jsonify({'error': str(ex)}), 502


# -------------------------------------------------------------------
# Current line shapes (built in the background from live trips)
# -------------------------------------------------------------------
LINE_SHAPES_FILE = os.path.join(CACHE_DIR, 'line_shapes_v5.json')   # v5: HAFAS loops removed, snapped to tracks/roads
LINE_SHAPES_MAX_AGE = 12 * 3600
_line_shapes = {'loaded': False, 'lines': {}}
_line_shapes_lock = threading.Lock()
_line_shapes_worker = {'running': False}


def _line_key(v):
    group = 'tram' if v.get('type') == 'tram' else ('bus' if v.get('type') in ('bus', 'sev') else None)
    if not group:
        return None
    return f"{group}:{v.get('short') or v.get('line')}"


def _load_line_shapes():
    if _line_shapes['loaded']:
        return
    _line_shapes['loaded'] = True
    try:
        data = None
        if os.path.exists(LINE_SHAPES_FILE):
            with open(LINE_SHAPES_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
        else:                                       # after a restart: the copy in the shared store
            packed = _kv_get('line_shapes_v5')
            if isinstance(packed, str) and packed:
                data = routesnap.unpack(packed)
                _line_shapes_kv['last'] = time.time()
        if data:
            cutoff = time.time() - LINE_SHAPES_MAX_AGE
            for k, v in (data.get('lines') or {}).items():
                v['shapes'] = {d: s for d, s in (v.get('shapes') or {}).items() if s.get('ts', 0) > cutoff}
                if v['shapes']:
                    _line_shapes['lines'][k] = v
    except Exception as ex:
        print(f"[WARN] line shapes cache: {ex}")


_line_shapes_kv = {'last': 0.0}


def _save_line_shapes():
    try:
        with open(LINE_SHAPES_FILE, 'w', encoding='utf-8') as f:
            json.dump({'lines': _line_shapes['lines']}, f, ensure_ascii=False)
    except Exception as ex:
        print(f"[WARN] could not save line shapes: {ex}")
    # copy to the shared store every few minutes, so a restarted server has the routes at once
    if time.time() - _line_shapes_kv['last'] > 300:
        _line_shapes_kv['last'] = time.time()
        try:
            lines = {k: {kk: vv for kk, vv in v.items() if not kk.startswith('_')} for k, v in _line_shapes['lines'].items()}
            _kv_set('line_shapes_v5', routesnap.pack({'lines': lines}))
        except Exception as ex:
            print(f"[WARN] line shapes upload: {ex}")


_shape_min_ts = {}      # line key -> its way must be newer than this (lines with a current disruption)


def _refresh_disrupted_lines(items, now):
    """Lines with a current message: look at their live trips again at once, then every 20 minutes
    (normally a way is kept for 12 hours) - otherwise a new diversion would show up far too late."""
    since = _shape_min_ts.get('_since') or {}
    active = {k for it in items if not it.get('done') for k in it.get('lines') or []}
    since = {k: since.get(k, now) for k in active}
    _shape_min_ts.clear()
    _shape_min_ts.update({k: max(t, now - 1200) for k, t in since.items()})
    _shape_min_ts['_since'] = since
    with app.test_request_context('/api/line-shapes'):
        get_line_shapes()


def _fresh_shapes(entry):
    """The ways seen in the latest look at a line (older ones may be from before the disruption)."""
    shapes = [s for s in (entry.get('shapes') or {}).values() if s.get('pts')]
    newest = max((s.get('ts', 0) for s in shapes), default=0)
    return [s for s in shapes if s.get('ts', 0) > newest - 3600]


def _diversion_stops(entry, runs, regular, around):
    """(served, skipped) stops of a line during a disruption, as [[name, lat, lon], …].
    served: called at now on the way round (runs); skipped: cancelled, or on the normal way but not
    on the current one. Everything comes from the live trips; without them both stay empty."""
    fresh = [s for s in _fresh_shapes(entry) if s.get('st')]
    if not fresh:
        return [], []
    called = {st[0]: st[1:3] for s in fresh for st in s['st'] if not st[3]}
    gone = {st[0]: st[1:3] for s in fresh for st in s['st'] if st[3] and st[0] not in called}

    def close(p, segs, m):
        return any(routesnap._seg_dist(p, a, b) < m for a, b in segs)
    reg = [(a, b) for seg in regular or [] for a, b in zip(seg, seg[1:])]
    served, order = [], [p for run in runs or [] for p in run]
    if reg and order:
        way = [(a, b) for run in runs for a, b in zip(run, run[1:])]
        served = [[n, *p] for n, p in called.items() if close(p, way, 70) and not close(p, reg, 50)]
        served.sort(key=lambda x: min(range(len(order)), key=lambda i: routesnap.dist(x[1:], order[i])))
        live = [(a, b) for s in fresh for a, b in zip(s['pts'], s['pts'][1:])]
        for n, p in (entry.get('stops') or {}).items():
            if n not in called and n not in gone and close(p, reg, 50) and not close(p, live, 50) and _near_any(p, order, 2500):
                gone[n] = p
    skipped = [[n, *p] for n, p in gone.items() if _near_any(p, order + list(around or []), 2500)]
    skipped.sort(key=lambda x: -x[1])
    return served[:20], skipped[:20]


def _line_shapes_job(jobs):
    try:
        for key, direction, jid, meta in jobs:
            try:
                trip = _resnap_trip(_fetch_trip(jid))
            except Exception as ex:
                print(f"[WARN] line shape {key}/{direction}: {ex}")
                continue
            shape = trip.get('shape') or []
            if len(shape) < 2:
                continue
            pieces, changes = _split_trip_by_line(trip)
            with _line_shapes_lock:
                for pkey, pmeta, pts in pieces:
                    simp = [[round(p[0], 5), round(p[1], 5)] for p in _dp_simplify(pts, 0.000008)]
                    if len(simp) < 2:
                        continue
                    entry = _line_shapes['lines'].setdefault(pkey, dict(pmeta, shapes={}, changes={}))
                    if pkey == key:
                        entry.update(meta)
                    entry.setdefault('changes', {})
                    if (usualway.depot_end(pkey, simp) is not None and (entry['shapes'].get(direction) or {}).get('pts')
                            and usualway.depot_end(pkey, entry['shapes'][direction]['pts']) is None):
                        entry['shapes'][direction]['ts'] = time.time() - LINE_SHAPES_MAX_AGE + 2400
                        continue
                    served = [[st['name'], round(st['lat'], 5), round(st['lon'], 5), int(bool(st.get('cancelled')))]
                              for st in trip.get('stops') or [] if st.get('name') and st.get('lat') is not None
                              and _line_key({'type': (trip.get('types') or {}).get(st.get('short'), trip.get('type')),
                                             'short': st.get('short'), 'line': st.get('line')}) == pkey]
                    entry['shapes'][f"{direction}|{trip.get('short')}" if pkey != key else direction] = {
                        'ts': time.time(), 'pts': simp, 'st': served}
                # remember which stops each line serves (for the stop signs on the map)
                types = trip.get('types') or {}
                for st in trip.get('stops') or []:
                    if st.get('lat') is None or not st.get('name'):
                        continue
                    sk = _line_key({'type': types.get(st.get('short'), trip.get('type')), 'short': st.get('short'), 'line': st.get('line')})
                    if sk and sk in _line_shapes['lines']:
                        _line_shapes['lines'][sk].setdefault('stops', {})[st['name']] = [round(st['lat'], 5), round(st['lon'], 5)]
                for ch in changes:
                    for ck in (ch['fromKey'], ch['toKey']):
                        if ck in _line_shapes['lines']:
                            _line_shapes['lines'][ck].setdefault('changes', {})[ch['id']] = dict(ch, ts=time.time())
            time.sleep(0.25)  # be gentle with the HAFAS server
        with _line_shapes_lock:
            _save_line_shapes()
    finally:
        _line_shapes_worker['running'] = False


def _split_trip_by_line(trip):
    """Cut a trip shape into per-line pieces (a trip may change its line number on the way)."""
    shape = trip.get('shape') or []
    stops = [st for st in trip.get('stops') or [] if st.get('shapeIdx') is not None]
    types = trip.get('types') or {}
    pieces, changes = [], []
    if len(stops) < 2:
        key = _line_key({'type': trip.get('type'), 'short': trip.get('short'), 'line': trip.get('line')})
        if key:
            pieces.append((key, {'key': key, 'short': trip.get('short'), 'line': trip.get('line'),
                                 'type': key.split(':')[0], 'color': trip.get('color')}, shape))
        return pieces, changes
    run_start = 0
    for i in range(1, len(stops) + 1):
        if i < len(stops) and stops[i]['short'] == stops[run_start]['short'] and i < len(stops) - 1:
            continue
        a = stops[run_start]
        end_stop = stops[min(i, len(stops) - 1)]
        pts = shape[a['shapeIdx']:end_stop['shapeIdx'] + 1]
        vtype = types.get(a['short'], trip.get('type'))
        key = _line_key({'type': vtype, 'short': a['short'], 'line': a['line']})
        if key and len(pts) >= 2:
            pieces.append((key, {'key': key, 'short': a['short'], 'line': a['line'],
                                 'type': key.split(':')[0], 'color': a['color']}, pts))
        if i < len(stops) and stops[i]['short'] != a['short']:
            b = stops[i]
            prev = b  # the stop where the vehicle departs under its new number
            to_key = _line_key({'type': types.get(b['short'], vtype), 'short': b['short'], 'line': b['line']})
            if key and to_key:
                changes.append({
                    'id': f"{a['short']}>{b['short']}@{prev['name']}",
                    'stop': prev['name'], 'lat': prev['lat'], 'lon': prev['lon'],
                    'from': a['short'], 'to': b['short'], 'fromColor': a['color'], 'toColor': b['color'],
                    'fromKey': key, 'toKey': to_key,
                })
        run_start = i
    return pieces, changes


@app.route('/api/line-shapes')
def get_line_shapes():
    _load_line_shapes()
    radar = _radar_cache.get('data') or {}
    jobs, seen = [], set()
    cutoff = time.time() - LINE_SHAPES_MAX_AGE
    for v in radar.get('vehicles') or []:
        key = _line_key(v)
        if not key or not v.get('id'):
            continue
        direction = (v.get('direction') or '').strip() or '?'
        entry = _line_shapes['lines'].get(key)
        have = entry['shapes'].get(direction) if entry else None
        soon = time.time() - 2400 if have and usualway.depot_end(key, have.get('pts')) is not None else 0
        if have and have.get('ts', 0) > max(cutoff, _shape_min_ts.get(key, 0), soon):
            continue
        if not have and entry and len([d for d in entry['shapes'] if '|' not in d]) >= 4:
            continue
        if (key, direction) in seen:
            continue
        seen.add((key, direction))
        jobs.append((key, direction, v['id'], {
            'key': key, 'short': v.get('short'), 'line': v.get('line'),
            'type': 'tram' if key.startswith('tram:') else 'bus', 'color': v.get('color'),
        }))
    jobs.sort(key=lambda j: 0 if j[0].startswith('tram:') else 1)   # trams first: no road router needed, quick
    if jobs and not _line_shapes_worker['running']:
        _line_shapes_worker['running'] = True
        threading.Thread(target=_line_shapes_job, args=(jobs[:40],), daemon=True).start()

    with _line_shapes_lock:
        entries = list(_line_shapes['lines'].values())
    trams = [e for e in entries if e.get('type') == 'tram']
    all_sig = '|'.join(sorted(f"{e.get('key')}:{len(e['shapes'])}" for e in trams))
    for e in trams:                                # trams: close the turning loops at the ends
        if not ROUTESNAP_ON:
            break
        sig = all_sig + '#' + '|'.join(f"{len(s['pts'])}:{s['pts'][0]}:{s['pts'][-1]}" for s in e['shapes'].values() if s.get('pts'))
        if e.get('_loopSig') != sig:
            others = [s['pts'] for o in trams if o is not e for s in o['shapes'].values() if s.get('pts')]
            try:
                e['_loops'] = routesnap.turn_loops([s['pts'] for s in e['shapes'].values()], _snap_network(), others)
            except Exception as ex:
                print(f"[WARN] Wendeschleifen {e.get('key')}: {ex}")
                e['_loops'] = []
            e['_loopSig'] = sig
    with _line_shapes_lock:
        out = [{
            'key': e['key'], 'short': e.get('short'), 'line': e.get('line'), 'type': e.get('type'),
            'color': e.get('color'), 'shapes': usualway.usual(e['key'], [s['pts'] for s in e['shapes'].values() if s.get('pts')]) + (e.get('_loops') or []),
            'changes': [{k: v for k, v in c.items() if k != 'ts'} for c in (e.get('changes') or {}).values()],
            'stops': [[n, ll[0], ll[1]] for n, ll in (e.get('stops') or {}).items()],
        } for e in _line_shapes['lines'].values()]
    return jsonify({'lines': out, 'pending': len(jobs), 'building': _line_shapes_worker['running']})


_netimg_cache = {}


@app.route('/api/liniennetz.png')
def liniennetz_png():
    """Das Liniennetz als Bild, ohne Fahrzeuge. ?nur=bus|tram, ?dunkel=1"""
    import netimage
    kind = (request.args.get('nur') or 'all').lower()
    kind = {'bus': 'bus', 'busse': 'bus', 'tram': 'tram', 'strassenbahn': 'tram', 'straßenbahn': 'tram'}.get(kind, 'all')
    dark = request.args.get('dunkel') in ('1', 'true', 'ja')
    key = (kind, dark)
    hit = _netimg_cache.get(key)
    if hit and time.time() - hit[0] < 600:
        png = hit[1]
    else:
        lines = (get_line_shapes().get_json() or {}).get('lines') or []
        try:
            png = netimage.render(lines, kind=kind, dark=dark)
        except Exception as ex:
            print(f"[WARN] Liniennetz-Bild: {ex}")
            return jsonify({'error': 'Bild konnte nicht erstellt werden'}), 500
        if lines:
            _netimg_cache[key] = (time.time(), png)
    resp = app.response_class(png, mimetype='image/png')
    resp.headers['Cache-Control'] = 'public, max-age=300'
    resp.headers['Content-Disposition'] = f'inline; filename="liniennetz-magdeburg{"-" + kind if kind != "all" else ""}.png"'
    return resp


# ===================================================================
#  WEB PUSH  (real push notifications, also when the app is closed)
#  - VAPID (RFC 8292) + aes128gcm payload encryption (RFC 8291)
#  - implemented with `cryptography` only, no extra push library needed
# ===================================================================
import base64
import uuid
from urllib.parse import urlparse

try:
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature  # noqa: F401
    import webpush as _webpush
    PUSH_AVAILABLE = True
except Exception as _push_ex:  # pragma: no cover
    print(f"[WARN] Push deaktiviert (cryptography fehlt): {_push_ex}")
    PUSH_AVAILABLE = False

PUSH_SUBS_FILE = os.path.join(CACHE_DIR, 'push_subscriptions.json')
PUSH_STATE_FILE = os.path.join(CACHE_DIR, 'push_state.json')
VAPID_FILE = os.path.join(CACHE_DIR, 'vapid.json')
VAPID_SUBJECT = os.environ.get('VAPID_SUBJECT', 'https://mvb-app.onrender.com')
_push_lock = threading.RLock()

# ---- Optional durable storage (Upstash Redis REST, free tier) --------------------------------
# Render's free disk is wiped on every restart. If UPSTASH_REDIS_REST_URL / _TOKEN are set,
# push subscriptions, reminders, push state, VAPID keys and the network cache survive restarts.
KV_URL = os.environ.get('UPSTASH_REDIS_REST_URL', '').rstrip('/')
KV_TOKEN = os.environ.get('UPSTASH_REDIS_REST_TOKEN', '')
KV_PREFIX = 'mvb:'


def _kv_enabled():
    return bool(KV_URL and KV_TOKEN)


def _kv_get(name):
    if not _kv_enabled():
        return None
    try:
        r = requests.get(f"{KV_URL}/get/{KV_PREFIX}{name}", headers={'Authorization': f'Bearer {KV_TOKEN}'}, timeout=8)
        if r.ok:
            val = (r.json() or {}).get('result')
            return json.loads(val) if val else None
        print(f"[WARN] KV get {name}: HTTP {r.status_code}")
    except Exception as ex:
        print(f"[WARN] KV get {name}: {ex}")
    return None


def _kv_set(name, data, background=True):
    if not _kv_enabled():
        return

    def _do():
        try:
            r = requests.post(f"{KV_URL}/set/{KV_PREFIX}{name}", data=json.dumps(data, ensure_ascii=False).encode('utf-8'),
                              headers={'Authorization': f'Bearer {KV_TOKEN}'}, timeout=10)
            if not r.ok:
                print(f"[WARN] KV set {name}: HTTP {r.status_code} {r.text[:120]}")
        except Exception as ex:
            print(f"[WARN] KV set {name}: {ex}")
    if background:
        threading.Thread(target=_do, daemon=True).start()
    else:
        _do()


_KV_NAMES = {}  # file path -> kv name (filled below)

_push = {'subs': None, 'state': None, 'vapid': None, 'watcher': False, 'last_tick': 0, 'last_disr': 0}


def _b64u(data):
    return _webpush.b64u(data)


def _b64u_dec(text):
    return _webpush.b64u_dec(text)


def _vapid():
    """VAPID key pair: from env (VAPID_PRIVATE_KEY / VAPID_PUBLIC_KEY) or generated once into cache/vapid.json."""
    if _push['vapid']:
        return _push['vapid']
    priv_b64 = os.environ.get('VAPID_PRIVATE_KEY', '').strip()
    if not priv_b64:
        priv_b64 = (_load_json_file(VAPID_FILE, {}) or {}).get('private', '')
    if priv_b64:
        priv_int = int.from_bytes(_b64u_dec(priv_b64), 'big')
        key = ec.derive_private_key(priv_int, ec.SECP256R1())
    else:
        key = ec.generate_private_key(ec.SECP256R1())
        priv_b64 = _b64u(key.private_numbers().private_value.to_bytes(32, 'big'))
        pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        _save_json_file(VAPID_FILE, {'private': priv_b64, 'public': _b64u(pub)})
        if _kv_enabled():
            _kv_set('vapid', {'private': priv_b64, 'public': _b64u(pub)}, background=False)
        print("[INFO] Neue VAPID-Schlüssel erzeugt")
    pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    _push['vapid'] = {'key': key, 'public': _b64u(pub)}
    return _push['vapid']


def _vapid_auth_header(endpoint):
    v = _vapid()
    return _webpush.vapid_header(v['key'], v['public'], endpoint, VAPID_SUBJECT)


def _push_encrypt(payload, p256dh, auth):
    """RFC 8291 aes128gcm encryption of a push message (see webpush.py)."""
    return _webpush.encrypt(payload, p256dh, auth)


# Per-device skin: only devices that have it switched on get the skinned notifications.
PUSH_SKINS = {'wings'}
_WINGS_SAYS = {
    'morning': ['Guten Morgen … leider mit Planänderung.', 'Kaffee hast du? Gut. Du wirst ihn brauchen.', 'Noch müde? Die Bahn auch, scheint\'s.'],
    'day': ['Psst … da ist was passiert.', 'Hab da was für dich …', 'Na sowas – eine neue Störung.', 'Ich hab für dich hingeschaut.'],
    'evening': ['Feierabend? Nicht ganz so schnell …', 'Bevor du heimfährst – schau mal.', 'Ich halt dir den Rücken frei. Hier:'],
    'night': ['Noch wach? Dann solltest du das wissen.', 'Im Dunkeln sehe ich alles. Auch das hier.', 'Die letzte Bahn wartet nicht auf dich – lies schnell.'],
    'critical': ['Oh oh … das wird ungemütlich.', 'Achtung – das ist ernst.', 'Plan B, jetzt sofort.'],
    'cancel': ['Die fällt aus. Ich bring dich trotzdem nach Hause.', 'Ausfall. Wir finden einen anderen Weg.'],
    'detour': ['Umweg gefällig? Hast du jetzt eh.', 'Andere Strecke, gleiches Ziel.'],
}


def _wings_say(msg):
    text = f"{msg.get('title') or ''} {msg.get('body') or ''}".lower()
    h = datetime.datetime.now(local_tz).hour
    pools = []
    if msg.get('critical') or msg.get('requireInteraction'):
        pools.append('critical')
    if re.search(r'ausfall|fällt aus|fallen aus|entfällt', text):
        pools.append('cancel')
    if re.search(r'umleit|umgeleitet', text):
        pools.append('detour')
    pools.append('night' if h >= 22 or h < 5 else 'morning' if h < 10 else 'day' if h < 17 else 'evening')
    pool = _WINGS_SAYS[pools[0] if random.random() < 0.7 else pools[-1]]
    return random.choice(pool)


def _clean_skin(value):
    value = str(value or '').strip().lower()
    return value if value in PUSH_SKINS else ''


def _skin_message(sub, message):
    """The notification as this device should see it. Devices without a skin get it unchanged."""
    skin = _clean_skin(sub.get('skin'))
    if not skin or not isinstance(message, dict):
        return message
    msg = dict(message)
    msg['skin'] = skin
    # the normal texts travel along – the device falls back to them if it no longer has the skin on
    msg['plain'] = {'title': message.get('title'), 'body': message.get('body')}
    kind = msg.get('kind')
    if skin == 'wings':
        title = msg.get('title') or 'Magdeburg Mobil'
        if kind == 'disruption':
            msg['title'] = f"🖤 {title}"
            msg['body'] = f"{_wings_say(message)}\n{msg.get('body') or ''}".strip()
        elif kind == 'reminder':
            msg['title'] = f"🖤 {title}"
            msg['body'] = f"{msg.get('body') or ''}\nLass mich nicht warten …".strip()
        elif kind == 'test':
            msg['title'] = '🖤 Sie hat dich gehört'
            msg['body'] = 'Benachrichtigungen kommen an – ab jetzt in ihrem Stil.'
    return msg


def _send_push(sub, message, ttl=3600, urgency='high'):
    """Send one push. Returns True (sent), False (failed) or None (subscription gone)."""
    if not PUSH_AVAILABLE:
        return False
    message = _skin_message(sub, message)
    try:
        keys = sub.get('keys') or {}
        data = json.dumps(message, ensure_ascii=False).encode('utf-8')
        body = _push_encrypt(data, keys['p256dh'], keys['auth'])
        resp = requests.post(sub['endpoint'], data=body, timeout=10, headers={
            'Authorization': _vapid_auth_header(sub['endpoint']),
            'Content-Encoding': 'aes128gcm',
            'Content-Type': 'application/octet-stream',
            'TTL': str(ttl),
            'Urgency': urgency,
        })
        if resp.status_code in (404, 410):
            return None
        if resp.status_code >= 400:
            print(f"[WARN] Push {resp.status_code}: {resp.text[:160]}")
            return False
        return True
    except Exception as ex:
        print(f"[WARN] Push fehlgeschlagen: {ex}")
        return False


def _load_json_file(path, default):
    try:
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception as ex:
        print(f"[WARN] {os.path.basename(path)}: {ex}")
    # nothing on disk (fresh Render instance) -> durable storage
    name = _KV_NAMES.get(path)
    if name:
        data = _kv_get(name)
        if data is not None:
            print(f"[INFO] {name} aus dem dauerhaften Speicher geladen")
            _save_json_file(path, data, kv=False)
            return data
    return default


def _save_json_file(path, data, kv=True):
    try:
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as ex:
        print(f"[WARN] {os.path.basename(path)} nicht gespeichert: {ex}")
    name = _KV_NAMES.get(path)
    if kv and name:
        _kv_set(name, data)


_KV_NAMES.update({PUSH_SUBS_FILE: 'push_subscriptions', PUSH_STATE_FILE: 'push_state', VAPID_FILE: 'vapid'})


def _subs():
    if _push['subs'] is None:
        with _push_lock:
            if _push['subs'] is None:
                _push['subs'] = _load_json_file(PUSH_SUBS_FILE, {})
    return _push['subs']


def _push_state():
    if _push['state'] is None:
        with _push_lock:
            if _push['state'] is None:
                _push['state'] = _load_json_file(PUSH_STATE_FILE, {'seen': [], 'seeded': False})
    return _push['state']


def _sub_key(endpoint):
    return hashlib.sha1(str(endpoint).encode()).hexdigest()[:16]


def _drop_sub(key):
    with _push_lock:
        if _subs().pop(key, None) is not None:
            _save_json_file(PUSH_SUBS_FILE, _subs())


def _in_quiet_hours(prefs):
    q = prefs.get('quiet')
    if not q:
        return False
    try:
        start, end = int(q[0]), int(q[1])
    except Exception:
        return False
    h = datetime.datetime.now(local_tz).hour
    return (start <= h or h < end) if start > end else (start <= h < end)


def _disruption_lines(d):
    nums = set()
    for l in d.get('lines') or []:
        m = re.search(r'\d+', str(l))
        if m:
            nums.add(m.group(0))
    text = f"{d.get('title', '')} {d.get('desc', '')}"
    for m in re.finditer(r'(?:Linie|Linien|Str\.?|Bus|Tram|SEV)\s*((?:\d{1,3}(?:\s*(?:,|und|/|&)\s*)?)+)', text, re.I):
        nums.update(re.findall(r'\d{1,3}', m.group(1)))
    return nums


def _check_disruptions_for_push():
    """Detect new Verkehrsmelder entries and notify matching subscribers."""
    try:
        with app.test_request_context('/api/disruptions'):
            resp = get_disruptions()
        if isinstance(resp, tuple):
            return 0
        items = resp.get_json() or []
    except Exception as ex:
        print(f"[WARN] Push-Störungscheck: {ex}")
        return 0
    if not isinstance(items, list):
        return 0
    state = _push_state()
    old_seen = list(state.get('seen') or [])
    seen = set(old_seen)
    current = [d for d in items if d.get('id')]
    new = [d for d in current if d['id'] not in seen]
    cur_ids = [d['id'] for d in current]
    state['seen'] = (cur_ids + [i for i in old_seen if i not in set(cur_ids)])[:400]
    if not state.get('seeded'):
        # first run: remember what already exists, don't spam
        state['seeded'] = True
        _save_json_file(PUSH_STATE_FILE, state)
        return 0
    if new:
        _save_json_file(PUSH_STATE_FILE, state)
    sent = 0
    for d in new:
        lines = _disruption_lines(d)
        crit = bool(d.get('critical'))
        title = ('🚨 ' if crit else '⚠️ ') + (d.get('title') or 'Neue Meldung')
        body = re.sub(r'\s+', ' ', d.get('desc') or '').strip()
        if len(body) > 170:
            body = body[:167].rsplit(' ', 1)[0] + '…'
        msg = {'title': title, 'body': body or 'Details im Verkehrsmelder', 'tag': f"disr-{d['id']}",
               'url': '/?tab=alerts', 'kind': 'disruption', 'lines': sorted(lines)}
        for key, sub in list(_subs().items()):
            prefs = sub.get('prefs') or {}
            if not prefs.get('disruptions', True):
                continue
            if prefs.get('criticalOnly') and not crit:
                continue
            want = {str(x) for x in prefs.get('lines') or []}
            if want and lines and not (want & lines):
                continue
            if want and not lines and prefs.get('strictLines'):
                continue
            if _in_quiet_hours(prefs) and not crit:
                continue
            ok = _send_push(sub, msg)
            if ok is None:
                _drop_sub(key)
            elif ok:
                sent += 1
    return sent


def _hhmm_to_epoch(hhmm, ref_epoch):
    """Turn 'HH:MM' into an epoch close to ref_epoch (handles midnight)."""
    try:
        h, m = [int(x) for x in hhmm.split(':')[:2]]
    except Exception:
        return None
    ref = datetime.datetime.fromtimestamp(ref_epoch, local_tz)
    best = None
    for day in (-1, 0, 1):
        cand = (ref + datetime.timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
        if best is None or abs((cand - ref).total_seconds()) < abs((best - ref).total_seconds()):
            best = cand
    return best.timestamp()


def _norm_station(name):
    return re.sub(r'[^a-z0-9äöüß]', '', re.sub(r'^magdeburg,\s*', '', (name or '').lower()))


def _check_reminders():
    """Send departure reminders ('Abfahrts-Wecker') that are due."""
    now = time.time()
    sent = 0
    done = {}  # sub key -> set(reminder ids) to remove
    for key, sub in list(_subs().items()):
        for r in list(sub.get('reminders') or []):
            planned = r.get('planned', 0) / 1000.0
            if now > planned + 30 * 60:
                done.setdefault(key, set()).add(r.get('id'))
                continue  # long gone
            if now < planned - (r.get('lead', 5) + 25) * 60:
                continue  # far in the future, no need to ask HAFAS yet
            depart = planned + 60 * (r.get('delay') or 0)
            cancelled = False
            try:
                trip = _fetch_trip(r['jid'])
                target = _norm_station(r.get('station'))
                for st in trip.get('stops') or []:
                    n = _norm_station(st.get('name'))
                    if n == target or (target and (target in n or n in target)):
                        ep = _hhmm_to_epoch(st.get('rt') or st.get('time'), planned)
                        if ep:
                            depart = ep
                        cancelled = bool(st.get('cancelled'))
                        break
            except Exception:
                pass
            mins = int(round((depart - now) / 60))
            delay = int(round((depart - planned) / 60))
            if not (cancelled or mins <= r.get('lead', 5)):
                continue
            line = r.get('line') or 'Deine Linie'
            where = f"Richtung {r.get('direction', '')} ab {r.get('station', '')}"
            if cancelled:
                title, body = f"❌ {line} fällt aus", f"Die Fahrt {where} fällt aus."
            else:
                title = f"🚋 {line} fährt jetzt!" if mins <= 0 else f"⏰ {line} fährt in {mins} Min."
                body = where + (f" · +{delay} Min. Verspätung" if delay > 0 else
                                f" · {abs(delay)} Min. zu früh!" if delay < 0 else " · pünktlich")
            ok = _send_push(sub, {'title': title, 'body': body, 'tag': f"rem-{r.get('id')}", 'url': '/?tab=departures',
                                  'kind': 'reminder', 'requireInteraction': True}, ttl=600)
            if ok is None:
                _drop_sub(key)
                break
            done.setdefault(key, set()).add(r.get('id'))
            sent += 1 if ok else 0
    if done:
        with _push_lock:
            for key, ids in done.items():
                sub = _subs().get(key)
                if sub:
                    sub['reminders'] = [r for r in sub.get('reminders') or [] if r.get('id') not in ids]
            _save_json_file(PUSH_SUBS_FILE, _subs())
    return sent


def _push_tick(force=False):
    now = time.time()
    if not force and now - _push['last_tick'] < 25:
        return {}
    _push['last_tick'] = now
    out = {'reminders': 0, 'disruptions': 0}
    if not _subs():
        return out
    try:
        out['reminders'] = _check_reminders()
    except Exception as ex:
        print(f"[WARN] Erinnerungen: {ex}")
    try:
        out['pins'] = _check_pins()
    except Exception as ex:
        print(f"[WARN] Angepinnte Fahrten: {ex}")
    if force or now - _push['last_disr'] > 150:
        _push['last_disr'] = now
        try:
            out['disruptions'] = _check_disruptions_for_push()
        except Exception as ex:
            print(f"[WARN] Störungs-Push: {ex}")
    return out


def _push_watcher():
    while True:
        try:
            _push_tick()
        except Exception as ex:
            print(f"[WARN] Push-Watcher: {ex}")
        time.sleep(30)


def _ensure_push_watcher():
    if PUSH_AVAILABLE and not _push['watcher']:
        with _push_lock:
            if not _push['watcher']:
                _push['watcher'] = True
                threading.Thread(target=_push_watcher, daemon=True, name='push-watcher').start()


@app.before_request
def _start_background_workers():
    _ensure_push_watcher()


def _clean_prefs(p):
    p = p or {}
    lines = []
    for l in p.get('lines') or []:
        m = re.search(r'\d{1,3}', str(l))
        if m and m.group(0) not in lines:
            lines.append(m.group(0))
    quiet = p.get('quiet')
    if quiet and isinstance(quiet, (list, tuple)) and len(quiet) == 2:
        quiet = [int(quiet[0]) % 24, int(quiet[1]) % 24]
    else:
        quiet = None
    return {'disruptions': bool(p.get('disruptions', True)), 'criticalOnly': bool(p.get('criticalOnly', False)),
            'lines': lines[:30], 'quiet': quiet}


def _clean_reminder(r):
    try:
        return {'id': str(r.get('id') or uuid.uuid4().hex[:10])[:20], 'jid': str(r['jid'])[:300],
                'line': str(r.get('line', ''))[:20], 'direction': str(r.get('direction', ''))[:80],
                'station': str(r.get('station', ''))[:80], 'planned': int(r.get('planned') or 0),
                'lead': max(1, min(30, int(r.get('lead', 5)))), 'delay': int(r.get('delay') or 0)}
    except (TypeError, ValueError, KeyError):
        return None


@app.route('/api/push/key')
def push_key():
    if not PUSH_AVAILABLE:
        return jsonify({'enabled': False}), 503
    return jsonify({'enabled': True, 'publicKey': _vapid()['public']})


@app.route('/api/push/subscribe', methods=['POST'])
def push_subscribe():
    if not PUSH_AVAILABLE:
        return jsonify({'error': 'Push nicht verfügbar'}), 503
    data = request.get_json(silent=True) or {}
    sub = data.get('subscription') or {}
    if not isinstance(sub, dict) or not str(sub.get('endpoint', '')).startswith('https://') \
            or len(str(sub.get('endpoint'))) > 1000 or not isinstance(sub.get('keys'), dict) \
            or not sub['keys'].get('p256dh') or not sub['keys'].get('auth'):
        return jsonify({'error': 'Ungültiges Abo'}), 400
    key = _sub_key(sub['endpoint'])
    with _push_lock:
        if key not in _subs() and len(_subs()) >= 500:
            return jsonify({'error': 'Zu viele Geräte registriert'}), 503
        entry = _subs().get(key) or {'created': int(time.time()), 'reminders': []}
        entry.update({'endpoint': sub['endpoint'],
                      'keys': {'p256dh': str(sub['keys']['p256dh'])[:200], 'auth': str(sub['keys']['auth'])[:100]}, 'prefs': _clean_prefs(data.get('prefs')),
                      'seen': int(time.time()), 'ua': (request.headers.get('User-Agent') or '')[:120]})
        if 'skin' in data:
            if _clean_skin(data.get('skin')):
                entry['skin'] = _clean_skin(data.get('skin'))
            else:
                entry.pop('skin', None)
        # reminders the device still knows about (e.g. after a server restart)
        if data.get('reminders') and not entry.get('reminders'):
            entry['reminders'] = [_clean_reminder(r) for r in data['reminders'][:20]
                                  if isinstance(r, dict) and r.get('jid')]
            entry['reminders'] = [r for r in entry['reminders'] if r]
        # pinned trip the device still knows about
        if data.get('pin') and not entry.get('pin'):
            p = _pin.clean(data['pin'])
            if p and p['planned'] / 1000 > time.time() - _pin.MAX_AGE:
                entry['pin'] = p
        _subs()[key] = entry
        _save_json_file(PUSH_SUBS_FILE, _subs())
    pin_public = {k: entry['pin'][k] for k in ('id', 'jid', 'line', 'direction', 'color', 'board', 'exit', 'planned')} \
        if entry.get('pin') else None
    return jsonify({'ok': True, 'reminders': entry.get('reminders', []), 'pin': pin_public})


@app.route('/api/push/skin', methods=['POST'])
def push_skin():
    """The device switched its design: skinned notifications only while the skin is on."""
    data = request.get_json(silent=True) or {}
    key = _sub_key(data.get('endpoint', ''))
    with _push_lock:
        sub = _subs().get(key)
        if not sub:
            return jsonify({'error': 'Gerät nicht registriert'}), 404
        skin = _clean_skin(data.get('skin'))
        if skin:
            sub['skin'] = skin
        else:
            sub.pop('skin', None)
        _save_json_file(PUSH_SUBS_FILE, _subs())
    return jsonify({'ok': True, 'skin': skin or None})


@app.route('/api/push/unsubscribe', methods=['POST'])
def push_unsubscribe():
    data = request.get_json(silent=True) or {}
    if data.get('endpoint'):
        _drop_sub(_sub_key(data['endpoint']))
    return jsonify({'ok': True})


@app.route('/api/push/test', methods=['POST'])
def push_test():
    data = request.get_json(silent=True) or {}
    sub = _subs().get(_sub_key(data.get('endpoint', '')))
    if not sub:
        return jsonify({'error': 'Gerät nicht registriert – bitte Push neu aktivieren'}), 404
    ok = _send_push(sub, {'title': '🔔 Test erfolgreich!', 'body': 'Push-Benachrichtigungen kommen an – auch wenn die App geschlossen ist. 💥',
                          'tag': 'test', 'url': '/?tab=alerts', 'kind': 'test'}, ttl=300)
    if ok is None:
        _drop_sub(_sub_key(data.get('endpoint', '')))
        return jsonify({'error': 'Abo abgelaufen – bitte Push neu aktivieren'}), 410
    return jsonify({'ok': bool(ok)}), (200 if ok else 502)


@app.route('/api/push/remind', methods=['POST'])
def push_remind():
    data = request.get_json(silent=True) or {}
    key = _sub_key(data.get('endpoint', ''))
    with _push_lock:
        sub = _subs().get(key)
        if not sub:
            return jsonify({'error': 'Gerät nicht registriert'}), 404
        rems = sub.setdefault('reminders', [])
        if data.get('cancel'):
            sub['reminders'] = [r for r in rems if r.get('id') != data['cancel']]
            _save_json_file(PUSH_SUBS_FILE, _subs())
            return jsonify({'ok': True, 'reminders': sub['reminders']})
        if not data.get('jid') or not data.get('planned'):
            return jsonify({'error': 'Fahrt fehlt'}), 400
        rem = _clean_reminder(data)
        if not rem:
            return jsonify({'error': 'Ungültige Fahrt'}), 400
        sub['reminders'] = [r for r in rems if r.get('id') != rem['id']][-19:] + [rem]
        _save_json_file(PUSH_SUBS_FILE, _subs())
    _ensure_push_watcher()
    return jsonify({'ok': True, 'reminder': rem, 'reminders': sub['reminders']})


# ---------------------------------------------------------------------------
# Fahrt anpinnen: live notification for one trip per device (logic in pin.py)
# ---------------------------------------------------------------------------
import pin as _pin

PUBLIC_URL = (os.environ.get('PUBLIC_URL') or (VAPID_SUBJECT if VAPID_SUBJECT.startswith('https://') else '')).rstrip('/')


_pin_cards = {}          # card id -> (ts, view) – what the notification image shows
_PIN_CARD_TTL = 3 * 3600


def _pin_media(v, skin=''):
    """(image url, icon url) for the notification – or (None, None) without Pillow/public url."""
    if not PUBLIC_URL:
        return None, None
    try:
        import PIL  # noqa: F401  (no Pillow -> text only)
    except Exception:
        return None, None
    key, keep = _pin.card_key(v)
    now = time.time()
    _pin_cards[key] = (now, keep)
    if len(_pin_cards) > 600:
        for k in [k for k, (t, _) in _pin_cards.items() if now - t > _PIN_CARD_TTL] or sorted(_pin_cards, key=lambda k: _pin_cards[k][0])[:100]:
            _pin_cards.pop(k, None)
    color = (v.get('color') or '#018e4a').lstrip('#')
    from urllib.parse import quote
    sk = f"?s={skin}" if _clean_skin(skin) else ''
    return (f"{PUBLIC_URL}/api/pin/card/{key}.png{sk}",
            f"{PUBLIC_URL}/api/pin/icon.png?l={quote(v.get('line') or '')}&c={color}")


def _pin_formation(p, v):
    """Wagenreihung for the notification: boarding station before departure, exit station after."""
    if not p.get('trainCat') or not p.get('trainNum') or p['trainCat'] not in formation.TRAIN_CATS:
        return None
    order = [('board', p.get('boardEva'), v['board']), ('exit', p.get('exitEva'), v['exit'])]
    if v['phase'] != 'before':
        order.reverse()
    for where, eva, stop in order:
        if not eva or not stop.get('plannedEpoch'):
            continue
        when = datetime.datetime.fromtimestamp(stop['plannedEpoch'], local_tz).replace(tzinfo=None, second=0, microsecond=0)
        try:
            raw = formation.fetch(eva, p['trainCat'], p['trainNum'], when)
        except formation.Blocked:
            if _formation_api._agent_online():          # the helper at home fetches it, next update shows it
                _formation_api._fm_enqueue(formation.cache_key(eva, p['trainCat'], p['trainNum'], when),
                                           formation.params_for(eva, p['trainCat'], p['trainNum'], when))
            raw = None
        except Exception as ex:
            print(f"[WARN] Pin-Wagenreihung: {ex}")
            raw = None
        fm = _pin.compact_formation(formation.normalize(raw) if raw else None, where, stop['name'])
        if fm:
            return fm
    return None


def _pin_view(p, now=None):
    try:
        trip = _fetch_trip(p['jid'])
    except Exception as ex:
        print(f"[WARN] Pin-Fahrt nicht geladen: {ex}")
        return None
    v = _pin.view(p, trip, now or time.time())
    if v and v['phase'] != 'done':
        try:
            v['formation'] = _pin_formation(p, v)
        except Exception as ex:
            print(f"[WARN] Pin-Wagenreihung: {ex}")
    return v


def _pin_push(key, sub, p, now):
    """Send the update for one pinned trip if due. Returns 'sent', 'ended', 'gone' or None."""
    v = _pin_view(p, now)
    if v is None:
        if now > p['planned'] / 1000 + _pin.MAX_AGE:
            return 'ended'
        return None
    if v['phase'] == 'done':
        _send_push(sub, _pin.end_message(p, v), ttl=900, urgency='normal')
        return 'ended'
    send, alert = _pin.decide(p, v, now)
    if not send:
        return None
    image, icon = _pin_media(v, sub.get('skin'))
    msg = _pin.message(p, v, alert, image_url=image, icon_url=icon)
    ok = _send_push(sub, msg, ttl=300, urgency='high' if alert else 'normal')
    if ok is None:
        return 'gone'
    return 'sent'


def _check_pins():
    now = time.time()
    sent, changed, drop = 0, False, []
    for key, sub in list(_subs().items()):
        p = sub.get('pin')
        if not p:
            continue
        if now < p['planned'] / 1000 - 3 * 3600:       # far in the future: wait
            continue
        before = json.dumps(p.get('st'), sort_keys=True)
        res = _pin_push(key, sub, p, now)
        if res == 'gone':
            drop.append(key)
        elif res == 'ended':
            sub.pop('pin', None)
            changed = True
        elif res == 'sent':
            sent += 1
        if json.dumps(p.get('st'), sort_keys=True) != before:
            changed = True
    for key in drop:
        _drop_sub(key)
    if changed:
        with _push_lock:
            _save_json_file(PUSH_SUBS_FILE, _subs())
    return sent


@app.route('/api/push/pin', methods=['POST'])
def push_pin():
    """Pin a trip ({endpoint, pin}), unpin ({endpoint, cancel: true}) or read it ({endpoint, view: true})."""
    data = request.get_json(silent=True) or {}
    key = _sub_key(data.get('endpoint', ''))
    sub = _subs().get(key)
    if not sub:
        return jsonify({'error': 'Gerät nicht registriert'}), 404
    if data.get('cancel'):
        with _push_lock:
            had = sub.pop('pin', None)
            _save_json_file(PUSH_SUBS_FILE, _subs())
        if had and data.get('notify', True):
            _send_push(sub, {'kind': 'pin-end', 'tag': 'pin', 'silent': True, 'title': 'Fahrt gelöst',
                             'body': f"{had.get('line', '')} ist nicht mehr angepinnt.", 'url': '/?tab=home'},
                       ttl=120, urgency='normal')
        return jsonify({'ok': True, 'pin': None})
    if data.get('view'):
        p = sub.get('pin')
        if not p:
            return jsonify({'pin': None})
        v = _pin_view(p)
        public = {k: p[k] for k in ('id', 'jid', 'line', 'direction', 'color', 'board', 'exit', 'planned')}
        return jsonify({'pin': public, 'view': v})
    p = _pin.clean(data.get('pin'))
    if not p:
        return jsonify({'error': 'Ungültige Fahrt'}), 400
    if p['planned'] / 1000 < time.time() - _pin.MAX_AGE:
        return jsonify({'error': 'Die Fahrt ist schon vorbei'}), 400
    now = time.time()
    v = _pin_view(p, now)
    if v is None:
        return jsonify({'error': 'Ausstieg nicht im Fahrtverlauf gefunden'}), 400
    if v['phase'] == 'done':
        return jsonify({'error': 'Die Fahrt ist schon angekommen'}), 400
    with _push_lock:
        sub['pin'] = p
        _save_json_file(PUSH_SUBS_FILE, _subs())
    try:
        _pin.decide(p, v, now)
        image, icon = _pin_media(v, sub.get('skin'))
        _send_push(sub, _pin.message(p, v, False, image_url=image, icon_url=icon), ttl=300, urgency='normal')
        with _push_lock:
            _save_json_file(PUSH_SUBS_FILE, _subs())
    except Exception as ex:
        print(f"[WARN] Pin-Push: {ex}")
    _ensure_push_watcher()
    public = {k: p[k] for k in ('id', 'jid', 'line', 'direction', 'color', 'board', 'exit', 'planned')}
    return jsonify({'ok': True, 'pin': public, 'view': v})


@app.route('/api/pin/card/<key>.png')
def pin_card_png(key):
    hit = _pin_cards.get(key) if re.fullmatch(r'[0-9a-f]{20}', key or '') else None
    if not hit:
        return jsonify({'error': 'nicht (mehr) vorhanden'}), 404
    try:
        png = _pin.card_png(hit[1], theme=_clean_skin(request.args.get('s')))
    except Exception as ex:
        print(f"[WARN] Pin-Bild: {ex}")
        return jsonify({'error': 'kein Bild'}), 500
    resp = app.response_class(png, mimetype='image/png')
    resp.headers['Cache-Control'] = 'public, max-age=86400, immutable'
    return resp


@app.route('/api/pin/icon.png')
def pin_icon_png():
    line = (request.args.get('l') or '')[:12]
    color = '#' + (request.args.get('c') or '018e4a')[:6]
    if not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
        color = '#018e4a'
    try:
        png = _pin.icon_png(line, color)
    except Exception as ex:
        print(f"[WARN] Pin-Icon: {ex}")
        return jsonify({'error': 'kein Bild'}), 500
    resp = app.response_class(png, mimetype='image/png')
    resp.headers['Cache-Control'] = 'public, max-age=604800'
    return resp


_BOOT_TS = time.time()
_tick_log = []   # recent keep-alive pings: (ts, user agent)


@app.route('/api/push/tick')
def push_tick_route():
    """Can be pinged by an external cron job (keeps a free Render instance awake)."""
    now_ts = time.time()
    _tick_log.append((now_ts, (request.headers.get('User-Agent') or '')[:60]))
    del _tick_log[:-30]
    _ensure_push_watcher()
    res = _push_tick(force=request.args.get('force') == '1')
    gaps = [round((b[0] - a[0]) / 60, 1) for a, b in zip(_tick_log, _tick_log[1:])]
    return jsonify({
        'ok': True, 'subscribers': len(_subs()),
        'storage': 'upstash' if _kv_enabled() else 'temporär',
        # diagnostics: how long this instance has been up and how regular the pings are
        'uptimeMin': round((now_ts - _BOOT_TS) / 60, 1),
        'ticksSinceBoot': len(_tick_log),
        'tickGapsMin': gaps[-10:],
        'lastAgents': sorted({a for _, a in _tick_log[-10:]}),
        **(res or {})})


# ===========================================================================
#  FAHRPLAN v2 – bundesweite Daten (bahn.de) + neue Verbindungssuche
# ===========================================================================
import dbweb
import transitous
import formation


# ---- Wagenreihung -----------------------------------------------------------
_TRAIN_TYPES = ('regional', 'express', 'sbahn')


def _train_fields(line_type, line_name, cat=None, num=None, occ=None):
    """Extra fields for trains only: category + number (Wagenreihung) and expected occupancy."""
    try:
        return _train_fields_inner(line_type, line_name, cat, num, occ)
    except Exception:
        return {}


def _train_fields_inner(line_type, line_name, cat, num, occ):
    if line_type not in _TRAIN_TYPES:
        return {}
    if not cat or not num:
        c2, n2 = formation.ident_from_text(line_name)
        cat, num = cat or c2, num or n2
    cat = (cat or '').strip().upper() or None
    num = str(num or '').strip()
    out = {}
    if cat in formation.TRAIN_CATS and num.isdigit():
        out['trainCat'], out['trainNum'] = cat, num
    if occ:
        out['occupancy'] = occ
    return out


def _leg_train_fields(line_type, line_name, cat=None, num=None, from_id=None, occ=None):
    """Connection legs: like _train_fields plus the EVA number of the boarding station."""
    try:
        out = _train_fields(line_type, line_name, cat, num, occ)
        eva = formation.eva_from_station_id(from_id) if out.get('trainNum') else None
        if not eva:
            out.pop('trainCat', None)
            out.pop('trainNum', None)
        else:
            out['fromEva'] = eva
        return out
    except Exception:
        return {}


def _db_occupancy(e):
    occ = {}
    for a in e.get('auslastungsmeldungen') or []:
        k = {'KLASSE_1': '1', 'KLASSE_2': '2'}.get(a.get('klasse'))
        try:
            if k and a.get('stufe'):
                occ[k] = int(a['stufe'])
        except (TypeError, ValueError):
            pass
    return occ or None


def _tr_ident(s):
    try:
        return _tr_ident_inner(s)
    except Exception:
        return None, None


def _tr_ident_inner(s):
    cat, num = formation.ident_from_text(s.get('routeShortName'), s.get('displayName'), transitous.label(s))
    tsn = str(s.get('tripShortName') or '').strip()
    if not num and tsn.isdigit():
        num = tsn
    return cat, num


# ---- Wagenreihung: HTTP-Routen + Helfer daheim, siehe formation_api.py ----
import formation_api as _formation_api
app.register_blueprint(_formation_api.bp)
from concurrent.futures import ThreadPoolExecutor as _V2Pool, TimeoutError as _V2Timeout

_v2_pool = _V2Pool(max_workers=6)
DB_PREFIX = 'db|'          # journey ids from bahn.de carry this prefix in the app

GENERIC_PRODUCT_COLORS = {
    'tram': '#c4372c', 'bus': '#8e3f8d', 'ubahn': '#1c63b7', 'sbahn': '#008d4f',
    'regional': '#a3242c', 'express': '#ec0016', 'ferry': '#0f7fa8',
}
LIGHT_COLORS = {'#F5D300', '#F0A500', '#7FC600', '#E1C700', '#EE9A00', '#73C000'}


def _is_magdeburg(*names):
    return any('magdeburg' in (n or '').lower() for n in names)


# Full operator names (HAFAS opL / bahn.de BEFÖRDERER / GTFS agency) -> what the app shows
_OPERATOR_SHORT = [
    ('magdeburger verkehrsbetriebe', 'MVB'), ('mvb', 'MVB'),
    ('jerichower land', 'NJL'), ('njl', 'NJL'),
    ('börde', 'BördeBus'), ('boerde', 'BördeBus'),
    ('salzland', 'KVG Salzland'),
    ('harzer schmalspur', 'HSB'),
    ('ostdeutsche eisenbahn', 'ODEG'), ('odeg', 'ODEG'),
    ('abellio', 'Abellio'), ('transdev', 'Transdev'), ('erixx', 'erixx'), ('enno', 'enno'),
    ('hanseatische eisenbahn', 'HANSeatische Eisenbahn'), ('metronom', 'metronom'),
    ('hallesche verkehrs', 'HAVAG'), ('havag', 'HAVAG'),
    ('leipziger verkehrsbetriebe', 'LVB'), ('regionalbus leipzig', 'Regionalbus Leipzig'),
    ('personenverkehrsgesellschaft burgenlandkreis', 'PVG Burgenlandkreis'),
    ('kreisverkehrsgesellschaft', 'KVG'), ('stendalbus', 'Stendalbus'), ('altmarkkreis', 'PVGS Altmark'),
    ('flixbus', 'FlixBus'), ('flixtrain', 'FlixTrain'),
    ('db fernverkehr', 'DB Fernverkehr'), ('db regio', 'DB Regio'), ('s-bahn mitteldeutschland', 'S-Bahn Mitteldeutschland'),
    ('deutsche bahn', 'DB'),
]


def _short_operator(name):
    """'Nahverkehrsgesellschaft Jerichower Land mbH' -> 'NJL'; unknown names without the legal form."""
    n = (name or '').strip()
    if not n:
        return None
    low = n.lower()
    for key, short in _OPERATOR_SHORT:
        if key in low:
            return short
    n = re.sub(r'\s*(gmbh(\s*&\s*co\.?\s*kg)?|mbh|ag|kg|e\.\s*v\.|aör|ug)\b\.?', '', n, flags=re.I).strip(' ,-')
    return n[:40] or None


def _is_mvb_line(vtype, label, operator=None, stop_names=()):
    """Is this tram/bus run by the MVB? A known operator wins; otherwise only Magdeburg trams and
    the city's 2-digit bus lines count (regional buses like 720 or 613 are NOT MVB)."""
    if vtype not in ('tram', 'bus', 'sev'):
        return False
    short = _short_operator(operator)
    if short:
        return short == 'MVB'
    if not _is_magdeburg(*stop_names):
        return False
    if vtype == 'tram':
        return True
    digits = re.sub(r'\D', '', label or '')
    return bool(digits) and len(digits) <= 2 and not re.match(r'^\s*[A-Za-z]{2,}', label or '')


def _text_color(color):
    try:
        c = (color or '').lstrip('#')
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
        return '#111827' if (0.299 * r + 0.587 * g + 0.114 * b) > 170 else '#ffffff'
    except Exception:
        return '#ffffff'


def _style_line(vm, *stop_names):
    """App line label, type, colour and operator for a bahn.de verkehrsmittel."""
    gattung = (vm or {}).get('produktGattung') or ''
    vtype = dbweb.PRODUCT_TYPE.get(gattung, 'bus')
    label = dbweb.line_label(vm)
    operator = dbweb.operator_of(vm)
    mvb = _is_mvb_line(vtype, label, operator, stop_names)
    if mvb:
        name_for_color = ('Str ' if vtype == 'tram' else 'Bus ') + label
        color = get_line_color(name_for_color, 'MVB')
        op = 'MVB'
        if vtype == 'bus':
            try:
                if 40 <= int(re.sub(r'\D', '', label) or 0) <= 49:
                    vtype = 'sev'
            except ValueError:
                pass
    else:
        color = GENERIC_PRODUCT_COLORS.get(vtype, '#5F7D95')
        op = _short_operator(operator)
        if vtype == 'regional' and ('odeg' in (op or '').lower() or (op or '').lower().startswith('ostdeutsche eisenbahn')):
            color = '#2C6930'
    if vtype == 'tram':
        app_line = f'Str {label}'
    elif vtype in ('bus', 'sev'):
        app_line = f'Bus {label}'
    else:
        app_line = label
    return {'label': label, 'line': app_line, 'type': vtype, 'color': color,
            'textColor': _text_color(color), 'operator': op, 'mvb': mvb}


def _hm(dt):
    return dt.strftime('%H:%M') if dt else None


def _iso(dt):
    return dt.strftime('%Y-%m-%dT%H:%M:00') if dt else None


def _point(planned, realtime, name=None, platform=None, rt_platform=None, cancelled=False):
    return {
        'name': name, 'planned': _hm(planned), 'rt': _hm(realtime) if realtime else None,
        'delay': dbweb.delay_of(planned, realtime), 'iso': _iso(realtime or planned),
        'plannedIso': _iso(planned), 'platform': platform or None,
        'rtPlatform': rt_platform if rt_platform and rt_platform != platform else None,
        'cancelled': bool(cancelled),
    }




# ---------------------------------------------------------------------------
# bahn.de -> app formats
# ---------------------------------------------------------------------------
def _db_connection(v):
    sections = v.get('verbindungsAbschnitte') or []
    legs = []
    for s in sections:
        vm = s.get('verkehrsmittel') or {}
        dep_p, dep_r = dbweb.parse_dt((s.get('abfahrt') or {}).get('sollzeit')), dbweb.parse_dt((s.get('abfahrt') or {}).get('echtzeit'))
        arr_p, arr_r = dbweb.parse_dt((s.get('ankunft') or {}).get('sollzeit')), dbweb.parse_dt((s.get('ankunft') or {}).get('echtzeit'))
        halte = s.get('halte') or []
        if vm.get('typ') != 'PUBLICTRANSPORT':
            legs.append({
                'kind': 'walk', 'from': _point(dep_p, dep_r, s.get('abfahrtsOrt')),
                'to': _point(arr_p, arr_r, s.get('ankunftsOrt')),
                'durationMin': max(0, dbweb.minutes_between(dep_r or dep_p, arr_r or arr_p) or 0),
                'distance': s.get('distanz'),
            })
            continue
        st = _style_line(vm, s.get('abfahrtsOrt'), s.get('ankunftsOrt'))
        first, last = (halte[0] if halte else {}), (halte[-1] if halte else {})
        notes = dbweb.notes_of(s)
        stops = []
        for h in halte[1:-1]:
            a_p, a_r = dbweb.parse_dt((h.get('ankunft') or {}).get('sollzeit')), dbweb.parse_dt((h.get('ankunft') or {}).get('echtzeit'))
            d_p, d_r = dbweb.parse_dt((h.get('abfahrt') or {}).get('sollzeit')), dbweb.parse_dt((h.get('abfahrt') or {}).get('echtzeit'))
            stops.append({'name': _short_stop(h.get('name')), 'planned': _hm(d_p or a_p),
                          'rt': _hm(d_r or a_r) if (d_r or a_r) else None,
                          'delay': dbweb.delay_of(d_p or a_p, d_r or a_r),
                          'cancelled': bool(h.get('cancelled')), 'sid': _db_eva(h), 'full': h.get('name')})
        legs.append({
            'kind': 'transit', 'src': 'db',
            'journeyId': DB_PREFIX + s['journeyId'] if s.get('journeyId') else None,
            'line': st['line'], 'label': st['label'], 'type': st['type'], 'color': st['color'],
            'textColor': st['textColor'], 'operator': st['operator'], 'mvb': st['mvb'],
            'direction': vm.get('richtung') or s.get('ankunftsOrt'),
            'from': _point(dep_p, dep_r, _short_stop(s.get('abfahrtsOrt')), first.get('gleis'), first.get('ezGleis'),
                           s.get('originCancelled')),
            'to': _point(arr_p, arr_r, _short_stop(s.get('ankunftsOrt')), last.get('gleis'), last.get('ezGleis'),
                         s.get('destinationCancelled')),
            'stops': stops, 'fromId': _db_eva(first) or s.get('abfahrtsOrtExtId'), 'toId': _db_eva(last) or s.get('ankunftsOrtExtId'),
            'fromFull': s.get('abfahrtsOrt'), 'toFull': s.get('ankunftsOrt'),
            'md': _md_leg([s.get('abfahrtsOrt'), s.get('ankunftsOrt')] + [h.get('name') for h in halte[1:-1]], st['mvb']),
            'durationMin': max(0, dbweb.minutes_between(dep_r or dep_p, arr_r or arr_p) or 0),
            'notes': notes, 'attrs': dbweb.attributes_of(vm),
            'cancelled': bool(s.get('originCancelled') or s.get('destinationCancelled') or dbweb.is_cancelled_text(notes)),
            **_leg_train_fields(st['type'], st['line'], *formation.ident_from_text(vm.get('langText'), vm.get('mittelText'), vm.get('name')),
                                s.get('abfahrtsOrtExtId') or first.get('extId') or first.get('id'), _db_occupancy(s)),
        })
    price = v.get('angebotsPreis') or {}
    return _finish_connection({
        'id': v.get('tripId') or v.get('ctxRecon', '')[:40],
        'source': 'db', 'legs': legs,
        'price': ({'amount': price.get('betrag'), 'currency': price.get('waehrung') or 'EUR',
                   'partial': bool(v.get('hasTeilpreis'))} if price.get('betrag') else None),
        'durationMin': round((v.get('ezVerbindungsDauerInSeconds') or v.get('verbindungsDauerInSeconds') or 0) / 60),
    })


def _finish_connection(c):
    """Shared post-processing: drop ghost walks, build transfer items, summary fields."""
    legs = c['legs']
    # 1) ghost walks (same stop, 0 minutes) disappear
    cleaned = []
    for lg in legs:
        if lg['kind'] == 'walk':
            same = _norm_station(lg['from']['name']) == _norm_station(lg['to']['name'])
            if lg.get('durationMin', 0) <= 0 and (same or not lg.get('distance')):
                continue
        cleaned.append(lg)
    legs = cleaned
    # 2) transfers between two transit legs (walk in between becomes part of the transfer)
    out, risky, broken = [], False, False
    i = 0
    while i < len(legs):
        lg = legs[i]
        out.append(lg)
        if lg['kind'] != 'transit':
            i += 1
            continue
        j, walk = i + 1, None
        if j < len(legs) and legs[j]['kind'] == 'walk':
            walk, j = legs[j], j + 1
        if j < len(legs) and legs[j]['kind'] == 'transit':
            nxt = legs[j]
            arr = _parse_iso(lg['to']['iso'])
            dep = _parse_iso(nxt['from']['iso'])
            avail = dbweb.minutes_between(arr, dep) if (arr and dep) else None
            walk_min = walk['durationMin'] if walk else 0
            buffer = (avail - walk_min) if avail is not None else None
            p_arr, p_dep = _parse_iso(lg['to']['plannedIso']), _parse_iso(nxt['from']['plannedIso'])
            p_avail = dbweb.minutes_between(p_arr, p_dep) if (p_arr and p_dep) else None
            p_buffer = (p_avail - walk_min) if p_avail is not None else None
            in_station = (walk is None) or not walk.get('distance')
            tr = {'kind': 'transfer', 'at': nxt['from']['name'], 'fromStop': lg['to']['name'],
                  'walkMin': walk_min, 'distance': (walk or {}).get('distance') or None,
                  'inStation': in_station, 'bufferMin': buffer, 'plannedBufferMin': p_buffer,
                  # HAFAS plans tight transfers on purpose – only warn when real time made it tighter
                  'risky': buffer is not None and buffer < 2 and p_buffer is not None and buffer != p_buffer,
                  'broken': buffer is not None and buffer < 0}
            risky = risky or tr['risky']
            broken = broken or tr['broken']
            out.append(tr)
            i = j
            continue
        i += 1
    c['legs'] = out
    transit = [l for l in out if l['kind'] == 'transit']
    timed = [l for l in out if l['kind'] in ('transit', 'walk')]
    first, last = (timed[0] if timed else None), (timed[-1] if timed else None)
    c['dep'] = dict(first['from']) if first else None
    c['arr'] = dict(last['to']) if last else None
    c['transfers'] = max(0, len(transit) - 1)
    c['products'] = list(dict.fromkeys(l['type'] for l in transit))
    c['dticket'] = not any(_needs_full_fare(l) for l in transit)
    c['risky'] = risky
    c['broken'] = broken
    c['cancelled'] = any(l.get('cancelled') for l in transit)
    if first and last and not c.get('durationMin'):
        a, b = _parse_iso(first['from']['iso']), _parse_iso(last['to']['iso'])
        c['durationMin'] = dbweb.minutes_between(a, b) or 0
    md = _md_price(transit, c.get('durationMin'))
    fares = c.pop('fares', None)
    if md:
        c['price'] = md                                    # in the city: the MVB/marego ticket price
        if fares and fares.get('options'):
            md['options'] = fares['options']
    elif fares:
        c['price'] = fares                                 # what INSA says: marego / Sachsen-Anhalt-Tarif / DB long-distance
    elif c['dticket']:
        c['price'] = None                                  # regional: bahn.de has no reliable single price
    c['maxDelay'] = max([abs(l['from']['delay'] or 0) for l in transit] + [abs(l['to']['delay'] or 0) for l in transit] + [0])
    c['key'] = '|'.join(f"{l['line']}@{l['from']['plannedIso']}" for l in transit)
    return c


from journey import (  # noqa: E402,F401  – Fahrpreise + Zwischenhalte, siehe journey.py
    _parse_iso, _short_stop, MD_TARIFF, _MD_RX,
    _md_leg, _md_price, _PERIOD_RX, _CHILD_RX,
    _clean_fare_text, _fare_cents, _hafas_fares, _FULL_FARE_RX,
    _needs_full_fare, VIA_MAX, VIA_STAYS, _db_eva,
    _parse_vias, _via_keys, _via_name_match, _via_id_match,
    _conn_places, _apply_vias,
)



def _db_departure_item(e, station_name, idx):
    vm = e.get('verkehrmittel') or e.get('verkehrsmittel') or {}
    st = _style_line(vm, station_name)
    planned, realtime = dbweb.parse_dt(e.get('zeit')), dbweb.parse_dt(e.get('ezZeit'))
    delay = dbweb.delay_of(planned, realtime)
    texts = [(m.get('text') or '') for m in (e.get('meldungen') or [])]
    cancelled = bool(e.get('cancelled') or e.get('canceled')) or dbweb.is_cancelled_text(texts)
    time_str = _hm(planned) or ''
    jid = DB_PREFIX + e['journeyId'] if e.get('journeyId') else f"mock_j_{st['label']}_{time_str.replace(':', '')}_{idx}"
    today = datetime.datetime.now(local_tz).date()
    return {
        'id': jid, 'journey_id': jid, 'line': st['line'], 'raw_line': st['line'],
        'direction': (e.get('terminus') or '').replace('Magdeburg, ', ''),
        'originalDirection': None, 'isDiverted': False, 'diversion': None, 'diversionInfo': None,
        'time': time_str, 'delay': delay, 'type': st['type'], 'isSEV': st['type'] == 'sev',
        'sevInfo': 'Schienenersatzverkehr' if st['type'] == 'sev' else None,
        'day_offset': (planned.date() - today).days if planned else 0,
        'cancelled': cancelled, 'lineColor': st['color'],
        'realtimeStatus': _realtime_status(delay, cancelled),
        'estimatedTime': _hm(realtime) if (delay not in (None, 0)) else None,
        'platform': re.sub(r'^Pos\.\s*', '', e.get('ezGleis') or e.get('gleis') or ''),
        'operator': st['operator'] if not st['mvb'] else 'MVB',
        'src': 'db', 'notes': [t for t in texts if t][:2],
        **_train_fields(st['type'], st['line'], *formation.ident_from_text(
            vm.get('langText'), vm.get('mittelText'), vm.get('name')), _db_occupancy(e)),
    }


def _db_trip(jid, line_hint=None):
    """bahn.de trip -> same shape as _fetch_trip() (used by reminders and /api/trip)."""
    raw = dbweb.trip_raw(jid[len(DB_PREFIX):])
    halte = raw.get('halte') or []
    now = datetime.datetime.now(local_tz).replace(tzinfo=None)
    names = [h.get('name') for h in halte]
    stops = []
    for h in halte:
        a_p, a_r = dbweb.parse_dt((h.get('ankunft') or {}).get('sollzeit')), dbweb.parse_dt((h.get('ankunft') or {}).get('echtzeit'))
        d_p, d_r = dbweb.parse_dt((h.get('abfahrt') or {}).get('sollzeit')), dbweb.parse_dt((h.get('abfahrt') or {}).get('echtzeit'))
        p, r = d_p or a_p, d_r or a_r
        ref = (d_r or d_p) or (a_r or a_p)
        stops.append({'name': _short_stop(h.get('name')), 'time': _hm(p) or '', 'rt': _hm(r) if r else None,
                      'delay': dbweb.delay_of(p, r), 'passed': bool(ref and ref < now),
                      'arr': _hm(a_p), 'arrRt': _hm(a_r) if a_r else None, 'arrDelay': dbweb.delay_of(a_p, a_r),
                      'dep': _hm(d_p), 'depRt': _hm(d_r) if d_r else None, 'depDelay': dbweb.delay_of(d_p, d_r),
                      'platform': h.get('ezGleis') or h.get('gleis') or '',
                      'cancelled': bool(h.get('cancelled')), 'lat': None, 'lon': None,
                      'eva': formation.eva_from_station_id(h.get('extId') or h.get('id')),
                      'day_offset': (p.date() - now.date()).days if p else 0})
    zug = (raw.get('zugName') or '').strip()
    kat = ((halte[0].get('kategorie') if halte else '') or zug.split(' ')[0]).upper()
    gattung = {'STR': 'TRAM', 'BUS': 'BUS', 'U': 'UBAHN', 'S': 'SBAHN', 'ICE': 'ICE', 'IC': 'EC_IC',
               'EC': 'EC_IC', 'ECE': 'EC_IC', 'IR': 'IR', 'FAE': 'SCHIFF', 'F': 'SCHIFF'}.get(kat, 'REGIONAL')
    hint = (line_hint or '').strip()
    num = re.sub(r'^(STR|Str|Bus|BUS|Tram)\s+', '', hint or zug)
    first_vm = {'name': zug, 'linienNummer': num, 'mittelText': hint or zug, 'produktGattung': gattung,
                'zugattribute': raw.get('zugattribute') or []}
    st = _style_line(first_vm, *names)
    return {'id': jid, 'line': st['line'], 'short': st['label'], 'type': st['type'], 'color': st['color'],
            'direction': _short_stop(names[-1]) if names else '', 'stops': stops, 'shape': [],
            'cancelled': bool(raw.get('cancelled')), 'operator': st['operator'],
            'messages': [m.get('text') for m in (raw.get('priorisierteMeldungen') or []) if m.get('text')][:3]}


def _db_journey_response(jid, station_name, line_hint=None, direction_hint=None, color_hint=None):
    """bahn.de trip -> /api/journey response (same keys as the NASA path)."""
    trip = _db_trip(jid, line_hint)
    return _trip_to_journey_response(trip, station_name, line_hint, direction_hint, color_hint, 'db')


def _trip_to_journey_response(trip, station_name, line_hint, direction_hint, color_hint, source):
    stops = []
    vehicle_pos = 0
    last = len(trip['stops']) - 1
    for i, s in enumerate(trip['stops']):
        # the vehicle animation uses time + delay: departure everywhere, arrival at the terminus
        use_arr = i == last and s.get('arr')
        t = s.get('arr') if use_arr else (s.get('dep') or s['time'])
        d = s.get('arrDelay') if use_arr else (s.get('depDelay') if s.get('dep') else s.get('arrDelay'))
        stops.append({
            'name': s['name'], 'time': t, 'delay': d if d is not None else 0,
            'hasRealtime': d is not None, 'passed': s['passed'], 'platform': s['platform'],
            'cancelled': s['cancelled'], 'day_offset': s['day_offset'],
            # separate arrival/departure so the timeline shows both (and their delays)
            'arrTime': s.get('arr') if i > 0 else None, 'arrDelay': s.get('arrDelay') if i > 0 else None,
            'depTime': s.get('dep') if i < last else None, 'depDelay': s.get('depDelay') if i < last else None,
            'estimatedTime': (s.get('arrRt') if use_arr else s.get('depRt')) if (d not in (None, 0)) else None,
            'isVehicleHere': False, 'isRequestStop': False, 'requestStopNote': None,
            'eva': s.get('eva'),
        })
        if s['passed']:
            vehicle_pos = i
    if stops:
        stops[vehicle_pos]['isVehicleHere'] = True
    if any(st.get('eva') for st in stops):          # rail trip: DB numbers for the stops that lack one
        _fill_missing_eva(stops)
    total = len(stops)
    messages = [{'text': t, 'warning': True} for t in trip.get('messages') or []]
    color = trip['color'] if not color_hint else color_hint
    return {
        'line': line_hint or trip['line'], 'direction': direction_hint or trip['direction'],
        'lineColor': color, 'vehiclePosition': vehicle_pos,
        'progressPercent': int(vehicle_pos / max(total - 1, 1) * 100) if total else 0,
        'totalStops': total, 'trip_num': None, 'messages': messages, 'stops': stops,
        'type': trip['type'], 'isSEV': trip['type'] == 'sev', 'sev_info': None,
        'operator': trip.get('operator') or ('MVB' if trip['type'] in ('tram', 'bus', 'sev') and _is_magdeburg(station_name) else 'DB'),
        'source': source,
    }


def _db_departures_response(station_id):
    """Abfahrtstafel für Haltestellen außerhalb des NASA-Netzes (bahn.de)."""
    lid = dbweb.lid_from_id(station_id)
    if not lid:
        return jsonify({"error": "Ungültige Haltestelle"}), 400
    try:
        duration = max(15, min(240, int(request.args.get('duration', '60'))))
    except ValueError:
        duration = 60
    try:
        when = datetime.datetime.strptime(f"{request.args.get('date')} {request.args.get('time')}", '%Y-%m-%d %H:%M')
    except (TypeError, ValueError):
        when = datetime.datetime.now(local_tz).replace(tzinfo=None, second=0, microsecond=0)
    name = dbweb.name_from_lid(lid) or request.args.get('station_name', '')
    try:
        entries = dbweb.departures_raw(lid, when, duration)
    except Exception as ex:
        if not isinstance(ex, dbweb.DbWebBlocked):
            print(f"[WARN] bahn.de departures: {ex}")
        # fall back to the NASA board for the same stop (found by name)
        nasa_id = _nasa_id_for(None, name)
        if nasa_id:
            from flask import redirect as _redirect
            from urllib.parse import urlencode as _urlencode
            args = {k: v for k, v in request.args.items() if k != 'station_id'}
            args['station_id'] = nasa_id
            return _redirect('/api/departures?' + _urlencode(args), code=307)
        return jsonify({"error": "Abfahrten gerade nicht erreichbar"}), 502
    items = [_db_departure_item(e, name, i) for i, e in enumerate(entries)]
    items.sort(key=lambda d: (d['day_offset'], d['time']))
    return jsonify(items)


_nasa_station_cache = {}


def _nasa_station_for(name):
    """NASA station id for a stop name (cached)."""
    key = _norm_station(name)
    if key in _nasa_station_cache:
        return _nasa_station_cache[key]
    sid = None
    if nasa_client and name:
        try:
            q = name if 'magdeburg' in name.lower() else f'Magdeburg, {name}'
            locs = nasa_client.locations(q) or []
            sid = locs[0].id if locs else None
        except Exception as ex:
            print(f"[WARN] NASA station lookup '{name}': {ex}")
    _nasa_station_cache[key] = sid
    return sid


def _nasa_match_jid(stop_name, line_label, planned_hhmm, date_str=None):
    """Find the NASA journey id of an MVB trip (for our own realtime + track view)."""
    sid = _nasa_station_for(stop_name)
    if not sid or not planned_hhmm:
        return None
    try:
        day = datetime.datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else datetime.datetime.now(local_tz).date()
        h, m = [int(x) for x in planned_hhmm.split(':')[:2]]
        when = local_tz.localize(datetime.datetime.combine(day, datetime.time(h, m))) - datetime.timedelta(minutes=2)
        deps = nasa_client.departures(station=sid, date=when, duration=6, max_trips=40) or []
        want = re.sub(r'\D', '', line_label or '') or (line_label or '').upper()
        for d in deps:
            name = normalize_line_name(clean_db_line_name(getattr(d, 'name', '') or ''))
            got = re.sub(r'\D', '', name) or name.upper()
            if got == want and d.dateTime and d.dateTime.strftime('%H:%M') == planned_hhmm:
                return str(d.id)
    except Exception as ex:
        print(f"[WARN] NASA match {line_label} {planned_hhmm}: {ex}")
    return None


@app.route('/api/journey/match')
def journey_match():
    """For an MVB leg found via bahn.de: return the NASA journey id if we can find it."""
    jid = _nasa_match_jid(request.args.get('stop', ''), request.args.get('line', ''),
                          request.args.get('time', ''), request.args.get('date'))
    return jsonify({'journey_id': jid})


# ---------------------------------------------------------------------------
# NASA (pyhafas) fallback for connections
# ---------------------------------------------------------------------------
_VIA_STAY_TL = threading.local()


def _nasa_connections(origin_id, dest_id, when, modes, max_changes, min_change, vias=None):
    if not nasa_client:
        raise RuntimeError('NASA nicht verfügbar')
    allowed = {k: (k in modes) for k in ('tram', 'bus', 'regional', 'express', 'sbahn')} if modes else \
        {k: True for k in ('tram', 'bus', 'regional', 'express', 'sbahn')}
    kwargs = dict(origin=origin_id, destination=dest_id, date=when, max_journeys=6,
                  products=get_profile_products(nasa_client, allowed))
    if max_changes is not None and max_changes >= 0:
        kwargs['max_changes'] = max_changes
    if min_change:
        kwargs['min_change_time'] = min_change
    if vias:
        kwargs['via'] = [v['nasa'] for v in vias]
    _VIA_STAY_TL.stays = [v['stay'] for v in vias] if vias else None
    try:
        journeys = nasa_client.journeys(**kwargs) or []
    except Exception as ex:
        if time.time() <= NASA_TARIFF['off_until']:
            raise
        NASA_TARIFF['off_until'] = time.time() + 3600      # maybe the tariff request is the problem – retry plain
        print(f"[WARN] NASA journeys with tariff failed ({ex.__class__.__name__}: {ex}) – retrying without")
        try:
            journeys = nasa_client.journeys(**kwargs) or []
        except Exception:
            NASA_TARIFF['off_until'] = 0.0                 # not the tariff's fault after all
            raise
    out = []
    for j in journeys:
        legs = []
        for leg in j.legs:
            mode = getattr(getattr(leg, 'mode', None), 'name', '') or ''
            dep_p = leg.departure.astimezone(local_tz).replace(tzinfo=None) if leg.departure else None
            arr_p = leg.arrival.astimezone(local_tz).replace(tzinfo=None) if leg.arrival else None
            dd = leg.departureDelay.total_seconds() / 60 if getattr(leg, 'departureDelay', None) is not None else None
            ad = leg.arrivalDelay.total_seconds() / 60 if getattr(leg, 'arrivalDelay', None) is not None else None
            dep_r = dep_p + datetime.timedelta(minutes=dd) if (dep_p and dd is not None) else None
            arr_r = arr_p + datetime.timedelta(minutes=ad) if (arr_p and ad is not None) else None
            o_name, d_name = _short_stop(leg.origin.name), _short_stop(leg.destination.name)
            if mode == 'WALKING' or not leg.name:
                legs.append({'kind': 'walk', 'from': _point(dep_p, dep_r, o_name), 'to': _point(arr_p, arr_r, d_name),
                             'durationMin': max(0, dbweb.minutes_between(dep_p, arr_p) or 0),
                             'distance': getattr(leg, 'distance', None),
                             'fromId': str(getattr(leg.origin, 'id', '') or ''), 'toId': str(getattr(leg.destination, 'id', '') or ''),
                             'fromFull': leg.origin.name, 'toFull': leg.destination.name})
                continue
            line_name = clean_db_line_name(leg.name)
            ltype = classify_line_type(line_name, mode)
            if ltype == 'walk':
                ltype = 'bus'
            label = normalize_line_name(line_name) if ltype in ('tram', 'bus', 'sev') else line_name
            op_raw = getattr(leg, 'operator_name', None)
            mvb = _is_mvb_line(ltype, label, op_raw, (o_name, d_name, getattr(leg.origin, 'name', ''), getattr(leg.destination, 'name', '')))
            if ltype in ('tram', 'bus', 'sev') and not mvb:
                color = GENERIC_PRODUCT_COLORS.get('bus', '#5F7D95') if ltype != 'tram' else get_line_color(line_name)
            else:
                color = get_line_color(line_name)
            stops = []
            for so in (getattr(leg, 'stopovers', None) or [])[1:-1]:
                sp = so.departure or so.arrival
                sd = so.departureDelay if so.departure else so.arrivalDelay
                sp_l = sp.astimezone(local_tz).replace(tzinfo=None) if sp else None
                sr = sp_l + sd if (sp_l and sd is not None) else None
                stops.append({'name': _short_stop(so.stop.name), 'planned': _hm(sp_l), 'rt': _hm(sr) if sr else None,
                              'delay': dbweb.delay_of(sp_l, sr), 'cancelled': bool(getattr(so, 'cancelled', False)),
                              'sid': str(getattr(so.stop, 'id', '') or ''), 'full': so.stop.name})
            legs.append({
                'kind': 'transit', 'src': 'nasa', 'journeyId': getattr(leg, 'id', None),
                'line': (('Str ' if ltype == 'tram' else 'Bus ') + label) if ltype in ('tram', 'bus', 'sev') else line_name,
                'label': label, 'type': ltype,
                'color': color, 'textColor': _text_color(color),
                'operator': 'MVB' if mvb else _short_operator(op_raw),
                'mvb': mvb, 'direction': _short_stop(getattr(leg, 'direction', None) or d_name),
                'from': _point(dep_p, dep_r, o_name, getattr(leg, 'departurePlatform', None)),
                'to': _point(arr_p, arr_r, d_name, getattr(leg, 'arrivalPlatform', None)),
                'stops': stops, 'durationMin': max(0, dbweb.minutes_between(dep_r or dep_p, arr_r or arr_p) or 0),
                'fromId': str(getattr(leg.origin, 'id', '') or ''), 'toId': str(getattr(leg.destination, 'id', '') or ''),
                'fromFull': leg.origin.name, 'toFull': leg.destination.name,
                'md': _md_leg([leg.origin.name, leg.destination.name] + [getattr(so.stop, 'name', None) for so in (getattr(leg, 'stopovers', None) or [])[1:-1]], mvb),
                'notes': [], 'attrs': [], 'cancelled': bool(getattr(leg, 'cancelled', False)),
                **_leg_train_fields(ltype, line_name, getattr(leg, 'train_cat', None), getattr(leg, 'train_num', None),
                                    getattr(getattr(leg, 'origin', None), 'id', None)),
            })
        c = _finish_connection({'id': f'nasa-{len(out)}', 'source': 'nasa', 'legs': legs, 'price': None,
                                'fares': _hafas_fares(getattr(j, 'tariff', None)),
                                'durationMin': int(j.duration.total_seconds() / 60) if j.duration else 0})
        if modes and any(l['kind'] == 'transit' and l['type'] not in modes and not (l['type'] in ('sev', 'hsb') and ('bus' in modes or 'regional' in modes)) for l in c['legs']):
            continue
        out.append(c)
    return out


# ---------------------------------------------------------------------------
# Station resolution between the two worlds
# ---------------------------------------------------------------------------
def _db_lid_for(station_id, station_name):
    lid = dbweb.lid_from_id(station_id) if (station_id or '').startswith('db:') else None
    if lid:
        return lid, dbweb.name_from_lid(lid) or station_name
    name = station_name or station_id
    if not name or (name.isdigit() and not station_name):
        return None, station_name
    best = dbweb.resolve_station(name)
    return (dbweb.lid_from_id(best['id']), best['name']) if best else (None, station_name)


def _nasa_id_for(station_id, station_name):
    if station_id and not station_id.startswith(('db:', 'A=', 'tr:')):
        return station_id
    if (station_id or '').startswith('tr:') and not station_name:
        station_name = (transitous.STOP_INFO.get(transitous.stop_id(station_id)) or {}).get('name')
    if station_name:
        station_name = re.sub(r'\bhauptbahnhof\b', 'Hbf', station_name, flags=re.I)   # NASA: "Gera Hbf"
    name = station_name or (dbweb.name_from_lid(dbweb.lid_from_id(station_id) or '') if station_id else None)
    if not name or not nasa_client:
        return None
    try:
        locs = nasa_client.locations(name) or []
        return locs[0].id if locs else None
    except Exception:
        return None


def _parse_modes(raw):
    if not raw:
        return None
    modes = [m for m in raw.split(',') if m in ('tram', 'bus', 'sbahn', 'ubahn', 'regional', 'express', 'ferry')]
    return modes or None


def _diag_allowed():
    """Diagnosis pages: only with an admin session (log in under /admin first)."""
    try:
        import admin as _adm
        return _adm.is_admin()
    except Exception:
        return False


@app.route('/api/search/check')
def api_search_check():
    """Diagnosis for the stop search: what each source answers (?q=Gera Hbf)."""
    if not _diag_allowed():
        abort(404)                  # only for the logged-in admin – nobody else even sees it exists
    q = (request.args.get('q') or 'Gera Hbf').strip()
    out = {'build': (os.environ.get('RENDER_GIT_COMMIT') or '')[:7], 'q': q}
    try:
        out['nasa'] = [{'id': l.id, 'name': l.name, 'lat': getattr(l, 'latitude', None), 'lon': getattr(l, 'longitude', None)}
                       for l in (nasa_client.locations(q) if nasa_client else [])][:8]
    except Exception as ex:
        out['nasa'] = f'{ex.__class__.__name__}: {ex}'[:200]
    try:
        out['transitous'] = [{'id': l['id'], 'name': l['name'], 'lat': l.get('lat'), 'lon': l.get('lon')}
                             for l in transitous.geocode(re.sub(r'\bhbf\b\.?', 'Hauptbahnhof', q, flags=re.I), limit=8)]
    except Exception as ex:
        out['transitous'] = f'{ex.__class__.__name__}: {ex}'[:200]
    out['bahnde_blocked'] = dbweb.is_blocked()
    with app.test_request_context('/api/search', query_string={'q': q}):
        out['app_result'] = search_station().get_json()
    out['via_ids'] = {'nasa': _nasa_id_for(None, q)}
    try:
        out['via_ids']['transitous'] = _tr_place_for(None, q)[0]
    except Exception as ex:
        out['via_ids']['transitous'] = f'{ex.__class__.__name__}: {ex}'[:200]
    return jsonify(out)


@app.route('/api/fares/check')
def api_fares_check():
    """Diagnosis: what does INSA answer to a tariff request? (?from=Magdeburg Hbf&to=Leipzig Hbf)"""
    if not _diag_allowed():
        abort(404)                  # only for the logged-in admin – nobody else even sees it exists
    from pyhafas.types.fptf import Station as _St
    out = {'build': (os.environ.get('RENDER_GIT_COMMIT') or '')[:7], 'tariffOffFor': max(0, round(NASA_TARIFF['off_until'] - time.time())),
           'variants': []}
    only = request.args.get('v')
    if not nasa_client:
        out['error'] = 'NASA nicht verfügbar'
        return jsonify(out)
    o = _nasa_id_for(None, request.args.get('from') or 'Magdeburg Hbf')
    d = _nasa_id_for(None, request.args.get('to') or 'Leipzig Hbf')
    out['ids'] = [o, d]
    prof = nasa_client.profile
    when = datetime.datetime.now(local_tz) + datetime.timedelta(hours=1)
    variants = {
        'standard': {'jnyCl': 2, 'cType': 'PK', 'tvlrProf': [{'type': 'E'}]},
        'redtnCard0': {'jnyCl': 2, 'cType': 'PK', 'tvlrProf': [{'type': 'E', 'redtnCard': 0}]},
        'ohne trfReq': None,
    }
    for name, trf in variants.items():
        if only and name != only:
            continue
        v = {'name': name}
        try:
            body = prof.format_journeys_request(_St(o), _St(d), [], prof.transform_datetime_parameter_timezone(when), 0, -1,
                                                get_profile_products(nasa_client, {k: True for k in ('tram', 'bus', 'regional', 'express', 'sbahn')}), 3)
            body['req']['getTariff'] = True
            if trf:
                body['req']['trfReq'] = trf
            else:
                body['req'].pop('trfReq', None)
            res = prof.request(body)
            cons = res.res.get('outConL') or []
            v['connections'] = []
            for con in cons[:3]:
                trf_res = con.get('trfRes')
                v['connections'].append({
                    'dur': con.get('dur'), 'keys': sorted(k for k in con.keys() if 'trf' in k.lower() or 'tarif' in k.lower() or 'price' in k.lower() or 'fare' in k.lower()),
                    'trfRes': {k: (trf_res[k] if k != 'fareSetL' else [
                        {'desc': fs.get('desc'), 'setKeys': sorted(k for k in fs if k != 'fareL'),
                         'fares': [{k: (str(v)[:160] if k != 'ticketL' else [{kk: str(vv)[:80] for kk, vv in t.items()} for t in v[:3]])
                                    for k, v in f.items()} for f in (fs.get('fareL') or [])][:6]} for fs in trf_res['fareSetL'][:3]])
                               for k in trf_res} if isinstance(trf_res, dict) else trf_res,
                    'ovw': con.get('ovwTrfRefL'),
                    'parsed': _hafas_fares({'trfRes': trf_res, 'ovw': con.get('ovwTrfRefL')}),
                })
        except Exception as ex:
            v['error'] = f'{ex.__class__.__name__}: {ex}'[:300]
        out['variants'].append(v)
    return jsonify(out)


@app.route('/api/routes')
def api_routes():
    """
    Neue Verbindungssuche.
    from/to: Stations-ID (NASA-ID oder 'db:<lid>') – fromName/toName als Klartext,
    date=YYYY-MM-DD, time=HH:MM, arrive=1 (Ankunftszeit), modes=tram,bus,…,
    maxChanges, minChange (Min.), dticket=1, bike=1, page=<Referenz für früher/später>.
    """
    a = request.args
    from_id, to_id = a.get('from', '').strip(), a.get('to', '').strip()
    from_name, to_name = a.get('fromName', '').strip(), a.get('toName', '').strip()
    if not (from_id or from_name) or not (to_id or to_name):
        return jsonify({'error': 'Start und Ziel fehlen'}), 400
    try:
        when = datetime.datetime.strptime(f"{a.get('date')} {a.get('time')}", '%Y-%m-%d %H:%M')
    except (TypeError, ValueError):
        when = datetime.datetime.now(local_tz).replace(tzinfo=None, second=0, microsecond=0)
    arrive = a.get('arrive') == '1'
    modes = _parse_modes(a.get('modes'))
    try:
        max_changes = int(a.get('maxChanges', '-1'))
    except ValueError:
        max_changes = -1
    try:
        min_change = max(0, min(30, int(a.get('minChange', '0'))))
    except ValueError:
        min_change = 0
    d_ticket, bike = a.get('dticket') == '1', a.get('bike') == '1'
    if d_ticket:
        # "nur Deutschlandticket": no IC/ICE/EC/FLX – every source gets the long-distance trains switched off
        modes = [m for m in (modes or ['tram', 'bus', 'sbahn', 'ubahn', 'regional', 'ferry', 'express']) if m != 'express']
    page = a.get('page') or ''
    vias = _parse_vias(a)
    errors = []
    db_blocked = False

    # ---- 1) bahn.de (bundesweit, Echtzeit, Preise) ----
    if not page.startswith(('nasa:', 'tr:')):
        try:
            fut_from = _v2_pool.submit(_db_lid_for, from_id, from_name)
            fut_to = _v2_pool.submit(_db_lid_for, to_id, to_name)
            (f_lid, f_name), (t_lid, t_name) = fut_from.result(timeout=10), fut_to.result(timeout=10)
            if not f_lid or not t_lid:
                raise dbweb.DbWebError('Haltestelle bei bahn.de nicht gefunden')
            db_vias = []
            for v in vias:
                v_lid, _n = _v2_pool.submit(_db_lid_for, v['id'], v['name']).result(timeout=10)
                if not v_lid:
                    raise dbweb.DbWebError(f"Zwischenhalt {v['name']} bei bahn.de nicht gefunden")
                m = re.search(r'@L=(\d+)@', v_lid)
                db_vias.append(dict(v, lid=v_lid, ids=[m.group(1)] if m else []))
            raw = dbweb.journeys_raw(f_lid, t_lid, when, arrive=arrive, products=dbweb.products_for(modes),
                                     max_changes=None if max_changes < 0 else max_changes,
                                     min_change=min_change or None, d_ticket=d_ticket, bike=bike,
                                     paging=page[3:] if page.startswith('db:') else None,
                                     via=[{'lid': v['lid'], 'stay': v['stay']} for v in db_vias])
            conns = []
            for v in raw.get('verbindungen') or []:
                try:
                    conns.append(_db_connection(v))
                except Exception as ex:
                    print(f"[WARN] route parse: {ex}")
            conns = _apply_vias(conns, db_vias)
            if d_ticket:
                conns = [x for x in conns if x.get('dticket')]
            ref = raw.get('verbindungReference') or {}
            if conns or page:
                return jsonify({
                    'source': 'db', 'connections': conns,
                    'earlier': ('db:' + ref['earlier']) if ref.get('earlier') else None,
                    'later': ('db:' + ref['later']) if ref.get('later') else None,
                    'from': {'name': f_name}, 'to': {'name': t_name},
                })
            errors.append('bahn.de: keine Verbindung')
        except dbweb.DbWebBlocked as ex:
            db_blocked = True
            errors.append(str(ex))
        except Exception as ex:
            print(f"[WARN] routes via bahn.de: {ex}")
            errors.append(str(ex))

    # ---- 2) bahn.de not usable: Transitous (bundesweit) and NASA (Mitteldeutschland) ----
    ctx = dict(from_id=from_id, from_name=from_name, to_id=to_id, to_name=to_name, when=when, arrive=arrive,
               modes=modes, max_changes=max_changes, min_change=min_change, page=page, vias=vias)
    if page.startswith('tr:'):
        order = [_routes_transitous]
    elif page.startswith('nasa:'):
        order = [_routes_nasa]
    elif _both_in_nasa_area(from_id, from_name, to_id, to_name):
        order = [_routes_nasa, _routes_transitous]
    else:
        order = [_routes_transitous, _routes_nasa]
    for fn in order:
        try:
            res = fn(ctx)
            if res and d_ticket:
                res['connections'] = [x for x in res.get('connections') or [] if x.get('dticket')]   # double safety
            if res and (res.get('connections') or page):
                if not db_blocked and res.get('source') == 'nasa' and not page:
                    res['notice'] = 'Bundesweite Suche gerade nicht erreichbar – Ergebnisse aus dem NASA-Netz.'
                return jsonify(res)
            errors.append(f'{fn.__name__}: keine Verbindung')
        except _V2Timeout:
            errors.append(f'{fn.__name__}: Zeitüberschreitung')
        except Exception as ex:
            print(f"[WARN] {fn.__name__}: {ex}")
            errors.append(str(ex))
    if vias and not any('Zeitüberschreitung' in e or 'nicht gefunden' in e or 'nicht verfügbar' in e for e in errors):
        # every source answered, but no connection passes the via stops (with the wanted stay)
        return jsonify({'source': None, 'connections': [], 'earlier': None, 'later': None,
                        'from': {'name': from_name}, 'to': {'name': to_name}, 'notice': None,
                        'viaNone': [v['name'] for v in vias]})
    return jsonify({'error': 'Verbindungssuche gerade nicht möglich. Bitte gleich nochmal versuchen.',
                    'details': errors[:3]}), 502


# ---- NASA ----------------------------------------------------------------
def _routes_nasa(c):
    o_id = _nasa_id_for(c['from_id'], c['from_name'])
    d_id = _nasa_id_for(c['to_id'], c['to_name'])
    if not o_id or not d_id:
        raise RuntimeError('Haltestelle im NASA-Netz nicht gefunden')
    when, page, arrive = c['when'], c['page'], c['arrive']
    search = when
    if page.startswith('nasa:'):
        _, direction, iso = page.split(':', 2)
        search = datetime.datetime.strptime(iso, '%Y-%m-%dT%H%M')
    elif arrive:
        # NASA only searches by departure: start earlier and keep the ones that arrive in time
        search = when - datetime.timedelta(minutes=90)
    nasa_vias = []
    for v in c.get('vias') or []:
        vid = _nasa_id_for(v['id'], v['name'])
        if not vid:
            raise RuntimeError(f"Zwischenhalt {v['name']} im NASA-Netz nicht gefunden")
        nasa_vias.append(dict(v, nasa=vid, ids=[vid]))
    fut = _v2_pool.submit(_nasa_connections, o_id, d_id, local_tz.localize(search), c['modes'],
                          c['max_changes'], c['min_change'], nasa_vias)
    conns = _apply_vias(fut.result(timeout=18), nasa_vias)
    if arrive and not page:
        ok = [x for x in conns if x.get('arr') and _parse_iso(x['arr']['iso']) and _parse_iso(x['arr']['iso']) <= when]
        conns = ok[-5:] if ok else conns[:3]
    if page.startswith('nasa:') and page.split(':')[1] == 'earlier' and conns:
        limit_dt = search + datetime.timedelta(minutes=60)
        conns = [x for x in conns if _parse_iso(x['dep']['plannedIso']) and _parse_iso(x['dep']['plannedIso']) < limit_dt]
    first = _parse_iso(conns[0]['dep']['plannedIso']) if conns else None
    last = _parse_iso(conns[-1]['dep']['plannedIso']) if conns else None
    return {
        'source': 'nasa', 'connections': conns,
        'earlier': f"nasa:earlier:{(first - datetime.timedelta(minutes=60)).strftime('%Y-%m-%dT%H%M')}" if first else None,
        'later': f"nasa:later:{(last + datetime.timedelta(minutes=1)).strftime('%Y-%m-%dT%H%M')}" if last else None,
        'from': {'name': c['from_name']}, 'to': {'name': c['to_name']}, 'notice': None,
    }


# ---- Transitous ------------------------------------------------------------
TR_PREFIX = 'tr|'
NASA_AREA = (50.55, 53.1, 10.5, 13.2)   # lat min/max, lon min/max: Sachsen-Anhalt + Halle/Leipzig + Gera/Zeitz/Altenburg
_coord_cache = {}


def _coords_for(station_id, name):
    sid = station_id or ''
    if sid.startswith('tr:'):
        info = transitous.STOP_INFO.get(transitous.stop_id(sid))
        if info and info.get('lat') is not None:
            return info['lat'], info['lon']
    if sid.startswith('db:'):
        m = re.search(r'@X=(-?\d+)@Y=(-?\d+)@', sid)
        if m:
            return int(m.group(2)) / 1e6, int(m.group(1)) / 1e6
    key = (sid, name)
    if key in _coord_cache:
        return _coord_cache[key]
    res = None
    if nasa_client and (name or sid):
        try:
            locs = nasa_client.locations(name or sid) or []
            loc = next((l for l in locs if not sid or str(l.id) == sid), locs[0] if locs else None)
            if loc is not None and getattr(loc, 'latitude', None) is not None:
                res = (float(loc.latitude), float(loc.longitude))
        except Exception:
            res = None
    _coord_cache[key] = res
    return res


def _in_nasa_area(pt):
    if not pt:
        return False
    lat, lon = pt
    return NASA_AREA[0] <= lat <= NASA_AREA[1] and NASA_AREA[2] <= lon <= NASA_AREA[3]


def _both_in_nasa_area(fid, fname, tid, tname):
    if (fid or '').startswith('tr:') or (tid or '').startswith('tr:'):
        return False
    return _in_nasa_area(_coords_for(fid, fname)) and _in_nasa_area(_coords_for(tid, tname))


def _tr_place_for(station_id, name):
    if (station_id or '').startswith('tr:'):
        return transitous.stop_id(station_id), name
    best = transitous.resolve(name or station_id)
    if best:
        return transitous.stop_id(best['id']), best['name']
    pt = _coords_for(station_id, name)
    if pt:
        return f'{pt[0]},{pt[1]}', name
    return None, name


def _tr_style(obj, *names):
    vtype = transitous.TYPE_OF.get(obj.get('mode') or '', 'bus')
    lab = transitous.label(obj)
    agency = obj.get('agencyName') or ''
    mvb = _is_mvb_line(vtype, lab, agency, names)
    if mvb:
        color = get_line_color(('Str ' if vtype == 'tram' else 'Bus ') + lab, 'MVB')
        if vtype == 'bus':
            try:
                if 40 <= int(re.sub(r'\D', '', lab) or 0) <= 49:
                    vtype = 'sev'
            except ValueError:
                pass
    else:
        color = transitous.color(obj)
        if not color and vtype == 'regional' and ('ostdeutsche eisenbahn' in agency.lower() or 'odeg' in agency.lower()):
            color = '#2C6930'
        color = color or GENERIC_PRODUCT_COLORS.get(vtype, '#5F7D95')
    line = f'Str {lab}' if vtype == 'tram' else (f'Bus {lab}' if vtype in ('bus', 'sev') else lab)
    return {'label': lab, 'line': line, 'type': vtype, 'color': color, 'textColor': _text_color(color),
            'operator': 'MVB' if mvb else _short_operator(agency), 'mvb': mvb}


def _tr_point(place, kind, realtime_flag=True):
    place = place or {}
    if kind == 'dep':
        p = transitous.parse(place.get('scheduledDeparture') or place.get('departure'))
        r = transitous.parse(place.get('departure')) if realtime_flag and place.get('departure') else None
    else:
        p = transitous.parse(place.get('scheduledArrival') or place.get('arrival'))
        r = transitous.parse(place.get('arrival')) if realtime_flag and place.get('arrival') else None
    return _point(p, r, _short_stop(place.get('name')), place.get('scheduledTrack') or place.get('track'),
                  place.get('track'), place.get('cancelled'))


def _tr_connection(it):
    legs = []
    for lg in it.get('legs') or []:
        mode = lg.get('mode')
        rt = bool(lg.get('realTime'))
        if mode == 'WALK' or mode in ('BIKE', 'CAR', 'RENTAL', 'FLEX'):
            f, t = _tr_point(lg.get('from'), 'dep', rt), _tr_point(lg.get('to'), 'arr', rt)
            legs.append({'kind': 'walk', 'from': f, 'to': t, 'durationMin': round((lg.get('duration') or 0) / 60),
                         'distance': round(lg['distance']) if lg.get('distance') else None,
                         'fromId': (lg.get('from') or {}).get('stopId') or '', 'toId': (lg.get('to') or {}).get('stopId') or '',
                         'fromFull': (lg.get('from') or {}).get('name'), 'toFull': (lg.get('to') or {}).get('name')})
            continue
        st = _tr_style(lg, (lg.get('from') or {}).get('name'), (lg.get('to') or {}).get('name'))
        stops = []
        for s2 in lg.get('intermediateStops') or []:
            p = transitous.parse(s2.get('scheduledDeparture') or s2.get('scheduledArrival') or s2.get('departure'))
            r = transitous.parse(s2.get('departure') or s2.get('arrival')) if rt else None
            stops.append({'name': _short_stop(s2.get('name')), 'planned': _hm(p), 'rt': _hm(r) if r else None,
                          'delay': dbweb.delay_of(p, r), 'cancelled': bool(s2.get('cancelled')),
                          'sid': s2.get('stopId') or '', 'full': s2.get('name')})
        attrs = []
        if lg.get('bikesAllowed'):
            attrs.append('Fahrradmitnahme möglich')
        if lg.get('wheelchairAccessible') == 'ACCESSIBLE':
            attrs.append('Barrierefreies Fahrzeug')
        legs.append({
            'kind': 'transit', 'src': 'tr',
            'journeyId': TR_PREFIX + lg['tripId'] if lg.get('tripId') else None,
            'line': st['line'], 'label': st['label'], 'type': st['type'], 'color': st['color'],
            'textColor': st['textColor'], 'operator': st['operator'], 'mvb': st['mvb'],
            'direction': _short_stop(lg.get('headsign') or (lg.get('tripTo') or {}).get('name') or (lg.get('to') or {}).get('name')),
            'from': _tr_point(lg.get('from'), 'dep', rt), 'to': _tr_point(lg.get('to'), 'arr', rt),
            'stops': stops, 'durationMin': round((lg.get('duration') or 0) / 60),
            'fromId': (lg.get('from') or {}).get('stopId') or '', 'toId': (lg.get('to') or {}).get('stopId') or '',
            'fromFull': (lg.get('from') or {}).get('name'), 'toFull': (lg.get('to') or {}).get('name'),
            'md': _md_leg([(lg.get('from') or {}).get('name'), (lg.get('to') or {}).get('name')]
                          + [s2.get('name') for s2 in (lg.get('intermediateStops') or [])], st['mvb']),
            'notes': [], 'attrs': attrs, 'cancelled': bool(lg.get('cancelled')),
            **_leg_train_fields(st['type'], st['line'], *_tr_ident(lg), (lg.get('from') or {}).get('stopId')),
        })
    return _finish_connection({'id': it.get('id', '')[:40], 'source': 'tr', 'legs': legs, 'price': None,
                               'durationMin': round((it.get('duration') or 0) / 60)})


def _routes_transitous(c):
    page = c['page']
    cursor = page[3:] if page.startswith('tr:') else None
    f_place, f_name = _tr_place_for(c['from_id'], c['from_name'])
    t_place, t_name = _tr_place_for(c['to_id'], c['to_name'])
    if not f_place or not t_place:
        raise RuntimeError('Haltestelle bei Transitous nicht gefunden')
    tr_vias = []
    for v in c.get('vias') or []:
        place, _n = _tr_place_for(v['id'], v['name'])
        if not place or re.match(r'^-?\d+(\.\d+)?,-?\d+(\.\d+)?$', place):
            raise RuntimeError(f"Zwischenhalt {v['name']} bei Transitous nicht gefunden")   # MOTIS only takes stop ids
        tr_vias.append(dict(v, tr=place, ids=[place]))
    data = transitous.plan(f_place, t_place, c['when'], arrive=c['arrive'], modes=transitous.modes_for(c['modes']),
                           max_transfers=None if c['max_changes'] < 0 else c['max_changes'],
                           min_transfer=c['min_change'] or None, cursor=cursor,
                           via=[v['tr'] for v in tr_vias], via_stay=[v['stay'] for v in tr_vias])
    conns = []
    for it in data.get('itineraries') or []:
        try:
            conns.append(_tr_connection(it))
        except Exception as ex:
            print(f"[WARN] transitous parse: {ex}")
    conns = _apply_vias(conns, tr_vias)
    conns.sort(key=lambda x: (x['dep'] or {}).get('plannedIso') or '')
    return {
        'source': 'tr', 'connections': conns,
        'earlier': ('tr:' + data['previousPageCursor']) if data.get('previousPageCursor') else None,
        'later': ('tr:' + data['nextPageCursor']) if data.get('nextPageCursor') else None,
        'from': {'name': f_name or c['from_name']}, 'to': {'name': t_name or c['to_name']}, 'notice': None,
    }


def _tr_departure_item(s, station_name, idx):
    st = _tr_style(s, station_name)
    place = s.get('place') or {}
    rt = bool(s.get('realTime'))
    planned = transitous.parse(place.get('scheduledDeparture') or place.get('departure'))
    real = transitous.parse(place.get('departure')) if rt and place.get('departure') else None
    delay = dbweb.delay_of(planned, real)
    cancelled = bool(s.get('cancelled') or s.get('tripCancelled') or place.get('cancelled'))
    time_str = _hm(planned) or ''
    jid = TR_PREFIX + s['tripId'] if s.get('tripId') else f"mock_j_{st['label']}_{time_str.replace(':', '')}_{idx}"
    today = datetime.datetime.now(local_tz).date()
    return {
        'id': jid, 'journey_id': jid, 'line': st['line'], 'raw_line': st['line'],
        'direction': _short_stop(s.get('headsign') or (s.get('tripTo') or {}).get('name') or ''),
        'originalDirection': None, 'isDiverted': False, 'diversion': None, 'diversionInfo': None,
        'time': time_str, 'delay': delay, 'type': st['type'], 'isSEV': st['type'] == 'sev',
        'sevInfo': 'Schienenersatzverkehr' if st['type'] == 'sev' else None,
        'day_offset': (planned.date() - today).days if planned else 0,
        'cancelled': cancelled, 'lineColor': st['color'],
        'realtimeStatus': _realtime_status(delay, cancelled),
        'estimatedTime': _hm(real) if (delay not in (None, 0)) else None,
        'platform': place.get('track') or place.get('scheduledTrack') or '',
        'operator': st['operator'], 'src': 'tr',
        **_train_fields(st['type'], st['line'], *_tr_ident(s), None),
    }


def _tr_departures_response(station_id):
    sid = transitous.stop_id(station_id)
    try:
        duration = max(15, min(240, int(request.args.get('duration', '60'))))
    except ValueError:
        duration = 60
    try:
        when = datetime.datetime.strptime(f"{request.args.get('date')} {request.args.get('time')}", '%Y-%m-%d %H:%M')
    except (TypeError, ValueError):
        when = datetime.datetime.now(local_tz).replace(tzinfo=None, second=0, microsecond=0)
    name = request.args.get('station_name', '') or (transitous.STOP_INFO.get(sid) or {}).get('name', '')
    try:
        entries = transitous.stoptimes(sid, when, duration)
    except Exception as ex:
        print(f"[WARN] transitous departures: {ex}")
        return jsonify({"error": "Abfahrten gerade nicht erreichbar"}), 502
    items = [_tr_departure_item(e, name, i) for i, e in enumerate(entries)]
    items.sort(key=lambda d: (d['day_offset'], d['time']))
    return jsonify(items)


def _tr_trip(jid, line_hint=None):
    data = transitous.trip(jid[len(TR_PREFIX):])
    leg = (data.get('legs') or [{}])[0]
    rt = bool(leg.get('realTime'))
    now = datetime.datetime.now(local_tz).replace(tzinfo=None)
    places = [leg.get('from') or {}] + list(leg.get('intermediateStops') or []) + [leg.get('to') or {}]
    stops = []
    for pl in places:
        a_p = transitous.parse(pl.get('scheduledArrival') or pl.get('arrival'))
        a_r = transitous.parse(pl.get('arrival')) if rt and pl.get('arrival') else None
        d_p = transitous.parse(pl.get('scheduledDeparture') or pl.get('departure'))
        d_r = transitous.parse(pl.get('departure')) if rt and pl.get('departure') else None
        p, r = d_p or a_p, d_r or a_r
        ref = (d_r or d_p) or (a_r or a_p)
        stops.append({'name': _short_stop(pl.get('name')), 'time': _hm(p) or '', 'rt': _hm(r) if r else None,
                      'delay': dbweb.delay_of(p, r), 'passed': bool(ref and ref < now),
                      'arr': _hm(a_p), 'arrRt': _hm(a_r) if a_r else None, 'arrDelay': dbweb.delay_of(a_p, a_r),
                      'dep': _hm(d_p), 'depRt': _hm(d_r) if d_r else None, 'depDelay': dbweb.delay_of(d_p, d_r),
                      'platform': pl.get('track') or pl.get('scheduledTrack') or '',
                      'cancelled': bool(pl.get('cancelled')), 'lat': pl.get('lat'), 'lon': pl.get('lon'),
                      'eva': formation.eva_from_station_id(pl.get('stopId')),
                      'day_offset': (p.date() - now.date()).days if p else 0})
    st = _tr_style(leg, *(x.get('name') for x in places[:2]))
    return {'id': jid, 'line': line_hint or st['line'], 'short': st['label'], 'type': st['type'], 'color': st['color'],
            'direction': _short_stop(leg.get('headsign') or (places[-1].get('name') if places else '')),
            'stops': stops, 'shape': [], 'cancelled': bool(leg.get('cancelled')), 'operator': st['operator'],
            'messages': []}


def _tr_journey_response(jid, station_name, line_hint=None, direction_hint=None, color_hint=None):
    trip = _tr_trip(jid, line_hint)
    return _trip_to_journey_response(trip, station_name, line_hint, direction_hint, color_hint, 'tr')


# ---------------------------------------------------------------------------
# Admin area (login, push broadcast, maintenance mode) – see admin.py
# ---------------------------------------------------------------------------
import sys as _sys
# ---------------------------------------------------------------------------
# Pünktlichkeits-Statistik (stats.py): every minute the radar vehicles are looked at,
# every 5 minutes the Verkehrsmelder; one document per month in the shared store.
# ---------------------------------------------------------------------------
import stats as _stats_mod

STATS_DIR = os.path.join(CACHE_DIR, 'stats')


def _stats_load(name):
    doc = _kv_get(f'stats:{name}')
    if doc:
        return doc
    path = os.path.join(STATS_DIR, f'{name}.json')
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    return None


def _stats_save(name, doc):
    os.makedirs(STATS_DIR, exist_ok=True)
    path = os.path.join(STATS_DIR, f'{name}.json')
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)
    _kv_set(f'stats:{name}', doc)


_stats = _stats_mod.Stats(local_tz, _stats_load, _stats_save)
_stats_worker = {'running': False, 'last': 0, 'disr': [], 'disr_ts': 0}


def _current_disruptions():
    """Verkehrsmelder messages right now (list) – or None when the site can't be read."""
    try:
        with app.test_request_context('/api/disruptions'):
            resp = get_disruptions()
        if isinstance(resp, tuple):
            return None
        data = resp.get_json()
        return data if isinstance(data, list) else None
    except Exception as ex:
        print(f"[WARN] Störungen für Statistik: {ex}")
        return None


def _stats_loop():
    last_disr = last_flush = 0
    while True:
        now = time.time()
        try:
            with app.test_request_context('/api/radar'):
                resp = get_radar()
            data = resp.get_json() if not isinstance(resp, tuple) else None
            if data and data.get('vehicles'):
                _stats.observe(data['vehicles'], now)
                _stats_worker['last'] = now
        except Exception as ex:
            print(f"[WARN] Statistik (Fahrzeuge): {ex}")
        if now - last_disr > 110:                     # Verkehrsmelder every 2 minutes
            items = _current_disruptions()
            if items is not None:
                try:
                    _disruptions_changed(_stats_worker['disr'], items)
                    _stats.observe_disruptions(items, now)
                    _stats_worker['disr'], _stats_worker['disr_ts'] = items, now
                    _learn_normal_ways(items)
                    _discord_observe(_build_disruption_map(items)['items'], now)
                except Exception as ex:
                    print(f"[WARN] Statistik (Störungen): {ex}")
            last_disr = now
        _discord_fallback()
        if now - last_flush > 300:
            _stats.flush()
            last_flush = now
        time.sleep(60)


def _ensure_stats_worker():
    if not _stats_worker['running'] and os.environ.get('STATS', '1') != '0':
        _stats_worker['running'] = True
        threading.Thread(target=_stats_loop, daemon=True, name='stats').start()


@app.before_request
def _start_stats_worker():
    _ensure_stats_worker()


@app.route('/api/stats')
def api_stats():
    """Punctuality per line for a day / week / month / year (max. one year back)."""
    today = datetime.datetime.now(local_tz).date()
    try:
        day = datetime.date.fromisoformat(request.args.get('date') or today.isoformat())
    except ValueError:
        return jsonify({'error': 'Datum ungültig (JJJJ-MM-TT)'}), 400
    span = {'day': 1, 'week': 7, 'month': 30, 'year': 365}.get(request.args.get('range') or 'day')
    if span is None:
        return jsonify({'error': 'range: day, week, month oder year'}), 400
    earliest = today - datetime.timedelta(days=365)
    day = min(max(day, earliest), today)
    frm = max(day - datetime.timedelta(days=span - 1), earliest)
    out = _stats.summary(frm, day)
    first = _stats.first_day()
    out.update({'from': frm.isoformat(), 'to': day.isoformat(), 'today': today.isoformat(), 'earliest': earliest.isoformat(),
                'first': first.isoformat() if first else None, 'range': request.args.get('range') or 'day',
                'collecting': bool(_stats_worker['last']), 'updated': int(_stats_worker['last'] * 1000) or None})
    resp = jsonify(out)
    resp.headers['Cache-Control'] = 'no-store'
    return resp


# ---------------------------------------------------------------------------
# Störungen auf der Karte: affected lines, the diversion (where the live route leaves the
# regular one) and the stretch that isn't served. "erledigt" -> back to normal.
# ---------------------------------------------------------------------------
_disr_map_cache = {'ts': 0, 'data': None}
_disr_map_lock = threading.Lock()


_LINE_MENTION = re.compile(r'(?:Nacht)?(?:Linie[n]?|Tram|Straßenbahn(?:linie[n]?)?|Bus(?:linie[n]?|se?s?)?|SEV)[^.;:]*', re.I)
_ONLY_MENTIONED = re.compile(r'umsteig|alternativ|ausweichen auf|nutzen sie|können .{0,60}nutzen|zur info|stattdessen die linie|'
                             r'nicht betroffen|nicht beeinträchtigt|nicht berührt|wie gewohnt|fahren normal|fährt normal|weiterhin (?:normal|regulär|planmäßig)', re.I)


def _line_nums(text):
    parts = ' '.join(_LINE_MENTION.findall(text or ''))
    return [n.replace(' ', '') for n in re.findall(r'(?<![\w:.,])(N\s?\d{1,2}|\d{1,3})(?![\d:.]|,\d)', parts)]   # night lines keep their N


def _disr_line_keys(item, known, main_only=False):
    """Lines a message is about: the ones in its title, plus lines the text says are diverted / affected.
    Lines only named as an alternative ("… in die Straßenbahnlinien 2, 5, 9 umsteigen") don't count, and the
    Verkehrsmelder's own tags are used only when neither title nor text names a line.
    main_only: just the title lines (those are the ones whose route may be drawn as a diversion)."""
    nums = _line_nums(item.get('title'))
    if not main_only:
        for sent in re.split(r'(?<=[.!?])\s+|\n+', item.get('desc') or ''):
            if not _ONLY_MENTIONED.search(sent):       # "… wie Linie 1" is not about line 1
                nums += _line_nums(re.sub(r'\bwie\s+(?:die\s+)?Linie\s+\d+', '', sent, flags=re.I))
        if not nums:
            nums = _line_nums(' '.join(item.get('lines') or []))
    keys = []
    for n in nums:
        k = next((k for k in (f'tram:{n}', f'bus:{n}') if k in known), None)
        k = k or (f'bus:{n}' if n.startswith('N') else f'tram:{n}' if n in LINE_COLORS and len(n) < 3 and int(n) < 20 else f'line:{n}')   # not on the map right now: still show it
        if k not in keys:
            keys.append(k)
    return keys


def _runs_away(points, ref_segs, limit=80, min_len=150):
    """Runs of `points` farther than `limit` m from every segment in ref_segs (each ≥ min_len)."""
    runs, cur = [], []
    close = plannedway._near_set([q for a, b in ref_segs for q in plannedway._dense([a, b])], limit)
    for p in points:
        far = not close(p)
        if far:
            cur.append(p)
        else:
            if len(cur) >= 2 and sum(routesnap.dist(a, b) for a, b in zip(cur, cur[1:])) >= min_len:
                runs.append(cur)
            cur = []
    if len(cur) >= 2 and sum(routesnap.dist(a, b) for a, b in zip(cur, cur[1:])) >= min_len:
        runs.append(cur)
    return runs


def _thin(pts, step=25):
    out = []
    for p in pts:
        if not out or routesnap.dist(out[-1], p) >= step:
            out.append([round(p[0], 5), round(p[1], 5)])
    if pts and out[-1] != [round(pts[-1][0], 5), round(pts[-1][1], 5)]:
        out.append([round(pts[-1][0], 5), round(pts[-1][1], 5)])
    return out


# --- where is it? The Verkehrsmelder only has text ("Wegen Bauarbeiten in der Maybachstraße …"),
# so the closed street is looked up in OpenStreetMap (Nominatim, cached for good) and only what lies
# around that place is drawn – never a guess from comparing whole routes.
_STREET_SUFFIX = r'(?:straße|strasse|str\.|weg|allee|platz|ring|damm|ufer|brücke|chaussee|gasse|markt|bogen|tor|tunnel)'
_STREET_WORD = r'(?:Straße|Strasse|Str\.|Wuhne|Weg|Allee|Platz|Ring|Damm|Ufer|Brücke|Chaussee|Tunnel)'
_STREET_RE = re.compile(
    r'\b[A-ZÄÖÜ][\wäöüß]*(?:-[\wäöüß]+)+-' + _STREET_WORD +                       # Otto-von-Guericke-Straße
    r'|\b[A-ZÄÖÜ][a-zäöüß]+-[A-ZÄÖÜ][a-zäöüß]{2,}' + _STREET_SUFFIX + r'(?![a-zäöüß])' +   # Boquet-Graseweg
    r'|\b[A-ZÄÖÜ][a-zäöüß]{2,}' + _STREET_SUFFIX + r'(?![a-zäöüß])' +             # Maybachstraße, Damaschkeplatz
    r'|\b(?:[A-ZÄÖÜ][a-zäöüß]+(?:er|en|es|e)\s){1,2}' + _STREET_WORD + r'(?![a-zäöüß])')   # Breiter Weg, Halberstädter Straße
_NOT_A_STREET = {'die', 'der', 'das', 'diese', 'dieser', 'eine', 'ein', 'wegen', 'bauarbeiten', 'arbeiten', 'gleisarbeiten',
                 'baustellen', 'umleitungen', 'haltestellen', 'linien', 'bahnen', 'busse', 'neue', 'neuen', 'gesamte', 'gesamten',
                 'betroffene', 'gesperrte', 'gesperrten', 'genannte', 'genannten', 'unsere', 'unseren'}
_GENERIC_STREETS = {'einbahnstraße', 'hauptverkehrsstraße', 'nebenstraße', 'umleitungsstrecke', 'ersatzhaltestelle', 'fahrweg',
                    'eisenbahnbrücke', 'bahnbrücke', 'straßenbrücke', 'eisenbahnüberführung', 'linienweg', 'umweg', 'rückweg', 'hinweg', 'fußweg', 'radweg', 'gehweg', 'stadtring', 'bahnsteig'}
_CLOSED_WORDS = re.compile(r'sperr|\bstörung\b|\barbeiten\b|neubau|erneuer|'
                           r'einbahnstraße|nur (?:noch )?in (?:eine|einer) richtung|baustelle|bauarbeit|unfall|havarie|blockier|nicht befahrbar|nicht passierbar|'
                           r'polizeieinsatz|feuerwehr|gleisarbeit|fahrleitung|weichen|veranstaltung|demonstration|einsatz', re.I)
_DETOUR_BEFORE = re.compile(r'(über|via|durch|entlang|umgeleitet|umleitung|ersatzweise|stattdessen)\b[^.]{0,25}$', re.I)
_BOUND_BEFORE = re.compile(r'(zwischen|bis|ab|höhe|kreuzung|einmündung|ecke|abzweig)\b[^.,]{0,30}$|zwischen\b[^.,]{0,60}\bund\s+(?:der|dem|den|die)?\s*$', re.I)
_MD_VIEWBOX = '11.50,52.22,11.78,52.03'
_geo_cache = {}
_geo_failed = {}
_geo_lock = threading.Lock()
_geo_last = {'t': 0.0}


def _norm_street(st):
    st = re.sub(r'\s+', ' ', st).strip()
    words = st.split(' ')
    while len(words) > 1 and words[0].lower() in _NOT_A_STREET:
        words = words[1:]
    # "im Breiten Weg" / "am Neuen Weg" -> Breiter Weg / Neuer Weg (masculine dative)
    if len(words) > 1 and words[-1] in ('Weg', 'Ring', 'Damm', 'Platz', 'Tunnel'):
        words = [w[:-2] + 'er' if w.endswith('en') and w[0].isupper() else w + 'r' if re.search(r'[^e]e$', w) and len(w) > 4 and len(words) == 2 else w for w in words[:-1]] + words[-1:]
    # "in der Hallischen Straße" -> Hallische Straße (feminine)
    if len(words) > 1 and re.match(r'(straße|str\.|strasse|allee|chaussee|brücke)$', words[-1], re.I):
        words = [w[:-1] if re.search(r'(schen|^Großen|^Kleinen|^Langen|^Alten|^Neuen|^Hohen|^Breiten)$', w) else w for w in words[:-1]] + words[-1:]
    st = ' '.join(words)
    return re.sub(r'Str\.$', 'Straße', st).replace('strasse', 'straße').replace('str.', 'straße')


def _streets_in(item):
    """[(street, role)] – role 'closed' (where the problem is), 'bound' (start/end of the closed part),
    'detour' (named as the way round) or 'other'."""
    title = item.get('title') or ''
    text = f"{title}. {noticestops.spaced(item.get('desc'))}"
    rank = {'closed': 3, 'bound': 2, 'detour': 1, 'other': 0}
    out = {}
    for sent in re.split(r'(?<=[.!?;:])\s+(?![a-zäöü])|\n+', text):
        for m in _STREET_RE.finditer(sent):
            st = _norm_street(m.group(0))
            if len(st) < 6 or not re.search(r'[A-ZÄÖÜ]', st[:1]) or st.lower() in _GENERIC_STREETS:
                continue
            before = sent[:m.start()]
            if _DETOUR_BEFORE.search(before):
                role = 'detour'
            elif _BOUND_BEFORE.search(before):
                role = 'bound'
            elif _CLOSED_WORDS.search(sent) or st in title:
                role = 'closed'
            else:
                role = 'other'
            if rank[role] > rank.get(out.get(st), -1):
                out[st] = role
    # "Bauarbeiten Halberstädter Straße" + "Halberstädter Straße" -> keep the plain street name
    for st in list(out):
        if any(o != st and st.endswith(' ' + o) for o in out):
            role = out.pop(st)
            short = next(o for o in out if st.endswith(' ' + o))
            if rank[role] > rank[out[short]]:
                out[short] = role
    return list(out.items())


def _street_geometry(street):
    """Polylines [[lat, lon], …] of a Magdeburg street from OpenStreetMap (Nominatim), cached forever."""
    key = street.lower()
    if key in _geo_cache:
        return _geo_cache[key]
    if time.time() < _geo_failed.get(key, 0):             # the map service did not answer a moment ago: don't wait again
        return None
    stored = _kv_get(f'geo:{key}')
    if isinstance(stored, dict) and 'lines' in stored:
        _geo_cache[key] = stored['lines']
        return stored['lines']
    with _geo_lock:                                       # Nominatim: at most one request per second
        wait = 1.1 - (time.time() - _geo_last['t'])
        if wait > 0:
            time.sleep(wait)
        _geo_last['t'] = time.time()
        try:
            r = requests.get('https://nominatim.openstreetmap.org/search', timeout=6,
                             headers={'User-Agent': 'MagdeburgMobil/1.0 (https://mvb-app.onrender.com)', 'Accept-Language': 'de'},
                             params={'street': street, 'city': 'Magdeburg', 'country': 'Deutschland', 'format': 'jsonv2',
                                     'polygon_geojson': 1, 'polygon_threshold': 0.00003, 'limit': 12, 'dedupe': 0,
                                     'viewbox': _MD_VIEWBOX, 'bounded': 1})
            r.raise_for_status()
            found = r.json()
        except Exception as ex:
            print(f"[WARN] Straße '{street}' nicht gefunden: {ex}")
            _geo_failed[key] = time.time() + 300
            return None                                   # try again next time
    lines = []
    for res in found or []:
        if res.get('category') not in (None, 'highway', 'railway', 'place') and res.get('class') not in ('highway', 'railway', 'place'):
            continue
        g = res.get('geojson') or {}
        if g.get('type') == 'LineString':
            parts = [g['coordinates']]
        elif g.get('type') == 'MultiLineString':
            parts = g['coordinates']
        elif g.get('type') == 'Polygon':                  # squares: their outline
            parts = [g['coordinates'][0]]
        else:
            try:
                parts = [[[float(res['lon']), float(res['lat'])]]]
            except (KeyError, TypeError, ValueError):
                continue
        for part in parts:
            lines.append([[round(c[1], 6), round(c[0], 6)] for c in part])
    _geo_cache[key] = lines
    _kv_set(f'geo:{key}', {'lines': lines})
    return lines


def _poly_len(pl):
    return sum(routesnap.dist(a, b) for a, b in zip(pl, pl[1:]))


def _near_any(p, anchors, limit):
    return any(routesnap.dist(p, a) < limit for a in anchors)


def _clip_near(polys, anchors, limit):
    out = []
    for pl in polys:
        cur = []
        for p in pl:
            if _near_any(p, anchors, limit):
                cur.append(p)
            elif cur:
                out.append(cur)
                cur = []
        if cur:
            out.append(cur)
    return out


_DISR_KINDS = (
    ('accident', re.compile(r'\bunfall\b|\bunfalls\b|verkehrsunfall|kollision|zusammensto', re.I)),
    ('police', re.compile(r'polizei|feuerwehr|rettungs|notarzt|personenschaden|bombenentschärfung|evakuierung', re.I)),
    ('blocked', re.compile(r'(?:pkw|auto|lkw|fahrzeug|gegenstand)\w*[^.]{0,25}(?:im|auf dem)\s+gleis|gleis\w*\s+(?:ist\s+)?blockiert', re.I)),
    ('parked', re.compile(r'falschpark|falsch geparkt|zugeparkt|parkende', re.I)),
    ('construction', re.compile(r'bauarbeit|baustelle|bauma|gleisbau|gleisarbeit|straßenbau|sanierung|kanalarbeit', re.I)),
    ('event', re.compile(r'veranstaltung|demonstration|\bdemo\b|versammlung|\blauf\b|stadtlauf|marathon|umzug|festival|weihnachtsmarkt|konzert|heimspiel|fußballspiel', re.I)),
    ('defect', re.compile(r'fahrzeugstörung|oberleitung|technik|technisch|fahrzeugmangel|fahrzeugausfall|werkstatt|weichenstörung|fahrleitung|signalstörung|stromausfall|defekt|havarie|rohrbruch', re.I)),
    ('weather', re.compile(r'unwetter|\bsturm|glätte|schneefall|\bschnee\b|\beis\b|hochwasser|umgestürzte|\bbaum\b', re.I)),
)


def _disruption_kind(item):
    text = f"{item.get('title') or ''} {item.get('desc') or ''}"
    title = item.get('title') or ''
    for kind, rx in _DISR_KINDS:                      # what the title says wins over the body
        if rx.search(title):
            return kind
    for kind, rx in _DISR_KINDS:
        if rx.search(text):
            return kind
    if re.search(r'gesperrt|sperrung', text, re.I):
        return 'closure'
    if noticestops.DELAY.search(text):
        return 'delay'
    return 'other'


def _cluster_pieces(geo, ref_pts=None, gap=350):
    """Nominatim can return the same street name elsewhere in the area: keep only one connected
    stretch – the one closest to the affected lines (or the longest)."""
    if len(geo) <= 1:
        return geo
    def gdist(a, b):
        return min(routesnap.dist(p, q) for p in a[::3] + a[-1:] for q in b[::3] + b[-1:])
    if ref_pts:
        start = min(geo, key=lambda g: min(routesnap.dist(p, q) for p in g[::3] + g[-1:] for q in ref_pts))
    else:
        start = max(geo, key=lambda g: (_poly_len(g), len(g)))
    keep, rest = [start], [g for g in geo if g is not start]
    grew = True
    while grew and rest:
        grew = False
        for g in list(rest):
            if any(gdist(g, k) < gap for k in keep):
                keep.append(g)
                rest.remove(g)
                grew = True
    return keep


def _disruption_geometry(item, lines, net_lines, stops, geocode=_street_geometry, learned=()):
    """lines, the closed street(s), the diversion near it, mentioned stops and pins for one message."""
    keys = _disr_line_keys(item, lines)
    text = f"{item.get('title') or ''} {item.get('desc') or ''}"
    low, loose = re.sub(r'\s+', ' ', text.lower()), noticestops.flat(f"{item.get('title') or ''} | {item.get('desc') or ''}")
    named = []
    for nm, (lat, lon) in stops.items():               # "Diesdorf" is not meant by "Große Diesdorfer Str."
        nm = re.sub(r'\s*\((tram|bus|tram/bus)\)$', '', nm, flags=re.I)
        hit = nm.lower() in low and bool(re.search(re.escape(nm.lower()) + r'(?!er\b)', low)) if len(nm) >= 5 else len(nm) >= 3 and nm.isupper() and noticestops.has_word(text, nm)   # "AOK"
        if not hit and '/' in nm:                      # "S-Bahnhof Buckau" of "S-Bahnhof Buckau/Puppentheater"
            hit = any(len(x) >= 10 and noticestops.has_word(low, x) and sum(x in o.lower().split('/') for o in stops) == 1
                      for x in nm.lower().split('/'))
        hit = hit or noticestops.mentioned(nm, loose)
        if hit and all(n['name'] != nm for n in named):
            named.append({'name': nm, 'lat': lat, 'lon': lon})
    # "Leipziger Chaussee (Quittenweg)" is the loop there, not also the stop "Leipziger Chaussee"
    named = [n for n in named if not any(o is not n and n['name'].lower() in o['name'].lower() and o['name'].lower() in low
                                         and low.count(n['name'].lower()) <= low.count(o['name'].lower()) for o in named)]
    stop_pts = [[n['lat'], n['lon']] for n in named]

    closed, pins = {}, []
    found = _streets_in(item)
    if keys and not any(k.startswith('tram:') for k in keys):     # "Abfahrt Liebknechtstraße" of a bus is not the tram stop there
        own = {noticestops.flat(_plain_stop(n)) for k in keys for n in (lines.get(k, {}).get('stops') or {})}
        if own:
            named = [n for n in named if noticestops.flat(n['name']) in own]
            stop_pts = [[n['lat'], n['lon']] for n in named]
    ramp = noticestops.ramp(item)
    if ramp:                                           # just the ramp: where its street meets the other one
        geo = [[p for g in (geocode(_norm_street(st)) or []) for p in plannedway._dense(g)] for st in ramp[1:]]
        at = min(((p, q) for p in geo[0] for q in geo[1]), key=lambda t: routesnap.dist(*t), default=None) if all(geo) else None
        spot = at[0] if at and routesnap.dist(*at) < 250 else next(([n['lat'], n['lon']] for n in named if noticestops.flat(n['name']) in (noticestops.flat(ramp[2]), noticestops.flat(ramp[1]))), None)
        if spot:
            pins = [{'lat': spot[0], 'lon': spot[1], 'label': f'{ramp[0]} {ramp[1]}'}]
        there = {noticestops.flat(_norm_street(st)) for st in ramp[1:]}
        found = [(st, 'other' if noticestops.flat(st) in there or any(st in _norm_street(x) for x in ramp[1:]) else r) for st, r in found]
    at_stop = {noticestops.flat(_plain_stop(n)) for k in keys if k.startswith('tram:') for n in (lines.get(k, {}).get('stops') or {})}
    if not re.search(r'sperr|bauarbeit|baustelle|neubau|einbahn', text, re.I):
        found = [(st, 'other' if r == 'closed' and noticestops.flat(st) in at_stop else r) for st, r in found]
    span = {noticestops.norm(x) for x in noticestops.stretch(item) or ()}      # "Sperrung Südring ↔ Sudenburg" does not close the stop Südring
    for name, spots in [c for c in noticestops.closed_stops(item, stops) if noticestops.norm(c[0]) not in span]:     # "Hauptbahnhof gesperrt": the tracks at the stop(s)
        geo = []
        for p in spots:
            for kk, e in lines.items():
                if kk.startswith('tram:'):
                    for s_ in _fresh_shapes(e):
                        near_ = [q for q in plannedway._dense(s_['pts']) if routesnap.dist(q, p) < 100]
                        if len(near_) > 5 and not any(routesnap.dist(near_[len(near_) // 2], g[len(g) // 2]) < 40 for g in geo):
                            geo.append(near_)
        if geo:
            closed[name] = geo
            pins = pins or [{'lat': spots[0][0], 'lon': spots[0][1], 'label': name}]
            found = [(st, r) for st, r in found if not st.lower().startswith(name.lower())]
    between = noticestops.stretch(item)                # "Der Streckenabschnitt zwischen Westring und Diesdorf ist gesperrt"
    if between and not noticestops.only_slow(item):
        ends_ = [x for x in noticestops.locate(between, stops) if x[1] is not None]
        geo = (_line_between(ends_, keys, lines) or _section_geometry([x[0] for x in ends_], stops, _snap_network())) if len(ends_) == 2 else []
        if geo and re.search(r'\bvom?\s+(?:der\s+)?' + re.escape(between[0]) + r'\s+[Rr]ichtung', f"{item.get('title')} {item.get('desc')}"):
            geo = [g[:max(8, int(len(g) * .6))] for g in geo]              # "vom Hasselbachplatz Richtung Alter Markt": not up to there
        if geo:
            for x, said in zip(ends_, between):        # "Sudenburg", not "Sudenburg, Kroatenweg"
                x[0] = said if x[0].startswith(said + ',') else x[0]
            closed[' – '.join(re.sub(r'\s*\(.*\)$', '', x[0]) for x in ends_)] = [_thin(g, 15) for g in geo]
            m = geo[0][len(geo[0]) // 2]
            for n in named:                            # "Unfall am Eiskellerplatz – Sperrung Südring ↔ Sudenburg": there it happened
                if not pins and noticestops.norm(n['name']) not in {noticestops.norm(x) for x in between} and re.search(r'\b(?:an|am|in|im|bei|beim|auf|Höhe)\s+(?:der\s+|dem\s+|Haltestelle\s+)*' + re.escape(re.sub(r'\s*\(.*\)$', '', n['name'])), f"{item.get('title')} {item.get('desc')}") \
                        and min(routesnap.dist([n['lat'], n['lon']], q) for q in geo[0]) < 200:
                    pins = [{'lat': n['lat'], 'lon': n['lon'], 'label': n['name']}]
            pins = pins or [{'lat': m[0], 'lon': m[1], 'label': 'zwischen ' + ' und '.join(re.sub(r'\s*\(.*\)$', '', x[0]) for x in ends_)}]
            found = [(st, 'other' if r == 'closed' else r) for st, r in found]
    for name, along in noticestops.sections(item):   # "Breiter Weg Nordabschnitt"
        geo = _section_geometry(along, stops, _snap_network())
        if geo:
            closed[name] = [_thin(g, 15) for g in geo]
            m = geo[0][len(geo[0]) // 2]
            pins = pins or [{'lat': m[0], 'lon': m[1], 'label': name}]
            found = [(st, r) for st, r in found if not name.lower().startswith(st.lower())]
    for street, role in found:
        if role != 'closed' or noticestops.only_slow(item):       # "Bauarbeiten, es kann zu Verzögerungen kommen": open
            continue
        geo = [g for g in (geocode(street) or []) if g]
        if not geo:
            continue
        line_pts = [p for k in keys for sh in (lines.get(k, {}).get('shapes') or {}).values() for p in (sh.get('pts') or [])[::8]]
        geo = _cluster_pieces(geo, line_pts or stop_pts or None)
        # "zwischen A und B": only that part of the street (A/B = cross streets or stops)
        bounds = []
        for other, r in found:
            if r == 'bound':
                og = [p for g in (geocode(other) or []) for p in g]
                if og:
                    pts = [p for g in geo for p in g]          # the point of our street closest to the cross street
                    near = min(pts, key=lambda p: min(routesnap.dist(q, p) for q in og))
                    if min(routesnap.dist(q, near) for q in og) < 800:
                        bounds.append(near)
        if len(bounds) >= 2:
            a_, b_ = max(((x, y) for i, x in enumerate(bounds) for y in bounds[i + 1:]), key=lambda xy: routesnap.dist(*xy))
            span = routesnap.dist(a_, b_)
            geo = [[p for p in g if routesnap.dist(p, a_) + routesnap.dist(p, b_) <= span * 1.1 + 200] for g in geo]
            geo = [g for g in geo if g]
        elif bounds or (sum(_poly_len(g) for g in geo) > 2000 and stop_pts):
            geo = _clip_near(geo, bounds or stop_pts, 500)    # a long street: only around the named place
        if not geo:
            continue
        if closed:                                   # a second closed street only when it is right next to the first
            first = [p for run in next(iter(closed.values())) for p in run]
            if not any(_near_any(p, first, 800) for g in geo for p in g[::3] + g[-1:]):
                continue
        closed[street] = [_thin(g, 15) if len(g) > 1 else g for g in geo]
        if not pins:                                 # one pin per message: in the middle of the closed street
            longest = max(geo, key=lambda g: (_poly_len(g), len(g)))
            pins.append({'lat': longest[len(longest) // 2][0], 'lon': longest[len(longest) // 2][1], 'label': street})

    anchors = [p for runs in closed.values() for run in runs for p in run[::3] + run[-1:]]
    if anchors and stop_pts:                              # stops far away from the problem are just mentioned in passing
        named = [n for n in named if _near_any([n['lat'], n['lon']], anchors, 1500)]
    street_anchors = list(anchors)
    anchors += [[n['lat'], n['lon']] for n in named]

    # a dashed diversion only when the message really talks about one AND names the closed street:
    # the OSM route of a line can simply be out of date (new Netzplan), that is no diversion
    detour = {}
    # (ways learned from the days before are reliable: they need no such word)
    said = bool(re.search(r'umleit|umgeleitet|weicht|ausweich|umfahr', text, re.I))
    if street_anchors and (said or learned):
        anchors = street_anchors
        for k in (_disr_line_keys(item, lines, main_only=True) or keys):     # only the lines the message is about
            if not said and k not in learned:
                continue
            live = [s['pts'] for s in _fresh_shapes(lines.get(k, {}))]
            regular = net_lines.get(k.split(':', 1)[1]) if k.startswith('tram:') else None
            if not live or not regular:
                continue
            reg_segs = [(a, b) for seg in regular for a, b in zip(seg, seg[1:])]
            runs = [_thin(r) for sh in live for r in _runs_away(_thin(sh), reg_segs)]
            runs = [r for r in runs if any(_near_any(p, anchors, 1200) for p in r)]
            if runs:
                detour[k] = runs
    if not pins and named:                           # no street: one pin at the first stop the message names
        way_names = [x for v in (*noticestops.via(item, _line_nums).values(), *noticestops.new_end(item, _line_nums).values()) for x in v]
        around = {noticestops.norm(x) for x in way_names} | {noticestops.norm(x[0]) for x in noticestops.locate(way_names, stops)}
        # where it happened, not a stop on the way round; the title counts more than the text
        title = (item.get('title') or '').lower()
        where = {n['name']: noticestops.place_pos(n['name'], loose) for n in named}      # not "Richtung X", "ab X"
        site = sorted((n for n in named if (where[n['name']] is not None) if noticestops.norm(n['name']) not in around),
                      key=lambda n: (not (n['name'].lower() in title or noticestops.mentioned(n['name'], noticestops.flat(title))), where[n['name']]))
        if not site:                                   # "über Hasselbachplatz" in one sentence, the trouble there in another
            site = sorted((n for n in named if where[n['name']] is not None), key=lambda n: where[n['name']])[:1]
        if site:
            pins = [{'lat': site[0]['lat'], 'lon': site[0]['lon'], 'label': site[0]['name']}]
    return keys, detour, closed, named[:12], pins[:1]


_nways = {'state': None, 'saved': 0.0}


def _nways_state():
    if _nways['state'] is None:
        try:
            packed = _kv_get('normal_ways')
            _nways['state'] = routesnap.unpack(packed) if isinstance(packed, str) and packed else {}
        except Exception as ex:
            print(f"[WARN] Normale Linienwege: {ex}")
            _nways['state'] = {}
    return _nways['state']


def _learn_normal_ways(items):
    """Remember how the trams really ran on the last days; freeze it for a message when it begins."""
    st, today = _nways_state(), datetime.datetime.now(local_tz).date()
    midnight = local_tz.localize(datetime.datetime(today.year, today.month, today.day, 3)).timestamp()
    ways = {k: [s for s in _fresh_shapes(e) if s.get('ts', 0) > midnight and usualway.depot_end(k, s['pts']) is None]
            for k, e in _known_lines().items() if k.startswith('tram:')}
    current = [it for it in items if not _stats_mod._looks_done(it)]
    froze = normalways.follow(st, current, today, _dfeed._similar)
    changed = normalways.record(st, ways, today)
    if froze or (changed and time.time() - _nways['saved'] > 900):
        _nways['saved'] = time.time()
        _kv_set('normal_ways', routesnap.pack(st))


def _normal_lines(item_id, net=None):
    """({'9': segments}, learned keys): learned from the days before the message, else OpenStreetMap."""
    net = net if net is not None else _snap_network() or {}
    out = {str(l.get('ref')): l.get('segs') or [] for l in net.get('lines') or []}
    learned = normalways.base(_nways_state(), item_id)
    out.update({k.split(':', 1)[1]: v['pts'] for k, v in learned.items() if v.get('pts')})
    return out, {k for k, v in learned.items() if v.get('pts')}


def _known_lines():
    """All lines with their ways. Trams not seen since the start of the server (or not running at
    this hour) come from the last days that are remembered."""
    from news_api import MVB_OFFICIAL_LINE_COLORS
    _load_line_shapes()
    with _line_shapes_lock:
        lines = dict(_line_shapes['lines'])
    for k, e in list(lines.items()):                   # depot runs are not the way of the line
        if k.startswith('tram:'):
            full = [s for s in (e.get('shapes') or {}).values() if s.get('pts')]
            use = usualway.usual(k, [s['pts'] for s in full])
            if use != [s['pts'] for s in full]:
                st = {x[0]: x for s in full for x in s.get('st') or []}
                new = [next((s for s in full if s['pts'] is p), None) or
                       {'ts': max(s.get('ts', 0) for s in full), 'pts': p, 'st': [x for x in st.values() if any(routesnap._seg_dist(x[1:3], a, b) < 60 for a, b in zip(p, p[1:]))]}
                       for p in use]
                lines[k] = dict(e, shapes={str(i): s for i, s in enumerate(new)})
    days = _nways_state().get('days') or {}
    for d in sorted(days, reverse=True):
        for k, w in days[d].items():
            have = lines.get(k) or {}
            if any(s.get('pts') for s in (have.get('shapes') or {}).values()) or not w.get('pts'):
                continue
            n = k.split(':', 1)[1]
            lines[k] = {'key': k, 'short': n, 'line': n, 'type': k.split(':', 1)[0], 'color': MVB_OFFICIAL_LINE_COLORS.get(n, '#64748b'),
                        **have, 'stops': {**{x[0]: x[1:3] for x in w.get('st') or []}, **(have.get('stops') or {})},
                        'shapes': {str(i): {'ts': 0, 'pts': p} for i, p in enumerate(w['pts'])}}
    return lines


def _with_osm(lines, item, net):
    """lines, plus the trams a message names that have not been seen lately (the 8 does not run on a holiday):
    their usual way comes from OpenStreetMap, their stops from the other lines beside it."""
    more = {}
    for l in (net or {}).get('lines') or []:
        n = str(l.get('ref'))
        k = f'tram:{n}'
        if k in more or any(s.get('pts') for s in ((lines.get(k) or {}).get('shapes') or {}).values()) or n not in _line_nums(f"{item.get('title')}\n{item.get('desc')}"):
            continue
        way = []
        for seg in l.get('segs') or []:                # the pieces end at the two platforms of a stop
            join = routesnap.tram_graph(net).path(way[-1], seg[0]) if way and routesnap.dist(way[-1], seg[0]) > 30 else []
            if join is None or (join and _poly_len(join) > 700):
                way = []
                break
            way += [list(p) for p in join] + [list(p) for p in seg]
        if len(way) < 2 or _poly_len(way) < 1500:
            continue
        close = plannedway._near_set(plannedway._dense(way), 40)
        st = {}
        for kk, e in lines.items():
            for nm, p in (e.get('stops') or {}).items() if kk.startswith('tram:') and not _dfeed.is_night(kk) else ():
                if close(p):
                    st.setdefault(nm, [p[0], p[1]])
        more[k] = {'key': k, 'short': n, 'line': n, 'type': 'tram', 'color': LINE_COLORS.get(n, '#64748b'), 'stops': st,
                   'shapes': {'0': {'ts': 0, 'pts': way}}}
    return {**lines, **more} if more else lines


def _runs_today(key):
    """Is this line out today? Its way may only be remembered from other days (holiday timetable)."""
    now = datetime.datetime.now(local_tz)
    start = (now - datetime.timedelta(hours=3)).replace(hour=3, minute=0, second=0, microsecond=0).timestamp()
    with _line_shapes_lock:
        entry = _line_shapes['lines'].get(key) or {}
        if any(s.get('ts', 0) > start for s in (entry.get('shapes') or {}).values()):
            return True
    seen = {_line_key(v) for v in (_radar_cache.get('data') or {}).get('vehicles') or []}
    return key in seen or not seen                     # nothing known about today: rather mention it


def _via_points(names, stops, net, pins, platforms=None):
    """Points of the way round for names from the text: a stop of that name, or else the place where the
    trams run through that street. [] as soon as one of them can't be found."""
    found, graph = noticestops.locate(names, stops), routesnap.tram_graph(net)
    out = [[x[1], x[2]] if x[1] is not None else None for x in found]
    more = {}                                          # other points of the same street, when the first one is a dead end
    here = [pins[0]['lat'], pins[0]['lon']] if pins else None
    for i, (name, lat, lon) in enumerate(found):
        if lat is not None:
            continue
        geo = [p for g in _street_geometry(name) or [] for p in g]
        near = [p for p in geo if graph and graph.project(p, 25) and (not here or routesnap.dist(p, here) < 9000)]
        before = next((p for p in reversed(out[:i]) if p), None)
        after = next((p for p in out[i + 1:] if p), None) or here
        if not near:
            return []
        # a street is long: the part that lies between the places named before and after it;
        # at the end of the list its middle (the trams run along it)
        if before and any(out[i + 1:]):
            out[i] = min(near, key=lambda p: routesnap.dist(p, before) + routesnap.dist(p, after))
        else:
            near.sort(key=lambda p: routesnap.dist(p, before or after or near[0]))
            out[i] = near[len(near) // 2]
        more[i] = {'street': [out[i]] + [near[int((len(near) - 1) * f)] for f in (.2, .8, 0, 1)]}
    return [_all_platforms(x[0], p, platforms) if x[1] is not None else more.get(i, p) for i, (x, p) in enumerate(zip(found, out))]


def _heading(oneway, stops):
    """'Richtung Alter Markt' / 'stadteinwärts' -> ([lat, lon], away from it?)"""
    x = re.sub(r'^Richtung\s+', '', oneway or '')
    away = x == 'stadtauswärts'
    if not x or x.startswith('nur '):
        return None, False
    if x.startswith('stadt') or x.lower() in ('stadt', 'innenstadt', 'stadtzentrum', 'zentrum'):
        x = 'Alter Markt'
    hit = next((p for p in noticestops.locate([x], stops) if p[1] is not None), None)
    return (hit[1:3], away) if hit else (None, False)


def _turning_places(net):
    """Where tram lines end, so where a tram can turn round ("über Raiffeisenstr., Leipziger Chaussee, S-Bahnhof Buckau").
    Hauptbahnhof is no such place, it is only the end of a short run on the map."""
    return [list(p) for l in (net or {}).get('lines') or [] if l.get('segs')
            for name, p in ((l.get('from'), l['segs'][0][0]), (l.get('to'), l['segs'][-1][-1])) if 'Hauptbahnhof' not in str(name)]


def _plain_stop(name):
    return re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)$', '', str(name or ''), flags=re.I)


def _all_platforms(name, first, platforms):
    """[[lat, lon], …]: a stop can lie on several tracks (Landgericht has one in each branch)."""
    out = [list(first)]
    for p in (platforms or {}).get(_plain_stop(name)) or []:
        if all(routesnap.dist(p, q) > 30 for q in out):
            out.append([p[0], p[1]])
    return out


def _right_platform(row, platforms, ways):
    """[name, lat, lon] moved to the platform on this way."""
    if row[1] is None or not ways:
        return row
    off = lambda p: min(routesnap._seg_dist(p, a, b) for w in ways for a, b in zip(w, w[1:]))
    best = min(_all_platforms(row[0], row[1:3], platforms), key=lambda p: round(off(p) / 15))
    return [row[0], *best, *row[3:]] if off(best) < 45 else row


def _line_between(ends, keys, lines):
    """The piece of an affected line's own way between two stops ([[name, lat, lon], …])."""
    for k in keys:
        for w in plannedway.main_ways([s['pts'] for s in _fresh_shapes(lines.get(k) or {})]) if k.startswith('tram:') else ():
            d = plannedway._dense(w)
            at = [min(range(len(d)), key=lambda n: routesnap.dist(d[n], x[1:3])) for x in ends]
            if all(routesnap.dist(d[i], x[1:3]) < 130 for i, x in zip(at, ends)) and abs(at[0] - at[1]) > 20:
                run = d[at[0]:at[1] + 1] if at[0] < at[1] else d[at[1]:at[0] + 1][::-1]
                return [run[6:-6]]
    return []


def _section_geometry(names, stops, net):
    """The track along some stops, a bit shorter at both ends (the crossings stay open)."""
    graph, pts = routesnap.tram_graph(net), [x[1:3] for x in noticestops.locate(names, stops)]
    if not graph or any(p[0] is None for p in pts):
        return []
    way = []
    for a, b in zip(pts, pts[1:]):
        p = graph.path(a, b)
        if not p:
            return []
        way += plannedway._dense([list(q) for q in p])
    return [way[6:-6]] if len(way) > 20 else []


def _slow_stretch(item, lines, keys, named=()):
    """{street: [track in it]} for "Verzögerungen auf der …straße": the trams' way inside the named street."""
    trams = [w for k, e in lines.items() if k.startswith('tram:') and not _dfeed.is_night(k) and (not keys or k in keys)
             for w in plannedway.main_ways([s['pts'] for s in _fresh_shapes(e)])]
    between = noticestops.stretch(item)
    if between:
        ends_ = [x[0] for x in noticestops.locate(between, {n: p for e in lines.values() for n, p in (e.get('stops') or {}).items()}) if x[1] is not None]
        geo = _section_geometry(ends_, {n: p for e in lines.values() for n, p in (e.get('stops') or {}).items()}, _snap_network()) if len(ends_) == 2 else []
        if geo:
            return {' – '.join(re.sub(r'\s*\(.*\)$', '', x) for x in ends_): [_thin(geo[0], 15)]}
    text = noticestops.flat(f"{item.get('title') or ''} | {item.get('desc') or ''}")
    named = sorted((n for n in named if noticestops.place_pos(n['name'], text) is not None), key=lambda n: noticestops.place_pos(n['name'], text))
    own = {noticestops.flat(_plain_stop(n)) for e in lines.values() for n in (e.get('stops') or {})}
    streets = [(st, r) for st, r in _streets_in(item) if noticestops.flat(st) not in own]
    def near_stop(n):
        at, runs = [n['lat'], n['lon']], []
        for w in trams:
            run = [p for p in plannedway._dense(w) if routesnap.dist(p, at) < 160]
            if len(run) > 6 and min(routesnap.dist(p, at) for p in run) < 60 and \
                    not any(max(min(routesnap.dist(p, q) for q in r) for p in run) < 25 for r in runs):
                runs.append(_thin(run, 15))
        return runs
    more, rest = {}, []
    for n in named:                                    # "am Jerichower Platz", "Haltestelle Arenen": the tracks at the stop
        if any(r != 'detour' for _, r in streets):
            continue
        if more:
            break
        runs = near_stop(n)
        if runs:
            more[n['name']] = runs
            if len(more) == 1:                         # "eine weitere am Nicolaiplatz": only others that are named the same way
                named = [x for x in named if x is n or re.search(r'\b(?:am|an der|haltestelle|bereich)\s+(?:haltestelle\s+)?$', text[:noticestops.place_pos(x['name'], text)])]
                rest = [x for x in named if x is not n]
    for n in rest:
        runs = near_stop(n)
        if runs:
            more[n['name']] = runs
    if more:
        return more
    for street, role in streets:
        geo = [g for g in (_street_geometry(street) or []) if len(g) > 1] if role != 'detour' else []
        if not geo:
            continue
        ways = [w for k, e in lines.items() if k.startswith('tram:') and (not keys or k in keys) for w in plannedway.main_ways([s['pts'] for s in _fresh_shapes(e)])]
        geo = _cluster_pieces(geo, [p for w in ways for p in w[::8]] or None)
        spots = [p for g in geo for p in plannedway._dense(g)]
        runs = []
        for w in ways:
            cur, gap = [], 0
            for p in plannedway._dense(w) + [None]:
                if p and min(routesnap.dist(p, q) for q in spots) < 28:
                    cur, gap = cur + [p], 0
                elif p and cur and gap < 5:            # a crossing, a short bend
                    cur, gap = cur + [p], gap + 1
                else:
                    runs.append(cur[:len(cur) - gap])
                    cur, gap = [], 0
        best = max(runs, key=plannedway._len, default=[])
        if len(best) > 1 and plannedway._len(best) > 100:
            return {street: [_thin(best, 15)]}
        if not ways or not any(k.startswith('tram:') for k in keys):      # buses: the street itself
            return {street: [_thin(max(geo, key=_poly_len), 15)]}
    return {}


def _build_disruption_map(items, keep=True):
    """keep=False: only try something out (/stoerung_test), the live map must not see it."""
    every_line = lines = _known_lines()
    net = _snap_network() or {}
    today = datetime.datetime.now(local_tz).date()
    stops = {}
    for e in lines.values():
        for nm, ll in (e.get('stops') or {}).items():
            if nm and isinstance(ll, (list, tuple)) and len(ll) >= 2:
                stops.setdefault(re.sub(r'^Magdeburg,\s*', '', str(nm)), (ll[0], ll[1]))
    out = []
    for it in items:
        done = _stats_mod._looks_done(it)
        lines = _with_osm(every_line, it, net)
        keys, detour, closed, named, pins = [], {}, {}, [], []
        net_lines, learned = _normal_lines(it.get('id'), net)
        begin = normalways.start_date(it, today)
        until = normalways.end_date(it, today)
        ahead = bool(begin and begin > today)          # only announced: nothing is diverted yet
        if not done:
            try:
                keys, detour, closed, named, pins = _disruption_geometry(it, lines, net_lines, stops, learned=learned)
                if ahead:
                    detour = {}
            except Exception as ex:
                print(f"[WARN] Störung auf Karte: {ex}")
        if not keys and not done and closed and noticestops.ALL_LINES.search(f"{it.get('title')}. {it.get('desc')}"):
            at = [p for rs_ in closed.values() for r in rs_ for p in [r[len(r) // 2]]]        # "Alle Linien …": the trams that run there
            keys = [k for k, e in sorted(lines.items(), key=lambda t: int(re.sub(r'\D', '', t[0]) or 0)) if k.startswith('tram:') and not _dfeed.is_night(k)
                    and any(routesnap._seg_dist(p, a, b) < 30 for p in at for w in plannedway.main_ways([s['pts'] for s in _fresh_shapes(e)]) for a, b in zip(w, w[1:]))]
            every = [k.split(':', 1)[1] for k in keys]
        else:
            every = []
        # nothing closed, it only takes longer: where exactly
        slow, words = {}, f"{it.get('title')}. {it.get('desc')}"
        whole = bool(not keys and noticestops.WHOLE_NET.search(words))
        if not done and not closed and (_disruption_kind(it) == 'delay' or noticestops.only_slow(it)) \
                and not noticestops.new_end(it, _line_nums) and not noticestops.via(it, _line_nums):
            try:
                slow = _slow_stretch(it, lines, keys, named)
            except Exception as ex:
                print(f"[WARN] Verzögerung auf Karte: {ex}")
            if slow:
                name, runs = next(iter(slow.items()))
                m = plannedway._mid_of(runs[:1])[0]
                m = next(([n['lat'], n['lon']] for n in named if n['name'] == name), m)
                pins = [{'lat': m[0], 'lon': m[1], 'label': name}]
                if not keys and (whole or noticestops.ALL_LINES.search(words)):
                    keys = [k for k, e in sorted(lines.items(), key=lambda t: int(re.sub(r'\D', '', t[0]) or 0)) if k.startswith('tram:') and not _dfeed.is_night(k)
                            and any(routesnap._seg_dist(m, a, b) < 30 for w in plannedway.main_ways([s['pts'] for s in _fresh_shapes(e)]) for a, b in zip(w, w[1:]))]
        served, skipped = {}, {}
        around = [p for rs in closed.values() for r in rs for p in r[::5]] + [[p['lat'], p['lon']] for p in pins]
        for k in [] if ahead else keys:
            try:
                entry = dict(lines.get(k) or {})
                known = {x[0]: x[1:3] for x in (normalways.base(_nways_state(), it.get('id')).get(k) or {}).get('st') or []}
                entry['stops'] = {**(entry.get('stops') or {}), **known}
                a, b = _diversion_stops(entry, detour.get(k), net_lines.get(k.split(':', 1)[1]) if k.startswith('tram:') else None, around)
            except Exception as ex:
                print(f"[WARN] Halte bei Störung: {ex}")
                continue
            if a:
                served[k] = a
            if b:
                skipped[k] = b
        sometimes = {}
        try:                                           # the message itself lists them: that counts most
            for n, both in noticestops.parse(it, _line_nums).items():
                k = next((k for k in keys if k.split(':', 1)[1] == n), None)
                sometimes[k] = {x[0] for x in noticestops.locate(both.get('sometimes') or [], stops)}
                for what, into in (('served', served), ('skipped', skipped)):
                    if k and both[what]:
                        into[k] = noticestops.locate(both[what], stops)
        except Exception as ex:
            print(f"[WARN] Halte aus der Meldung: {ex}")
        planned, oneway, derived, cut, ends, split = {}, '', [], {}, {}, {}
        if not done:              # the way round as the message tells it, until the live timetable shows one
            shut = [r for rs_ in closed.values() for r in rs_ if len(r) > 1]
            try:
                oneway = noticestops.one_way(it)
                halves = noticestops.parts(it, _line_nums)
                vias = noticestops.via(it, _line_nums, every)
                newend = noticestops.new_end(it, _line_nums, every)
                same = noticestops.same_as(it, _line_nums)
                away_to, leaves = noticestops.far_end(it, _line_nums), noticestops.from_to(it, _line_nums)
                away_to = {**{n: z for n, (_, z) in leaves.items()}, **away_to}
                for n_, rows_ in list(halves.items()):           # from one end of the line to the other: just a way round
                    w_ = plannedway.main_ways([s['pts'] for s in _fresh_shapes(lines.get(f'tram:{n_}') or {})])
                    at_ = [next((x for x in noticestops.locate([nm], stops) if x[1] is not None), None) for nm in (rows_[0][1][0], rows_[0][1][-1])]
                    if len(rows_) == 1 and w_ and all(at_) and routesnap.dist(at_[0][1:3], at_[1][1:3]) > 1500 \
                            and all(min(routesnap.dist(x[1:3], e) for r in w_ for e in (r[0], r[-1])) < 900 for x in at_):
                        vias[n_] = rows_[0][1][1:-1]
                        del halves[n_]
                pair = noticestops.only_between(it, _line_nums)
                for n_, two in pair.items():           # "nur zwischen Sudenburg und Betriebshof Nord": one of them is the usual end
                    at_ = [x for x in noticestops.locate(two, stops) if x[1] is not None]
                    w_ = plannedway.main_ways([s['pts'] for s in _fresh_shapes(lines.get(f'tram:{n_}') or {})])
                    if len(at_) == 2 and w_:
                        off_ = [min(routesnap.dist(x[1:3], e) for r in w_ for e in (r[0], r[-1])) for x in at_]
                        if min(off_) < 700:
                            newend[n_] = [at_[off_.index(max(off_))][0]]
                area, area_pts = noticestops.district(it, stops)
            except Exception as ex:
                print(f"[WARN] Weg aus der Meldung: {ex}")
                vias, newend, same, area, area_pts, halves, away_to = {}, {}, {}, '', [], {}, {}
            # no way round may lead through the problem itself, also when it is a spot or a stretch of track
            avoid = list(shut)
            if area.lower() in noticestops._STRETCH:
                avoid += _section_geometry(noticestops._STRETCH[area.lower()], stops, net)
            if _disruption_kind(it) in ('blocked', 'accident', 'parked', 'defect'):
                for at_ in [p for n in named for p in [[n['lat'], n['lon']]] if pins and n['name'] == pins[0]['label']]:
                    for kk, e in lines.items():
                        if kk.startswith('tram:'):
                            for s_ in _fresh_shapes(e):
                                near_ = [p for p in plannedway._dense(s_['pts']) if routesnap.dist(p, at_) < 110]
                                if len(near_) > 4:
                                    avoid.append(near_)
            platforms = {}
            for kk, e in lines.items():
                for n, p in (e.get('stops') or {}).items() if kk.startswith('tram:') and not _dfeed.is_night(kk) else ():
                    platforms.setdefault(re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)$', '', n, flags=re.I), []).append(p)
            tram_stops = {re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)$', '', n, flags=re.I): p for kk, e in lines.items() if kk.startswith('tram:')
                          for n, p in (e.get('stops') or {}).items()}
            for k in keys:
                if not k.startswith('tram:') or detour.get(k):
                    continue
                try:
                    listed = served.get(k) or []
                    way = plannedway.main_ways([s['pts'] for s in _fresh_shapes(lines.get(k) or {})])
                    if not ahead and learned and net_lines.get(k.split(':', 1)[1]):
                        way = net_lines[k.split(':', 1)[1]] if k in learned else way
                    if listed and sum(x[1] is None for x in listed) <= 1:
                        over = [_all_platforms(x[0], x[1:3], platforms) for x in listed if x[1] is not None and x[0] not in sometimes.get(k, ())]
                    else:
                        over = _via_points(vias.get(k.split(':', 1)[1]) or [], stops, net, pins, platforms)
                    known = {re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)$', '', n, flags=re.I): p for n, p in (lines.get(k, {}).get('stops') or {}).items()}
                    n_ = k.split(':', 1)[1]
                    if n_ in halves:                   # the line is cut in two: every half has its own turning point
                        got, tips, streets = [], [e for r in way for e in (r[0], r[-1])], {}
                        site = plannedway._mid_of(shut) or [[p['lat'], p['lon']] for p in pins] or area_pts
                        for label, names in halves[n_]:
                            at_ = [[_plain_stop(x[0]), x[1], x[2]] for nm in names for x in noticestops.locate([nm], {**stops, **tram_stops})]      # one by one: a loop names its end twice
                            for x in at_[1:-1]:        # "… -> Große Diesdorfer Str. -> …": a street on the way
                                if x[1] is None and _STREET_RE.search(x[0]):
                                    pts_ = [p for g in _street_geometry(_norm_street(x[0])) or [] for p in plannedway._dense(g, 40)]
                                    pts_ = [p for p in pts_ if routesnap.tram_graph(net).project(p, 25) and (not site or routesnap.dist(p, site[0]) < 9000)]
                                    if pts_:
                                        streets[x[0]] = [pts_[int((len(pts_) - 1) * f)] for f in (0, .2, .4, .6, .8, 1)]
                                        x[1:] = streets[x[0]][2]
                            at_ = [x for x in at_ if x[1] is not None]
                            if len(at_) != len(names):
                                break
                            axis = 1 if label in ('Ost', 'West') else 0
                            sign = -1 if label in ('Süd', 'West') else 1
                            tip = max(tips, key=lambda e: sign * e[axis])
                            to_tip = lambda x: min(routesnap.dist(x[1:3], e) for e in tips)
                            back = len(at_) > 2 and routesnap.dist(at_[0][1:3], at_[-1][1:3]) < 300      # "Sudenburg -> … -> Sudenburg"
                            chain = [nm if ', ' in x[0] else x[0] for nm, x in zip(names, at_)]
                            if len(at_) > 1:           # the one near an end of the line is the usual end
                                if not back and to_tip(at_[-1]) < to_tip(at_[0]) and to_tip(at_[0]) > 900:
                                    at_, chain = at_[::-1], chain[::-1]
                                if to_tip(at_[0]) < 1200:
                                    tip = min(tips, key=lambda e: routesnap.dist(at_[0][1:3], e))
                                    at_ = at_[1:]
                            if back:
                                at_ = at_[:-1]
                            res = plannedway.part(routesnap.tram_graph(net), way, site, tip, [streets.get(x[0]) or _all_platforms(x[0], x[1:3], platforms) for x in at_], back)
                            if res:
                                home = min(known.items(), key=lambda t: routesnap.dist(t[1], tip), default=(None, None))[0]
                                got.append((label, home, _right_platform(at_[-1], platforms, res[0] or way), res, back, chain))
                        if len(got) == len(halves[n_]) < 3:
                            far_tip = max(tips, key=lambda e: routesnap.dist(e, min(tips, key=lambda q: routesnap.dist(q, known.get(got[0][1]) or got[0][3][1]))))
                            mid = plannedway.gap(way, got[0][3][1], got[1][3][1] if len(got) > 1 else far_tip)
                            runs = [r for g in got for r in g[3][0]]
                            if runs:
                                planned[k] = runs
                                served[k] = plannedway.along(runs, way, platforms)
                            cut[k], ends[k] = [_thin(mid)], [g[2][0] for g in got if not g[4]]
                            split[k] = [[g[0], g[1], g[2][0], g[5] if g[4] or len(g[5]) > 2 else []] for g in got]
                            segs = list(zip(mid, mid[1:]))
                            skipped[k] = sorted(([n, *p] for n, p in known.items() if min(routesnap._seg_dist(p, a, b) for a, b in segs) < 75
                                                 and all(routesnap.dist(p, g[2][1:3]) > 90 and routesnap.dist(p, g[3][1]) > 60 for g in got) and all(n != x for g in got for x in g[5])),
                                                key=lambda x: min(range(len(mid)), key=lambda i: routesnap.dist(x[1:], mid[i])))
                            derived.append(k)
                            named = [{'name': g[2][0], 'lat': g[2][1], 'lon': g[2][2]} for g in got if not g[4] and all(n['name'] != g[2][0] for n in named)] + named
                        continue
                    goal_ = next((x for x in noticestops.locate([away_to[n_]], {**stops, **tram_stops}) if x[1] is not None), None) if n_ in away_to and not listed and all(noticestops.flat(v) != noticestops.flat(away_to[n_]) for v in vias.get(n_) or []) else None
                    if goal_ and min(routesnap._seg_dist(goal_[1:3], a, b) for r in way for a, b in zip(r, r[1:])) > 400:
                        # "ab … über … nach Leipziger Chaussee": another end, on a foreign way
                        via_ = noticestops.locate(vias.get(n_) or [], stops)
                        pts_ = over if over and len(over) == len(via_) else []
                        pts_ = [(o['street'] if isinstance(o, dict) else o if isinstance(o[0], (list, tuple)) else [o]) for o in pts_]
                        start = next((x for x in noticestops.locate([(noticestops.way_ends(it, _line_nums).get(n_) or leaves.get(n_) or ('',))[0] or ''], stops) if x[1] is not None), None)
                        spot_ = plannedway._mid_of(shut) or [[p['lat'], p['lon']] for p in pins] or area_pts
                        lead = start[1:3] if start else (pts_[0][0] if pts_ else goal_[1:3])
                        if start and not pts_ and n_ in leaves:      # "ab Listemannstr. nach Alte Neustadt"
                            pts_ = [_all_platforms(start[0], start[1:3], platforms)]
                            if not spot_:              # where the trouble is, nobody says: behind that stop, on the clearly shorter side
                                spot_, lead = plannedway.behind(way, pts_[0])
                        res = plannedway.away(routesnap.tram_graph(net), way, spot_, lead, [*pts_, _all_platforms(goal_[0], goal_[1:3], platforms)]) if spot_ and (pts_ or not vias.get(n_)) else None
                        if res:
                            runs, lost = res
                            planned[k], cut[k], ends[k] = runs, [_thin(lost)], [_plain_stop(goal_[0])]
                            served[k] = plannedway.along(runs, way, platforms)
                            segs = list(zip(lost, lost[1:]))
                            skipped[k] = sorted(([n, *p] for n, p in known.items() if min(routesnap._seg_dist(p, a, b) for a, b in segs) < 75 and routesnap.dist(p, lost[0]) > 90),
                                                key=lambda x: min(range(len(lost)), key=lambda i: routesnap.dist(x[1:], lost[i])))
                            derived.append(k)
                            twin = lambda nm: ends[k][0].startswith(_plain_stop(nm) + ' (')      # the stop on the line beside the loop
                            served[k] = [x for x in served[k] if not twin(x[0])]
                            named = [n for n in named if n['name'] != ends[k][0] and not twin(n['name'])]
                            named.insert(0, {'name': ends[k][0], 'lat': goal_[1], 'lon': goal_[2]})
                        continue
                    if not over and newend.get(n_) and not listed:
                        targets = [e for e in noticestops.locate(newend[n_], {**stops, **tram_stops}) if e[1] is not None]
                        targets = [[re.sub(r'\s*\((Tram|Bus|Tram/Bus)\)$', '', e[0], flags=re.I), e[1], e[2]] for e in targets]
                        targets = [_right_platform(e, platforms, way) for e in targets]
                        for e in targets:              # trams end in the turning loop of that name, not at the stop on the line
                            loop = next(((n, p) for n, ps in platforms.items() for p in ps if n.startswith(e[0] + ' (') and routesnap.dist(p, e[1:3]) < 120), None)
                            if loop:
                                e[:] = [loop[0], loop[1][0], loop[1][1]]
                        site = plannedway._mid_of(shut) or [[p['lat'], p['lon']] for p in pins if all(p['label'] != e[0] for e in targets)] or area_pts
                        got = [(e, *plannedway.new_end(routesnap.tram_graph(net), way, e[1:3], site, avoid)) for e in targets]
                        got = [g for g in got if g[2]]
                        if not got or len(got) < len(newend[n_]):
                            continue
                        gone = min((g[2] for g in got), key=lambda c: plannedway._len(c[0]))    # two ends in turn: what neither reaches
                        cut[k], ends[k] = [_thin(g) for g in gone], [g[0][0] for g in got]
                        runs = [r for g in got for r in g[1]]
                        if runs:
                            planned[k] = runs
                            served[k] = plannedway.along(runs, way, platforms)
                        segs = [(a, b) for g in gone for a, b in zip(g, g[1:])]
                        skipped[k] = sorted(([n, *p] for n, p in known.items() if min(routesnap._seg_dist(p, a, b) for a, b in segs) < 75
                                             and routesnap.dist(p, gone[0][0]) > 90), key=lambda x: min(range(len(gone[0])), key=lambda i: routesnap.dist(x[1:], gone[0][i])))
                        derived.append(k)
                        named = [n for n in named if not any(e[0].startswith(n['name'] + ' (') and routesnap.dist([n['lat'], n['lon']], e[1:3]) < 120 for e in targets)]
                        for e in targets:
                            if all(n['name'] != e[0] for n in named):
                                named = [{'name': e[0], 'lat': e[1], 'lon': e[2]}] + named
                        if not pins:                   # only the part of town is known: the middle of the closed stretch
                            m = gone[0][len(gone[0]) // 2]
                            pins = [{'lat': m[0], 'lon': m[1], 'label': area, 'rough': True}]
                        continue
                    mine = [r for r in shut if way and any(routesnap._seg_dist(r[len(r) // 2], a, b) < 40 for w in way for a, b in zip(w, w[1:]))]
                    site = plannedway._mid_of(mine or shut) or [[p['lat'], p['lon']] for p in pins] or area_pts
                    if same.get(n_) and not over:
                        runs = plannedway.like(way, [s['pts'] for s in _fresh_shapes(lines.get('tram:' + same[n_]) or {})], site)
                    else:
                        fix = [next((_all_platforms(x[0], x[1:3], platforms) for x in noticestops.locate([nm], stops) if x[1] is not None), None) if nm else None
                               for nm in (noticestops.way_ends(it, _line_nums).get(n_) or (None, None))]
                        segs_ = [(a, b) for w in way for a, b in zip(w, w[1:])]
                        fix = [f if f and min(routesnap._seg_dist(p, a, b) for p in f for a, b in segs_) < 80 else None for f in fix]
                        runs = plannedway.plan(routesnap.tram_graph(net), way, over, avoid, site, tuple(fix), _turning_places(net)) if over else []
                        # every place the message names itself must lie on the way found - else it is not this way
                        table = {noticestops.norm(x) for v_ in noticestops._STRETCH.values() for x in v_}
                        on_ = segs_ + [(a, b) for r in runs for a, b in zip(r, r[1:])]
                        for x, ps in zip(noticestops.locate(vias.get(n_) or [], stops), over if not listed else []):
                            ps = ps['street'] if isinstance(ps, dict) else ps if isinstance(ps[0], (list, tuple)) else [ps]
                            if runs and noticestops.norm(x[0]) not in table and min(routesnap._seg_dist(p, a, b) for p in ps for a, b in on_) > 130:
                                runs = []
                    if not runs:
                        continue
                    goal, away = _heading(oneway, stops)
                    if goal:
                        runs = plannedway.headed(runs, way, goal, away)
                    planned[k] = runs
                    if not listed:
                        extra = plannedway.along(runs, way, platforms)
                        extra = [x for x in extra if not any(y[0].startswith(_plain_stop(x[0]) + ' (') and y[0] != x[0] and routesnap.dist(x[1:3], y[1:3]) < 150 for y in extra)]      # one stop under two names
                        if extra:
                            served[k] = extra
                            named = [n for n in named if not any(y[0].startswith(_plain_stop(n['name']) + ' (') and routesnap.dist([n['lat'], n['lon']], y[1:3]) < 150 for y in extra)]
                            derived.append(k)
                    lost = plannedway.beyond(way, runs, site) if site else []
                    if lost:                           # the line turns back, its end is not served
                        cut[k] = [_thin(g) for g in lost]
                        segs = [(a, b) for a, b in zip(lost[0], lost[0][1:])]
                        if not skipped.get(k):
                            skipped[k] = sorted(([n, *p] for n, p in known.items() if min(routesnap._seg_dist(p, a, b) for a, b in segs) < 75 and routesnap.dist(p, lost[0][0]) > 90),
                                                key=lambda x: min(range(len(lost[0])), key=lambda i: routesnap.dist(x[1:], lost[0][i])))
                            derived.append(k)
                    elif not skipped.get(k):
                        gone = plannedway.bypassed(way, runs, known)
                        if gone:
                            skipped[k] = gone
                            derived.append(k)
                except Exception as ex:
                    print(f"[WARN] Geplanter Weg {k}: {ex}")
            try:                                       # every stop at the platform where the line really passes
                for k in keys:
                    if not k.startswith('tram:'):
                        continue
                    new_ways = [r for r in (planned.get(k) or detour.get(k) or []) if len(r) > 1]
                    if served.get(k) and new_ways:
                        served[k] = [_right_platform(x, platforms, new_ways) for x in served[k]]
                    if skipped.get(k):
                        skipped[k] = [_right_platform(x, platforms, plannedway.main_ways([s['pts'] for s in _fresh_shapes(lines.get(k) or {})])) for x in skipped[k]]
                ways_ = [r for k in keys for r in (planned.get(k) or detour.get(k) or []) if len(r) > 1]
                usual_ = [w for k in keys if k.startswith('tram:') for w in plannedway.main_ways([s['pts'] for s in _fresh_shapes(lines.get(k) or {})])] if ways_ else []
                for n in named:                        # on the way round first, else on the normal way
                    row = [n['name'], n['lat'], n['lon']]
                    for ws in (ways_, usual_):
                        if ws:
                            row = _right_platform(row, platforms, ws)
                            if min(routesnap._seg_dist(row[1:3], a, b) for w in ws for a, b in zip(w, w[1:])) < 45:
                                break
                    n['lat'], n['lon'] = row[1:3]
            except Exception as ex:
                print(f"[WARN] Bahnsteige: {ex}")
        if not done and not pins and not closed:       # only a part of town is known: roughly there, on the way of the line
            try:
                area, area_pts = noticestops.district(it, stops)
            except Exception:
                area, area_pts = '', []
            segs = [(a, b) for k in keys if k.startswith('tram:') for s in _fresh_shapes(lines.get(k) or {}) for a, b in zip(s['pts'], s['pts'][1:])]
            on = [p for p in area_pts if segs and min(routesnap._seg_dist(p, a, b) for a, b in segs) < 80] or area_pts
            if on:
                mid = [sum(p[i] for p in on) / len(on) for i in (0, 1)]
                p = min(on, key=lambda q: routesnap.dist(q, mid))
                pins = [{'lat': p[0], 'lon': p[1], 'label': area, 'rough': True}]
        # a car on the track somewhere else than the closed street: the pin belongs there
        spot = next((n for n in named if closed and not (pins and str(pins[0].get('label')).startswith('zwischen ')) and _disruption_kind(it) in ('blocked', 'accident', 'parked')
                     and re.search(r'(?:gleis|unfall|haltestelle|bereich|höhe|am|an der)\s+(?:haltestelle\s+)?' + re.escape(n['name'].split('/')[0]),
                                   f"{it.get('title')}. {it.get('desc')}", re.I)), None)
        if spot:
            pins = [{'lat': spot['lat'], 'lon': spot['lon'], 'label': spot['name'], 'spot': True}]
        # other day trams that run through the very same place but are not mentioned
        also = []
        if any(k.startswith('tram:') for k in keys) and not done:     # a message about buses says nothing about the trams
            shut = [r for rs_ in closed.values() for r in rs_ if len(r) > 1]
            at = [[p['lat'], p['lon']] for p in pins if not p.get('rough') and (p.get('spot') or not shut)] + (plannedway._mid_of(shut) if shut else [])
            for k, e in sorted(lines.items(), key=lambda t: int(re.sub(r'\D', '', t[0]) or 0)):
                if not k.startswith('tram:') or _dfeed.is_night(k) or k in keys or not at or not (ahead or _runs_today(k)):
                    continue
                ways = plannedway.main_ways([s['pts'] for s in _fresh_shapes(e)])
                if any(routesnap._seg_dist(p, a, b) < 40 for p in at for w in ways for a, b in zip(w, w[1:])):
                    also.append(k)
        out.append({'split': split, 'slow': slow, 'net': whole, 'also': also, 'closedAt': [n for n, _ in noticestops.closed_stops(it, stops) if n in closed], 'planned': planned, 'oneway': oneway, 'derived': sorted(set(derived)), 'cut': cut, 'ends': ends, 'served': served, 'skipped': skipped, 'starts': begin.isoformat() if ahead else None,
                    'from': begin.isoformat() if begin else None, 'until': until.isoformat() if until else None,
                    'id': it.get('id'), 'title': it.get('title'), 'desc': (it.get('desc') or '')[:1500], 'time': it.get('time'),
                    'critical': bool(it.get('critical')), 'done': done, 'lines': keys, 'kind': _disruption_kind(it),
                    'detour': detour, 'closed': closed, 'stops': named, 'pins': pins})
    now = time.time()
    data = {'items': out, 'ts': int(now * 1000)}
    if keep:
        _disr_map_cache.update(ts=now if net.get('tracks') else now - 75, data=data)      # no tracks yet: look again soon
    return data


@app.route('/api/disruptions/map')
def api_disruptions_map():
    now = time.time()
    if _disr_map_cache['data'] and now - _disr_map_cache['ts'] < 90:
        return jsonify(_disr_map_cache['data'])
    if not _disr_map_lock.acquire(blocking=_disr_map_cache['data'] is None):
        return jsonify(_disr_map_cache['data'])        # somebody is at it already: the last one will do
    try:
        if _disr_map_cache['data'] and time.time() - _disr_map_cache['ts'] < 15:
            return jsonify(_disr_map_cache['data'])
        return _fresh_disruptions_map(now)
    finally:
        _disr_map_lock.release()


def _fresh_disruptions_map(now):
    items = _stats_worker['disr'] if now - _stats_worker['disr_ts'] < 150 else None
    if items is None:
        items = _current_disruptions()
    if items is None:
        return jsonify({'error': 'Verkehrsmelder nicht erreichbar', 'items': []}), 502
    return jsonify(_build_disruption_map(items))


def _disruptions_changed(before, after):
    """A message ended (gone or 'erledigt'): rebuild those lines' shapes from the live trips,
    so the map shows the normal route again instead of the old diversion."""
    if not before:
        return
    known = set(_line_shapes['lines'])
    ended = []
    now_ids = {a.get('id'): a for a in after}
    for b in before:
        a = now_ids.get(b.get('id'))
        if a is None or (_stats_mod._looks_done(a) and not _stats_mod._looks_done(b)):
            ended.extend(_disr_line_keys(b, known))
    if ended:
        with _line_shapes_lock:
            for k in set(ended):
                _line_shapes['lines'].pop(k, None)
        _disr_map_cache['ts'] = 0
        print(f"[INFO] Störung beendet – Linienwege neu: {sorted(set(ended))}")


# ---------------------------------------------------------------------------
# Störungen -> Discord (discord_feed.py): der eigene Bot holt sie ab, sonst springt der Webhook ein.
#   MVB_BOT_KEY         – selbst ausgedachter Schlüssel, derselbe steht in der .env des Bots
#   DISCORD_WEBHOOK_URL – Ersatzweg, wenn der Bot nicht antwortet
# ---------------------------------------------------------------------------
import discord_feed as _dfeed
import normalways
import noticestops
import plannedway
import usualway

_discord = _dfeed.Feed(lambda: _kv_get('discord:feed'), lambda st: _kv_set('discord:feed', st))
_tile_cache = {}


def _discord_on():
    return bool(os.environ.get('MVB_BOT_KEY') or os.environ.get('DISCORD_WEBHOOK_URL'))


def _discord_app_url():
    return PUBLIC_URL or 'https://mvb-app.onrender.com'


class _Tiles:
    """Grundkarte wie in der Live-Karte (Esri Canvas), mit kleinem Zwischenspeicher."""

    def __call__(self, layer, z, x, y):
        key = (layer, z, x, y)
        if key not in _tile_cache:
            name = 'Reference' if layer == 'labels' else 'Base'
            try:
                r = requests.get('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/'
                                 f'World_Light_Gray_{name}/MapServer/tile/{z}/{y}/{x}', timeout=6)
            except requests.RequestException:
                return None
            if r.status_code != 200:
                return None
            if len(_tile_cache) > 300:
                _tile_cache.clear()
            _tile_cache[key] = r.content
        return _tile_cache.get(key)

    def prefetch(self, wanted):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(lambda w: self(*w), wanted))


def _disruption_png(item, sample=False):
    """Kartenausschnitt zu einer Meldung (immer mit dem neuesten bekannten Linienweg)."""
    import disrimage
    fresh = next((i for i in (_disr_map_cache.get('data') or {}).get('items') or []
                  if i.get('id') == item.get('id') and not i.get('done')), None)
    item = fresh or item
    item = _dfeed.day_item(item) or item
    lines = {k: {'short': e.get('short'), 'type': e.get('type'), 'color': e.get('color'),
                 'shapes': [s['pts'] for s in _fresh_shapes(e)],
                 'stops': [[n, ll[0], ll[1]] for n, ll in (e.get('stops') or {}).items()]}
             for k, e in _with_osm(_known_lines(), item, _snap_network()).items() if not _dfeed.is_night(k)}
    # the OSM route counts as "normal" only while the live way really differs because of this message
    net = {'tram:' + ref: segs for ref, segs in _normal_lines(item.get('id'))[0].items()}
    regular = {k: net[k] for k in (item.get('detour') or {}) if net.get(k)}
    for k in item.get('lines') or []:                  # leave out odd runs (to the depot, on a holiday)
        if k.startswith('tram:') and k in lines and not (item.get('detour') or {}).get(k):
            lines[k]['shapes'] = plannedway.main_ways(lines[k]['shapes']) or lines[k]['shapes']
    return disrimage.render(item, lines, regular, tiles=_Tiles(), now=datetime.datetime.now(local_tz), sample=sample)


def _discord_meta():
    with _line_shapes_lock:
        return {k: {'short': e.get('short')} for k, e in _line_shapes['lines'].items()}


def _discord_observe(items, now):
    if _discord_on():
        try:
            _discord.observe([i for i in items if _dfeed.day_item(i)], now)      # day lines only
            _refresh_disrupted_lines(items, now)
        except Exception as ex:
            print(f"[WARN] Discord-Feed: {ex}")


def _discord_fallback():
    """Was der Bot nicht rechtzeitig geschickt hat, geht über den Webhook raus."""
    url = os.environ.get('DISCORD_WEBHOOK_URL')
    if not url:
        return
    try:
        for ev in _discord.overdue()[:5]:
            msg = _dfeed.message(ev, _discord_meta(), _discord_app_url())
            png = None
            if msg['image']:
                try:
                    png = _disruption_png(ev['item'])
                except Exception as ex:
                    print(f"[WARN] Störungsbild: {ex}")
            if not _dfeed.send_webhook(url, msg, png):
                break
            _discord.ack([ev['seq']], via='webhook')
    except Exception as ex:                             # never print the URL: it is a secret
        print(f"[WARN] Discord-Webhook: {type(ex).__name__}")


def _bot_ok():
    import hmac
    want = os.environ.get('MVB_BOT_KEY') or ''
    return bool(want) and hmac.compare_digest(want.encode(), (request.headers.get('X-Bot-Key') or '').encode())


def _png_response(item):
    try:
        png = _disruption_png(item)
    except Exception as ex:
        print(f"[WARN] Störungsbild: {ex}")
        return jsonify({'error': 'Bild konnte nicht erstellt werden'}), 500
    resp = app.response_class(png, mimetype='image/png')
    resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.route('/api/bot/stoerungen')
def bot_disruptions():
    if not _bot_ok():
        return jsonify({'error': 'nicht gefunden'}), 404
    meta, out = _discord_meta(), []
    for ev in _discord.pending():
        msg = _dfeed.message(ev, meta, _discord_app_url())
        out.append({'seq': ev['seq'], 'kind': ev['kind'], 'content': msg['content'], 'embed': msg['embed'],
                    'image': f"/api/bot/stoerungen/{ev['seq']}.png" if msg['image'] else None})
    return jsonify({'events': out})


@app.route('/api/bot/stoerungen/<int:seq>.png')
def bot_disruption_png(seq):
    ev = _discord.event(seq) if _bot_ok() else None
    return _png_response(ev['item']) if ev else (jsonify({'error': 'nicht gefunden'}), 404)


@app.route('/api/bot/stoerungen/ack', methods=['POST'])
def bot_disruptions_ack():
    if not _bot_ok():
        return jsonify({'error': 'nicht gefunden'}), 404
    seqs = (request.get_json(silent=True) or {}).get('seq') or []
    return jsonify({'ok': _discord.ack([s for s in seqs if isinstance(s, int)])})


_test_lock = threading.Lock()


@app.route('/api/bot/test', methods=['POST'])
def bot_test():
    """Eine erfundene Meldung durchspielen (Befehl /stoerung_test): gleicher Weg wie echte Meldungen,
    aber nichts wird gespeichert, gepostet oder in der App gezeigt."""
    if not _bot_ok():
        return jsonify({'error': 'nicht gefunden'}), 404
    body = request.get_json(silent=True) or {}
    title = str(body.get('title') or '').strip()[:200]
    desc = noticestops.spaced(str(body.get('desc') or '').strip()[:3000])
    if not title:
        return jsonify({'error': 'Titel fehlt'}), 400
    now = datetime.datetime.now(local_tz)
    raw = {'id': f'test-{int(time.time() * 1000)}', 'title': title, 'desc': desc or title, 'lines': [],
           'time': now.strftime('%d.%m.%Y, %H:%M Uhr'),
           'critical': any(w in f'{title} {desc}'.lower() for w in ('sperrung', 'ausfall', 'gesperrt', 'unfall'))}
    if not _test_lock.acquire(timeout=40):
        return jsonify({'error': 'Es läuft schon ein Test'}), 429
    try:
        it = _build_disruption_map([raw], keep=False)['items'][0]
        done = bool(it.get('done'))
        posted = bool(_dfeed.day_item(it)) and not done
        meta = {k: {'short': e.get('short')} for k, e in _known_lines().items()}
        msg = _dfeed.message({'kind': 'done' if done else 'new', 'item': it, 'ts': time.time()}, meta, _discord_app_url())
        png = None
        if msg['image']:
            import base64
            png = base64.b64encode(_disruption_png(it, sample=True)).decode()
        else:
            msg['embed'].pop('image', None)
        short = lambda ks: ', '.join(str((meta.get(k) or {}).get('short') or k.partition(':')[2]) for k in ks) or '–'
        trams = [k for k in it['lines'] if k.startswith('tram:')]
        understood = {
            'Linien': ('alle im Stadtgebiet' + (f" (dort: {short(it['lines'])})" if it['lines'] else '')) if it.get('net') else short(it['lines']),
            'Art': _dfeed.sign(it)[1],
            'Ort': ', '.join(dict.fromkeys([*it['closed'], *[p['label'] for p in it['pins'] if p.get('label')]])) or '–',
            'Fährt dort auch': short(it['also']),
            'Weg gefunden': short([k for k in it['lines'] if it['planned'].get(k) or it['detour'].get(k) or it['cut'].get(k)]),
            'Ohne neuen Weg': '–' if it['kind'] == 'delay' or it.get('slow') or noticestops.only_slow(it) else short([k for k in trams if not (it['planned'].get(k) or it['detour'].get(k) or it['cut'].get(k))]),
        }
        return jsonify({'content': msg['content'], 'embed': msg['embed'], 'png': png, 'posted': posted, 'understood': understood})
    except Exception as ex:
        print(f"[WARN] Störungstest: {type(ex).__name__}: {ex}")
        return jsonify({'error': f'{type(ex).__name__} beim Verarbeiten'}), 500
    finally:
        _test_lock.release()


_webhook_test = {'ts': 0.0}


def _webhook_test_picture():
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new('RGB', (960, 240), (34, 40, 60))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 14, 240), fill=(245, 158, 11))
    d.text((50, 62), 'TEST', font=ImageFont.load_default(56), fill=(255, 255, 255))
    d.text((50, 142), 'Der Ersatzweg funktioniert, auch mit Bild.', font=ImageFont.load_default(32), fill=(203, 213, 225))
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return buf.getvalue()


@app.route('/api/bot/webhook-test', methods=['POST'])
def bot_webhook_test():
    """Probemeldung über den Ersatzweg (Befehl /webhook_test). Die Adresse selbst wird nie ausgegeben."""
    if not _bot_ok():
        return jsonify({'error': 'nicht gefunden'}), 404
    url = (os.environ.get('DISCORD_WEBHOOK_URL') or '').strip()
    if not url:
        return jsonify({'ok': False, 'reason': 'missing'})
    if not re.match(r'https://(?:\w+\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d+/', url):
        return jsonify({'ok': False, 'reason': 'format'})
    if time.time() - _webhook_test['ts'] < 20:
        return jsonify({'ok': False, 'reason': 'wait'}), 429
    _webhook_test['ts'] = time.time()
    got = {}

    def post(u, **kw):                                  # wait=true: Discord answers with the message, so we learn the channel
        r = requests.post(u, params={'wait': 'true'}, **kw)
        got['status'] = r.status_code
        try:
            got['channel'] = str((r.json() or {}).get('channel_id') or '')
        except ValueError:
            pass
        return r
    msg = {'content': '', 'embed': {'title': '🧪 TEST · Ersatzweg', 'color': 0xF59E0B, 'image': {'url': 'attachment://stoerung.png'},
                                    'description': 'Das ist nur eine Probe, **keine echte Störung**. Hier kommen die Meldungen an, wenn der Bot mal ausfällt.'}}
    try:
        ok = _dfeed.send_webhook(url, msg, _webhook_test_picture(), post=post)
    except Exception as ex:                             # the text of the error may hold the address
        print(f"[WARN] Webhook-Test: {type(ex).__name__}")
        return jsonify({'ok': False, 'reason': 'network'})
    return jsonify({'ok': bool(ok), 'reason': None if ok else 'refused', 'status': got.get('status'), 'channel': got.get('channel') or None})


@app.route('/api/bot/aktuell')
def bot_current():
    """Alles, was gerade gilt (für den Befehl /stoerungen im Bot)."""
    if not _bot_ok():
        return jsonify({'error': 'nicht gefunden'}), 404
    data = _disr_map_cache.get('data')
    if not data:
        items = _current_disruptions()
        if items is None:
            return jsonify({'error': 'Verkehrsmelder nicht erreichbar'}), 502
        data = _build_disruption_map(items)
    meta, out = _discord_meta(), []
    for it in [i for i in data['items'] if not i.get('done') and _dfeed.day_item(i)][:10]:
        msg = _dfeed.message({'kind': 'new', 'item': it}, meta, _discord_app_url())
        out.append({'title': it.get('title'), 'embed': msg['embed'], 'image': f"/api/bot/karte/{it.get('id')}.png" if msg['image'] else None})
    return jsonify({'items': out})


@app.route('/api/bot/karte/<iid>.png')
def bot_current_png(iid):
    items = ((_disr_map_cache.get('data') or {}).get('items') or []) if _bot_ok() else []
    it = next((i for i in items if i.get('id') == iid), None)
    return _png_response(it) if it else (jsonify({'error': 'nicht gefunden'}), 404)


import admin as _admin
_admin.init(app, _sys.modules[__name__])

import fahrtenschreiber as _fts
_fts.init(app, _sys.modules[__name__])

import matchday as _matchday


def _matchday_get(url):
    r = requests.get(url, timeout=8, headers={'User-Agent': 'MagdeburgMobil/1.0'})
    r.raise_for_status()
    return r.json()


_last_match = _matchday.LastMatch(_matchday_get, load=lambda: _kv_get('club:lastmatch'),
                                  save=lambda v: _kv_set('club:lastmatch', v))


@app.route('/api/club/last-match')
def club_last_match():
    """Last result and next fixture of the club (Blau-Weiß design); null when nothing is known."""
    v = _last_match.get() or {}
    resp = jsonify({'match': v.get('match'), 'next': v.get('next')})
    resp.headers['Cache-Control'] = 'public, max-age=60'
    return resp

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    print("=" * 60)
    print("  MVB Magdeburg Transit Backend")
    print(f"  NASA client: {'OK' if nasa_client else 'UNAVAILABLE'}")
    print(f"  OEBB client: {'OK' if oebb_client else 'UNAVAILABLE'}")
    print(f"  Starting on http://0.0.0.0:{port}")
    print("=" * 60)
    app.run(host='0.0.0.0', port=port, debug=True, use_reloader=False)
