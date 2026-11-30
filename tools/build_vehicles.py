"""
Builds resources/vehicles.json, the make/model list behind the quiz's vehicle suggestions.

Pulls models from NHTSA's free vPIC API (no key needed) for the makes people actually drive,
keeping only cars, trucks, and SUVs/minivans (vPIC calls those "MPV"), so no motorcycles or trailers.
Run it again once a year to pick up the new model year:

    python tools/build_vehicles.py

NHTSA blocks you for a while if you send requests too fast, so this goes one request at a time
and saves its progress in tools/.vpic-cache.json. If it gets blocked it stops; wait 30-60 minutes
and run it again, and it picks up where it left off. Delete the cache file to start fresh.

Output shape (same as the quiz expects):
    { "Honda": [["Accord", [1990, 2027]], ["Passport", [1994, 2002], [2019, 2027]], ...], ... }
"""
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date
from pathlib import Path

FIRST_YEAR = 1990
LAST_YEAR = date.today().year + 1  # next year's models go on sale in the fall

# vPIC matches vehicle types by partial name. "multipurpose" = SUVs and minivans.
VEHICLE_TYPES = ["car", "truck", "multipurpose"]

# Display name -> search term sent to vPIC. Results are kept only when vPIC's make name
# matches the display name (ignoring case, spaces and dashes), so look-alike makes get dropped.
MAKES = {
    "Acura": "acura", "Alfa Romeo": "alfa romeo", "Aston Martin": "aston martin", "Audi": "audi",
    "Bentley": "bentley", "BMW": "bmw", "Buick": "buick", "Cadillac": "cadillac",
    "Chevrolet": "chevrolet", "Chrysler": "chrysler", "Dodge": "dodge", "Ferrari": "ferrari",
    "Fiat": "fiat", "Ford": "ford", "Genesis": "genesis", "GMC": "gmc", "Honda": "honda",
    "Hummer": "hummer", "Hyundai": "hyundai", "Infiniti": "infiniti", "Isuzu": "isuzu",
    "Jaguar": "jaguar", "Jeep": "jeep", "Kia": "kia", "Lamborghini": "lamborghini",
    "Land Rover": "land rover", "Lexus": "lexus", "Lincoln": "lincoln", "Lotus": "lotus",
    "Lucid": "lucid", "Maserati": "maserati", "Mazda": "mazda", "McLaren": "mclaren",
    "Mercedes-Benz": "mercedes", "Mercury": "mercury", "Mini": "mini", "Mitsubishi": "mitsubishi",
    "Nissan": "nissan", "Oldsmobile": "oldsmobile", "Plymouth": "plymouth", "Polestar": "polestar",
    "Pontiac": "pontiac", "Porsche": "porsche", "Ram": "ram", "Rivian": "rivian",
    "Rolls-Royce": "rolls", "Saab": "saab", "Saturn": "saturn", "Scion": "scion", "Smart": "smart",
    "Subaru": "subaru", "Suzuki": "suzuki", "Tesla": "tesla", "Toyota": "toyota",
    "Volkswagen": "volkswagen", "Volvo": "volvo",
}

# Commercial and fleet entries vPIC mixes in (hearses, motorhome chassis, heavy-truck codes like
# Ford "LT9513"). Real pickups like F-150 through F-750 and Silverado HD are kept.
JUNK_MODEL = re.compile(
    r"incomplete|chassis|cutaway|hearse|limo|motorhome|recreational vehicle|\bcab\b|armou?red"
    r"|roll royce|park ward|conventional|forward control|hi-cube|^'|^[a-z]{1,4}[5-9]\d{3}$|^lp?s?1\d{3}$",
    re.IGNORECASE,
)

API = "https://vpic.nhtsa.dot.gov/api/vehicles/GetModelsForMakeYear/make/{make}/{filter}?format=json"
REQUEST_GAP = 0.5  # seconds between requests
HERE = Path(__file__).resolve().parent
CACHE = HERE / ".vpic-cache.json"
OUT = HERE.parent / "resources" / "vehicles.json"


class Blocked(Exception):
    pass


def norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def fetch(make, filter_path):
    """Model names vPIC lists for one make, keeping only rows whose make really is that make."""
    url = API.format(make=urllib.parse.quote(MAKES[make]), filter=filter_path)
    request = urllib.request.Request(url, headers={"User-Agent": "CleanShineDetailing-vehicle-list/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as resp:
                rows = json.load(resp)["Results"]
            return sorted({" ".join(r["Model_Name"].split()) for r in rows
                           if norm(r["Make_Name"]) == norm(make) and r["Model_Name"].strip()})
        except urllib.error.HTTPError as err:
            if err.code in (403, 429):
                raise Blocked from err
            error = err
        except (urllib.error.URLError, TimeoutError) as err:
            error = err
        time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"{make} {filter_path}: {error}")


def tidy_name(name):
    """vPIC shouts some names ("IMPULSE"); soften long all-caps words but keep badges like GT, MDX, F-PACE."""
    return " ".join(w.capitalize() if w.isalpha() and w.isupper() and len(w) >= 5 else w for w in name.split())


def to_ranges(years):
    ranges = []
    for y in sorted(years):
        if ranges and y == ranges[-1][1] + 1:
            ranges[-1][1] = y
        else:
            ranges.append([y, y])
    return ranges


def main():
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}

    # 1. Which model names are cars, trucks or SUVs (one call per make and type, all years at once).
    # 2. Which years each model was sold (one call per make and year, all types at once).
    # Keeping only names from step 1 drops motorcycles, trailers and the like from step 2.
    jobs = [(m, f"vehicletype/{t}") for m in MAKES for t in VEHICLE_TYPES]
    jobs += [(m, f"modelyear/{y}") for m in MAKES for y in range(FIRST_YEAR, LAST_YEAR + 1)]
    todo = [job for job in jobs if "|".join(job) not in cache]
    print(f"{len(jobs) - len(todo)} of {len(jobs)} lookups already saved, {len(todo)} to go "
          f"(about {round(len(todo) * (REQUEST_GAP + 0.3) / 60)} min)", flush=True)

    try:
        for i, (make, filter_path) in enumerate(todo, 1):
            cache[f"{make}|{filter_path}"] = fetch(make, filter_path)
            if i % 50 == 0 or i == len(todo):
                CACHE.write_text(json.dumps(cache), encoding="utf-8")
                print(f"  {i}/{len(todo)}", flush=True)
            time.sleep(REQUEST_GAP)
    except Blocked:
        CACHE.write_text(json.dumps(cache), encoding="utf-8")
        print("NHTSA is blocking requests right now (rate limit). Progress is saved.\n"
              "Wait 30-60 minutes, then run this again to pick up where it left off.")
        return 1

    out = {}
    for make in sorted(MAKES, key=str.lower):
        allowed = {name.lower(): name for t in VEHICLE_TYPES for name in cache[f"{make}|vehicletype/{t}"]
                   if not JUNK_MODEL.search(name)}
        years = defaultdict(set)
        for y in range(FIRST_YEAR, LAST_YEAR + 1):
            for name in cache[f"{make}|modelyear/{y}"]:
                if name.lower() in allowed:
                    years[name.lower()].add(y)
        out[make] = [[tidy_name(allowed[key]), *to_ranges(ys)] for key, ys in years.items()]

    # vPIC files Scion under Toyota as "Scion tC", "Scion xB"... Give Scion its own make.
    scion = [row for row in out["Toyota"] if row[0].startswith("Scion ")]
    out["Toyota"] = [row for row in out["Toyota"] if not row[0].startswith("Scion ")]
    out["Scion"] = [[row[0][len("Scion "):], *row[1:]] for row in scion]

    for make in out:
        out[make].sort(key=lambda row: row[0].lower())

    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    total = sum(len(v) for v in out.values())
    print(f"Wrote {OUT} ({OUT.stat().st_size // 1024} KB, {len(out)} makes, {total} models)")
    empty = [m for m, v in out.items() if not v]
    if empty:
        print("No models found for:", ", ".join(empty))
    return 0


if __name__ == "__main__":
    sys.exit(main())
