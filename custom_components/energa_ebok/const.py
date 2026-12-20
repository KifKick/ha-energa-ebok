"""Constants for the Energa Obrót eBOK integration."""

DOMAIN = "energa_ebok"

# Integrations reading the meter at the DSO (Mój Licznik, Energa-Operator).
# Per-meter entities of this integration join their device when it exists,
# and the account device shares its identifiers, so HA links the two.
# - energa_mobile (ergo5, "Energa My Meter API"): identifier = meter number,
#   PPE in the device model ("PPE: 5902...")
# - energa_my_meter (thedeemling, "Mój licznik - Energa Operator"):
#   identifier = PPE, PPE also in the device name ("... (PPE 5902...)")
ENERGA_MOBILE_DOMAIN = "energa_mobile"
ENERGA_MY_METER_DOMAIN = "energa_my_meter"
METER_DOMAINS = (ENERGA_MOBILE_DOMAIN, ENERGA_MY_METER_DOMAIN)

# Options. Invoices come once a month, so hourly polling is plenty.
CONF_UPDATE_INTERVAL = "update_interval"  # minutes
DEFAULT_UPDATE_INTERVAL = 60
MIN_UPDATE_INTERVAL = 15
MAX_UPDATE_INTERVAL = 720

# Agreements and the bank account change rarely.
DETAILS_REFRESH_HOURS = 6

# Invoices and payments are fetched for this many days back: the calendar
# shows paid invoices too, and the 12-month price average needs a year.
HISTORY_DAYS = 3 * 366

CONF_CALENDAR = "calendar"
CONF_SHOW_PAID = "show_paid"

# Time zones of the meter as eBOK names them on invoices.
ZONE_NAMES = {
    "CALDOB": "całodobowa",
    "DZIEN": "dzienna",
    "NOC": "nocna",
    "SZCZYT": "szczytowa",
    "POZASZCZYT": "pozaszczytowa",
}
