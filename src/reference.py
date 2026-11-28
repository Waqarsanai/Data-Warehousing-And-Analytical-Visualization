"""Static reference data used to enrich conformed dimensions."""

AIRLINE_NAMES = {
    "AA": "American Airlines", "AS": "Alaska Airlines", "B6": "JetBlue Airways",
    "DL": "Delta Air Lines", "F9": "Frontier Airlines", "G4": "Allegiant Air",
    "HA": "Hawaiian Airlines", "NK": "Spirit Airlines", "UA": "United Airlines",
    "WN": "Southwest Airlines", "OO": "SkyWest Airlines", "YX": "Republic Airways",
    "MQ": "Envoy Air", "9E": "Endeavor Air", "OH": "PSA Airlines", "YV": "Mesa Airlines",
    "QX": "Horizon Air", "EV": "ExpressJet", "ZW": "Air Wisconsin", "C5": "CommuteAir",
    "G7": "GoJet Airlines", "PT": "Piedmont Airlines", "VX": "Virgin America", "US": "US Airways",
}

# NOAA NCEI U.S. climate regions
_REGIONS = {
    "Northeast": "CT DE ME MD MA NH NJ NY PA RI VT DC",
    "Upper Midwest": "IA MI MN WI",
    "Ohio Valley": "IL IN KY MO OH TN WV",
    "Southeast": "AL FL GA NC SC VA",
    "Northern Rockies & Plains": "MT NE ND SD WY",
    "South": "AR KS LA MS OK TX",
    "Southwest": "AZ CO NM UT",
    "Northwest": "ID OR WA",
    "West": "CA NV",
    "Alaska": "AK",
    "Hawaii": "HI",
    "US Territories": "PR VI GU AS MP",
}
STATE_CLIMATE_REGION = {st: region for region, states in _REGIONS.items() for st in states.split()}

# Primary IANA timezone per state (fallback when the airport master has none)
_TZ = {
    "America/New_York": "CT DE DC FL GA KY ME MD MA NH NJ NY NC OH PA RI SC VT VA WV",
    "America/Chicago": "AL AR IL IA KS LA MN MS MO NE ND OK SD TN TX WI",
    "America/Denver": "CO MT NM UT WY",
    "America/Boise": "ID",
    "America/Phoenix": "AZ",
    "America/Los_Angeles": "CA NV OR WA",
    "America/Detroit": "MI",
    "America/Indiana/Indianapolis": "IN",
    "America/Anchorage": "AK",
    "Pacific/Honolulu": "HI",
    "America/Puerto_Rico": "PR",
    "America/St_Thomas": "VI",
    "Pacific/Guam": "GU",
}
STATE_TZ = {st: tz for tz, states in _TZ.items() for st in states.split()}

# Airports located on an ocean / gulf / large bay shoreline
COASTAL_IATA = set(
    "JFK LGA EWR BOS MIA FLL TPA SFO OAK SJC LAX SAN LGB SNA SEA HNL OGG KOA LIH ANC JNU "
    "MSY GPT CHS SAV JAX PBI RSW SRQ PNS MOB GLS HOU CRP BWI DCA ORF PVD PWM SJU STT".split()
)
