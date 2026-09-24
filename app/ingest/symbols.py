"""POI icon set = Garmin waypoint symbols.

The keys are Garmin's ``<sym>`` names, so exported GPX files show the right symbol on Garmin
devices, BaseCamp and in Locus. Garmin's artwork is proprietary; the map draws each symbol
with a Material Icons glyph instead.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Symbol:
    key: str  # Garmin <sym> name
    label: str  # German UI label
    glyph: str  # Material Icons ligature


SYMBOLS = [
    Symbol("Waypoint", "Wegpunkt", "place"),
    Symbol("Flag, Blue", "Flagge", "flag"),
    Symbol("Pin, Blue", "Stecknadel", "push_pin"),
    Symbol("Summit", "Gipfel", "landscape"),
    Symbol("Trail Head", "Ausgangspunkt", "hiking"),
    Symbol("Parking Area", "Parkplatz", "local_parking"),
    Symbol("Lodging", "Hütte / Unterkunft", "cabin"),
    Symbol("Campground", "Zeltplatz", "holiday_village"),
    Symbol("Restaurant", "Einkehr", "restaurant"),
    Symbol("Bar", "Bar", "local_bar"),
    Symbol("Drinking Water", "Trinkwasser", "water_drop"),
    Symbol("Water Source", "Quelle / Gewässer", "water"),
    Symbol("Scenic Area", "Aussicht", "visibility"),
    Symbol("Picnic Area", "Rastplatz", "deck"),
    Symbol("Restroom", "WC", "wc"),
    Symbol("Information", "Information", "info"),
    Symbol("Church", "Kirche / Kapelle", "church"),
    Symbol("Ground Transportation", "Bus", "directions_bus"),
    Symbol("Train", "Bahn", "train"),
    Symbol("Bike Trail", "Radweg", "pedal_bike"),
    Symbol("Skiing Area", "Skigebiet", "downhill_skiing"),
    Symbol("Swimming Area", "Baden", "pool"),
    Symbol("Forest", "Wald", "forest"),
    Symbol("Residence", "Zuhause", "home"),
    Symbol("Shopping Center", "Einkaufen", "shopping_cart"),
    Symbol("Gas Station", "Tankstelle", "local_gas_station"),
    Symbol("Medical Facility", "Arzt / Klinik", "local_hospital"),
    Symbol("Danger Area", "Gefahr", "warning"),
]
BY_KEY = {s.key.casefold(): s for s in SYMBOLS}
DEFAULT_SYMBOL = "Waypoint"

# raw values from Locus icon paths, other apps and free text -> Garmin symbol; first hit wins
_KEYWORDS = [
    (("summit", "peak", "gipfel", "mountain"), "Summit"),
    (("trailhead", "trail head", "ausgangspunkt"), "Trail Head"),
    (("parking", "parkplatz"), "Parking Area"),
    (("hut", "huette", "hütte", "lodging", "hotel", "shelter", "alpine", "hostel"), "Lodging"),
    (("camp", "zelt", "tent"), "Campground"),
    (("drinking", "trinkwasser", "brunnen", "fountain"), "Drinking Water"),
    (("restaurant", "food", "gasthof", "cafe", "biergarten", "beer", "einkehr"), "Restaurant"),
    (("spring", "quelle", "water", "lake"), "Water Source"),
    (("bar", "pub"), "Bar"),
    (("view", "scenic", "aussicht", "photo", "foto"), "Scenic Area"),
    (("picnic", "rast", "bench"), "Picnic Area"),
    (("toilet", "restroom", "wc"), "Restroom"),
    (("info",), "Information"),
    (("church", "chapel", "kirche", "kapelle"), "Church"),
    (("bus", "tram"), "Ground Transportation"),
    (("train", "rail", "bahn", "station"), "Train"),
    (("bike", "bicycle", "cycle"), "Bike Trail"),
    (("ski",), "Skiing Area"),
    (("swim", "bad", "beach"), "Swimming Area"),
    (("forest", "wald", "tree"), "Forest"),
    (("home", "house", "residence"), "Residence"),
    (("shop", "store", "supermarket"), "Shopping Center"),
    (("fuel", "gas station", "tankstelle"), "Gas Station"),
    (("hospital", "doctor", "medical", "pharmacy"), "Medical Facility"),
    (("danger", "warning", "achtung"), "Danger Area"),
    (("flag",), "Flag, Blue"),
    (("pin",), "Pin, Blue"),
]


def map_symbol(*raw: str | None) -> str:
    """Garmin symbol for raw sym/icon/type/name values (tried in order)."""
    for value in raw:
        if value and value.strip().casefold() in BY_KEY:
            return BY_KEY[value.strip().casefold()].key
    for value in raw:
        if not value:
            continue
        low = value.casefold()
        for keywords, key in _KEYWORDS:
            if any(k in low for k in keywords):
                return key
    return DEFAULT_SYMBOL


def glyph(key: str | None) -> str:
    return BY_KEY.get((key or DEFAULT_SYMBOL).casefold(), BY_KEY["waypoint"]).glyph
