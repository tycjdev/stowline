"""GS1 helpers: GTIN check digits and GS1-128 / DataMatrix element strings.

A scanner sends either the human-readable form "(01)04801234567893(17)271231(10)LOT42" or the raw
form "0104801234567893172712311 0LOT42" where variable-length fields end with the GS character
(ASCII 29). Both are understood. Symbology identifiers such as "]C1" or "]d2" are ignored.
"""

import calendar
import re
from datetime import date

GS = "\x1d"

# AI -> (name, fixed length of the data or None when variable, max length)
_FIXED = {
    "00": ("sscc", 18), "01": ("gtin", 14), "02": ("content_gtin", 14),
    "11": ("production_date", 6), "12": ("due_date", 6), "13": ("pack_date", 6),
    "15": ("best_before", 6), "16": ("sell_by", 6), "17": ("expiry", 6), "20": ("variant", 2),
}
_VARIABLE = {
    "10": ("lot", 20), "21": ("serial", 20), "22": ("cpv", 20), "30": ("count", 8), "37": ("content_count", 8),
    "240": ("additional_id", 30), "241": ("customer_part", 30), "250": ("secondary_serial", 30),
    "400": ("order_number", 30), "401": ("consignment", 30), "403": ("routing", 30), "420": ("ship_to_postal", 20),
}
# Measures: 4-digit AI, last digit = decimals, 6 digits of data.
_MEASURES = {"310": "net_weight_kg", "330": "gross_weight_kg", "311": "length_m", "312": "width_m",
             "313": "height_m", "315": "net_volume_l"}
# Fixed-length 13-digit GLN AIs.
_GLN = {"410": "ship_to_gln", "411": "bill_to_gln", "412": "purchased_from_gln", "413": "ship_for_gln", "414": "location_gln"}
_DATES = {"production_date", "due_date", "pack_date", "best_before", "sell_by", "expiry"}


def check_digit(body: str) -> int:
    """GS1 mod-10 check digit for the digits before it."""
    total = 0
    for i, ch in enumerate(reversed(body)):
        total += int(ch) * (3 if i % 2 == 0 else 1)
    return (10 - total % 10) % 10


def valid_gtin(code: str) -> bool:
    return bool(re.fullmatch(r"\d{8}|\d{12}|\d{13}|\d{14}", code or "")) and check_digit(code[:-1]) == int(code[-1])


def normalize_gtin(code: str) -> str:
    """GTIN-8/12/13/14 -> the 14-digit form used for storage and matching."""
    return code.zfill(14)


def with_check_digit(body: str) -> str:
    return body + str(check_digit(body))


def valid_sscc(code: str) -> bool:
    return bool(re.fullmatch(r"\d{18}", code or "")) and check_digit(code[:-1]) == int(code[-1])


def _date(yymmdd: str) -> date | None:
    try:
        yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:])
        year = 2000 + yy if yy < 50 else 1900 + yy
        if dd == 0:  # GS1: day 00 means the last day of the month
            dd = calendar.monthrange(year, mm)[1]
        return date(year, mm, dd)
    except ValueError:
        return None


def _store(out: dict, name: str, value: str) -> None:
    if name in _DATES:
        out[name] = _date(value)
    elif name in ("count", "content_count"):
        out[name] = int(value)
    else:
        out[name] = value


def _parse_parenthesised(s: str) -> dict:
    out: dict = {}
    for ai, value in re.findall(r"\((\d{2,4})\)([^(]*)", s):
        if ai[:3] in _MEASURES and len(ai) == 4:
            out[_MEASURES[ai[:3]]] = int(value) / 10 ** int(ai[3])
        elif ai in _FIXED:
            _store(out, _FIXED[ai][0], value)
        elif ai in _VARIABLE:
            _store(out, _VARIABLE[ai][0], value)
        elif ai in _GLN:
            out[_GLN[ai]] = value
        else:
            out.setdefault("unknown", {})[ai] = value
    return out


def _parse_raw(s: str) -> dict:
    out: dict = {}
    i = 0
    while i < len(s):
        if s[i] == GS:
            i += 1
            continue
        two, three = s[i:i + 2], s[i:i + 3]
        if three in _MEASURES and i + 4 <= len(s) and s[i + 3].isdigit():
            dec = int(s[i + 3])
            out[_MEASURES[three]] = int(s[i + 4:i + 10]) / 10 ** dec
            i += 10
        elif three in _GLN:
            out[_GLN[three]] = s[i + 3:i + 16]
            i += 16
        elif three in _VARIABLE:
            end = s.find(GS, i + 3)
            end = len(s) if end < 0 else end
            _store(out, _VARIABLE[three][0], s[i + 3:end])
            i = end
        elif two in _FIXED:
            name, n = _FIXED[two]
            _store(out, name, s[i + 2:i + 2 + n])
            i += 2 + n
        elif two in _VARIABLE:
            end = s.find(GS, i + 2)
            end = len(s) if end < 0 else end
            _store(out, _VARIABLE[two][0], s[i + 2:end])
            i = end
        else:
            raise ValueError(f"Unknown GS1 application identifier at position {i + 1}")
    return out


def parse(scan: str) -> dict | None:
    """Return the GS1 fields found in a scanned string, or None when it is not a GS1 element string."""
    s = (scan or "").strip()
    s = re.sub(r"^\][A-Za-z]\d", "", s)  # symbology identifier
    if not s:
        return None
    if s.startswith("("):
        out = _parse_parenthesised(s)
    elif GS in s or (s[:2] in ("00", "01", "02") and len(s) > 14 and s[2:].split(GS)[0][:1].isdigit()):
        try:
            out = _parse_raw(s)
        except (ValueError, IndexError):
            return None
    else:
        return None
    if not out or "unknown" in out and len(out) == 1:
        return None
    if "gtin" in out and not valid_gtin(out["gtin"]):
        out["gtin_invalid"] = True
    if "sscc" in out and not valid_sscc(out["sscc"]):
        out["sscc_invalid"] = True
    return out
