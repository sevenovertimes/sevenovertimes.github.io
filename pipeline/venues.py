"""
Canonical Venue Identity & Rename Registry for SevenOvertimes (2008-Present).

Unifies historical venue renames, naming-rights transitions, and spelling variants
of the SAME physical building under a single stable `vid` (venue ID), while keeping
distinct physical buildings (and same-name arenas in different cities like
Assembly Hall IN vs IL, Ford Center IN vs OK, Wells Fargo Arena AZ vs IA) separate.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass

# Normalize full state names found in 2015-2020 ESPN venue strings to 2-letter USPS codes
_STATE_FULL_TO_ABBR: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "district of columbia": "DC", "florida": "FL", "georgia": "GA", "hawaii": "HI",
    "idaho": "ID", "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY", "puerto rico": "PR",
    "virgin islands": "VI", "u.s. virgin islands": "VI",
}
_VALID_US_STATES = set(_STATE_FULL_TO_ABBR.values())

_STATE_NAMES_RE = "|".join(sorted(_STATE_FULL_TO_ABBR.keys(), key=len, reverse=True))
_PAREN_LOC_RE = re.compile(
    rf"\s*\(([^()]+?),\s*([A-Z]{{2}}|{_STATE_NAMES_RE}|Bahamas|Canada|Mexico|England|Ireland|Germany|France|Japan|China|Italy|Spain|Australia|Cayman Islands|Jamaica|Puerto Rico|Virgin Islands|Ontario|Quebec|British Columbia)\)\s*$",
    re.IGNORECASE,
)
# Trailing disambiguation parentheticals ESPN appends to venue names like "(OH)", "(AZ)", "(Navy)"
_TRAILING_QUAL_RE = re.compile(
    r"\s*\((?:[A-Z]{2}|Dallas|Abilene|Binghamton|Navy|Rider|Indiana|Villanova|UC Davis|Elon University|San Jose St\.?|Vandy|Vanderbilt|Houston|Dover|Historic NBA)\)\s*$",
    re.IGNORECASE,
)

# Canonical NBA arena tags (keyed by canonical venue ID)
NBA_ARENA_BY_ID: dict[str, str] = {
    "madison-square-garden": "New York Knicks (NBA)",
    "barclays-center": "Brooklyn Nets (NBA)",
    "td-garden": "Boston Celtics (NBA)",
    "xfinity-mobile-arena": "Philadelphia 76ers (NBA)",
    "scotiabank-arena": "Toronto Raptors (NBA)",
    "united-center": "Chicago Bulls (NBA)",
    "rocket-mortgage-fieldhouse": "Cleveland Cavaliers (NBA)",
    "little-caesars-arena": "Detroit Pistons (NBA)",
    "gainbridge-fieldhouse": "Indiana Pacers (NBA)",
    "fiserv-forum": "Milwaukee Bucks (NBA)",
    "state-farm-arena": "Atlanta Hawks (NBA)",
    "spectrum-center": "Charlotte Hornets (NBA)",
    "kaseya-center": "Miami Heat (NBA)",
    "kia-center": "Orlando Magic (NBA)",
    "capital-one-arena": "Washington Wizards (NBA)",
    "ball-arena": "Denver Nuggets (NBA)",
    "target-center": "Minnesota Timberwolves (NBA)",
    "paycom-center": "Oklahoma City Thunder (NBA)",
    "moda-center": "Portland Trail Blazers (NBA)",
    "delta-center": "Utah Jazz (NBA)",
    "chase-center": "Golden State Warriors (NBA)",
    "crypto-com-arena": "Los Angeles Lakers (NBA)",
    "intuit-dome": "LA Clippers (NBA)",
    "footprint-center": "Phoenix Suns (NBA)",
    "golden-1-center": "Sacramento Kings (NBA)",
    "american-airlines-center": "Dallas Mavericks (NBA)",
    "toyota-center": "Houston Rockets (NBA)",
    "fedexforum": "Memphis Grizzlies (NBA)",
    "smoothie-king-center": "New Orleans Pelicans (NBA)",
    "frost-bank-center": "San Antonio Spurs (NBA)",
    "oracle-arena": "Historic NBA Arena",
    "palace-of-auburn-hills": "Historic NBA Arena",
    "bmo-harris-bradley-center": "Historic NBA Arena",
    "sleep-train-arena": "Historic NBA Arena",
    "climate-pledge-arena": "Historic NBA Arena (KeyArena)",
}


@dataclass(frozen=True)
class CanonicalVenueDef:
    vid: str
    name: str
    city: str
    aliases: tuple[str, ...]
    states: tuple[str, ...] = ()
    team_ids: tuple[str, ...] = ()


# Curated physical-building canonical definitions:
# Each entry represents ONE physical arena/stadium across all renames, naming-rights deals,
# and ESPN/SQL spelling variants. Distinct physical buildings (e.g. Frank Erwin Center vs Moody Center,
# Ferrell Center vs Foster Pavilion, Freedom Hall vs KFC Yum! Center, H&PE Arena vs Fertitta Center)
# are intentionally kept separate.
CANONICAL_VENUE_DEFS: tuple[CanonicalVenueDef, ...] = (
    # --- NBA & Major Pro / Neutral / NCAA Tournament Venues ---
    CanonicalVenueDef("madison-square-garden", "Madison Square Garden", "New York, NY", ("Madison Square Garden",)),
    CanonicalVenueDef("barclays-center", "Barclays Center", "Brooklyn, NY", ("Barclays Center",)),
    CanonicalVenueDef("td-garden", "TD Garden", "Boston, MA", ("TD Garden", "TD Banknorth Garden")),
    CanonicalVenueDef("xfinity-mobile-arena", "Xfinity Mobile Arena", "Philadelphia, PA", ("Xfinity Mobile Arena", "Wells Fargo Center", "Wachovia Center")),
    CanonicalVenueDef("scotiabank-arena", "Scotiabank Arena", "Toronto, ON", ("Scotiabank Arena", "Air Canada Centre")),
    CanonicalVenueDef("united-center", "United Center", "Chicago, IL", ("United Center",)),
    CanonicalVenueDef("rocket-mortgage-fieldhouse", "Rocket Mortgage FieldHouse", "Cleveland, OH", ("Rocket Mortgage FieldHouse", "Rocket Arena", "Quicken Loans Arena")),
    CanonicalVenueDef("little-caesars-arena", "Little Caesars Arena", "Detroit, MI", ("Little Caesars Arena",)),
    CanonicalVenueDef("gainbridge-fieldhouse", "Gainbridge Fieldhouse", "Indianapolis, IN", ("Gainbridge Fieldhouse", "Bankers Life Fieldhouse", "Conseco Fieldhouse")),
    CanonicalVenueDef("fiserv-forum", "Fiserv Forum", "Milwaukee, WI", ("Fiserv Forum",)),
    CanonicalVenueDef("bmo-harris-bradley-center", "BMO Harris Bradley Center", "Milwaukee, WI", ("BMO Harris Bradley Center", "BMO Harris Bradley Center (Historic NBA)", "Bradley Center")),
    CanonicalVenueDef("state-farm-arena", "State Farm Arena", "Atlanta, GA", ("State Farm Arena", "Philips Arena")),
    CanonicalVenueDef("spectrum-center", "Spectrum Center", "Charlotte, NC", ("Spectrum Center", "Time Warner Cable Arena", "Charlotte Bobcats Arena")),
    CanonicalVenueDef("kaseya-center", "Kaseya Center", "Miami, FL", ("Kaseya Center", "Miami-Dade Arena", "FTX Arena", "AmericanAirlines Arena", "American Airlines Arena")),
    CanonicalVenueDef("kia-center", "Kia Center", "Orlando, FL", ("Kia Center", "Amway Center")),
    CanonicalVenueDef("capital-one-arena", "Capital One Arena", "Washington, DC", ("Capital One Arena", "Verizon Center")),
    CanonicalVenueDef("ball-arena", "Ball Arena", "Denver, CO", ("Ball Arena", "Pepsi Center")),
    CanonicalVenueDef("target-center", "Target Center", "Minneapolis, MN", ("Target Center",)),
    CanonicalVenueDef("paycom-center", "Paycom Center", "Oklahoma City, OK", ("Paycom Center", "Chesapeake Energy Arena", "Oklahoma City Arena", "Ford Center"), states=("OK",)),
    CanonicalVenueDef("ford-center-evansville", "Ford Center", "Evansville, IN", ("Ford Center",), states=("IN",), team_ids=("339",)),
    CanonicalVenueDef("moda-center", "Moda Center", "Portland, OR", ("Moda Center", "Rose Garden", "Rose Garden Arena")),
    CanonicalVenueDef("delta-center", "Delta Center", "Salt Lake City, UT", ("Delta Center", "Vivint Arena", "Vivint Smart Home Arena", "EnergySolutions Arena")),
    CanonicalVenueDef("chase-center", "Chase Center", "San Francisco, CA", ("Chase Center",)),
    CanonicalVenueDef("oracle-arena", "Oracle Arena", "Oakland, CA", ("Oracle Arena", "Oracle Arena (Historic NBA)")),
    CanonicalVenueDef("crypto-com-arena", "Crypto.com Arena", "Los Angeles, CA", ("Crypto.com Arena", "Staples Center")),
    CanonicalVenueDef("intuit-dome", "Intuit Dome", "Inglewood, CA", ("Intuit Dome",)),
    CanonicalVenueDef("footprint-center", "Footprint Center", "Phoenix, AZ", ("Footprint Center", "PHX Arena", "Talking Stick Resort Arena", "US Airways Center", "Phoenix Suns Arena")),
    CanonicalVenueDef("golden-1-center", "Golden 1 Center", "Sacramento, CA", ("Golden 1 Center",)),
    CanonicalVenueDef("sleep-train-arena", "Sleep Train Arena", "Sacramento, CA", ("Sleep Train Arena", "Power Balance Pavilion", "ARCO Arena")),
    CanonicalVenueDef("american-airlines-center", "American Airlines Center", "Dallas, TX", ("American Airlines Center",)),
    CanonicalVenueDef("toyota-center", "Toyota Center", "Houston, TX", ("Toyota Center", "Toyota Center (Houston)")),
    CanonicalVenueDef("fedexforum", "FedExForum", "Memphis, TN", ("FedExForum", "FedEx Forum")),
    CanonicalVenueDef("smoothie-king-center", "Smoothie King Center", "New Orleans, LA", ("Smoothie King Center", "New Orleans Arena")),
    CanonicalVenueDef("frost-bank-center", "Frost Bank Center", "San Antonio, TX", ("Frost Bank Center", "AT&T Center")),
    CanonicalVenueDef("palace-of-auburn-hills", "Palace of Auburn Hills", "Auburn Hills, MI", ("Palace of Auburn Hills", "Palace of Auburn Hills (Historic NBA)", "The Palace of Auburn Hills")),
    CanonicalVenueDef("climate-pledge-arena", "Climate Pledge Arena", "Seattle, WA", ("Climate Pledge Arena", "KeyArena", "KeyArena at Seattle Center")),
    CanonicalVenueDef("t-mobile-center", "T-Mobile Center", "Kansas City, MO", ("T-Mobile Center", "Sprint Center")),
    CanonicalVenueDef("enterprise-center", "Enterprise Center", "St. Louis, MO", ("Enterprise Center", "Scottrade Center")),
    CanonicalVenueDef("ppg-paints-arena", "PPG Paints Arena", "Pittsburgh, PA", ("PPG Paints Arena", "CONSOL Energy Center")),
    CanonicalVenueDef("keybank-center", "KeyBank Center", "Buffalo, NY", ("KeyBank Center", "First Niagara Center", "HSBC Arena")),
    CanonicalVenueDef("bridgestone-arena", "Bridgestone Arena", "Nashville, TN", ("Bridgestone Arena", "Sommet Center")),
    CanonicalVenueDef("benchmark-international-arena", "Benchmark International Arena", "Tampa, FL", ("Benchmark International Arena", "Amalie Arena", "Tampa Bay Times Forum", "St. Pete Times Forum")),
    CanonicalVenueDef("sap-center", "SAP Center at San Jose", "San Jose, CA", ("SAP Center at San Jose", "SAP Center", "HP Pavilion at San Jose", "HP Pavilion")),
    CanonicalVenueDef("nrg-stadium", "NRG Stadium", "Houston, TX", ("NRG Stadium", "Reliant Stadium")),
    CanonicalVenueDef("state-farm-stadium", "State Farm Stadium", "Glendale, AZ", ("State Farm Stadium", "University of Phoenix Stadium")),
    CanonicalVenueDef("caesars-superdome", "Caesars Superdome", "New Orleans, LA", ("Caesars Superdome", "Mercedes-Benz Superdome", "Louisiana Superdome")),
    CanonicalVenueDef("bok-center", "BOK Center", "Tulsa, OK", ("BOK Center", "Bank of Oklahoma Center")),
    CanonicalVenueDef("amerant-bank-arena", "Amerant Bank Arena", "Sunrise, FL", ("Amerant Bank Arena", "FLA Live Arena", "BB&T Center", "BankAtlantic Center")),
    CanonicalVenueDef("vystar-veterans-memorial-arena", "VyStar Veterans Memorial Arena", "Jacksonville, FL", ("VyStar Veterans Memorial Arena", "Jacksonville Veterans Memorial Arena", "Jacksonville Veterans Memorial", "Veterans Memorial Arena", "Jacksonville Memorial Coliseum"), states=("FL",)),
    CanonicalVenueDef("legacy-arena-bjcc", "Legacy Arena at BJCC", "Birmingham, AL", ("Legacy Arena at BJCC", "BJCC Arena")),
    CanonicalVenueDef("jim-whelan-boardwalk-hall", "Jim Whelan Boardwalk Hall", "Atlantic City, NJ", ("Jim Whelan Boardwalk Hall", "Boardwalk Hall")),
    CanonicalVenueDef("mgm-grand-garden-arena", "MGM Grand Garden Arena", "Las Vegas, NV", ("MGM Grand Garden Arena", "MGM Grand")),
    CanonicalVenueDef("simmons-bank-arena", "Simmons Bank Arena", "North Little Rock, AR", ("Simmons Bank Arena", "Verizon Arena", "Alltel Arena")),
    CanonicalVenueDef("harrahs-cherokee-center", "Harrah's Cherokee Center", "Asheville, NC", ("Harrah's Cherokee Center", "U.S. Cellular Center", "US Cellular Center", "Asheville Civic Center"), states=("NC",)),
    CanonicalVenueDef("cfg-bank-arena", "CFG Bank Arena", "Baltimore, MD", ("CFG Bank Arena", "Royal Farms Arena", "Baltimore Arena", "1st Mariner Arena")),
    CanonicalVenueDef("first-horizon-coliseum", "First Horizon Coliseum", "Greensboro, NC", ("First Horizon Coliseum", "Greensboro Coliseum")),
    CanonicalVenueDef("peoplesbank-arena", "PeoplesBank Arena", "Hartford, CT", ("PeoplesBank Arena", "XL Center")),
    CanonicalVenueDef("caseys-center", "Casey's Center", "Des Moines, IA", ("Casey's Center", "Wells Fargo Arena (IA)", "Wells Fargo Arena"), states=("IA",)),
    CanonicalVenueDef("mvp-arena", "MVP Arena", "Albany, NY", ("MVP Arena", "Times Union Center")),
    CanonicalVenueDef("summit-arena-hot-springs", "Summit Arena", "Hot Springs, AR", ("Summit Arena", "Summit Arena - Convention Center"), states=("AR",)),
    CanonicalVenueDef("von-braun-center", "Propst Arena at Von Braun Center", "Huntsville, AL", ("Propst Arena", "Von Braun Center", "Propst Arena at Von Braun Center"), states=("AL",)),
    CanonicalVenueDef("elridge-blake-sports-center", "Elridge Blake Sports and Fitness Center", "Saint Thomas, VI", ("Elridge Blake Sports and Fitness Center", "UVI Sports & Fitness Center", "Sports and Fitness Center")),

    # --- Major & Mid-Major Campus Arenas (Renames, Renovations & Spelling Variants) ---
    CanonicalVenueDef("fertitta-center", "Fertitta Center", "Houston, TX", ("Fertitta Center", "Hofheinz Pavilion"), team_ids=("248",)),
    CanonicalVenueDef("ud-arena", "University of Dayton Arena", "Dayton, OH", ("University of Dayton Arena", "UD Arena"), team_ids=("2168",)),
    CanonicalVenueDef("lenovo-center", "Lenovo Center", "Raleigh, NC", ("Lenovo Center", "PNC Arena", "RBC Center"), team_ids=("152",)),
    CanonicalVenueDef("chi-health-center-omaha", "CHI Health Center Omaha", "Omaha, NE", ("CHI Health Center Omaha", "CenturyLink Center Omaha", "Qwest Center Omaha"), team_ids=("156",)),
    CanonicalVenueDef("amica-mutual-pavilion", "Amica Mutual Pavilion", "Providence, RI", ("Amica Mutual Pavilion", "Dunkin' Donuts Center", "Dunkin Donuts Center"), team_ids=("2507",)),
    CanonicalVenueDef("the-palestra", "The Palestra", "Philadelphia, PA", ("The Palestra", "Palestra")),
    CanonicalVenueDef("jma-wireless-dome", "JMA Wireless Dome", "Syracuse, NY", ("JMA Wireless Dome", "Carrier Dome"), team_ids=("183",)),
    CanonicalVenueDef("desert-financial-arena", "Desert Financial Arena", "Tempe, AZ", ("Desert Financial Arena", "Wells Fargo Arena", "Wells Fargo Arena (AZ)"), states=("AZ",), team_ids=("9",)),
    CanonicalVenueDef("extramile-arena", "ExtraMile Arena", "Boise, ID", ("ExtraMile Arena", "Taco Bell Arena"), team_ids=("68",)),
    CanonicalVenueDef("state-farm-center", "State Farm Center", "Champaign, IL", ("State Farm Center", "Assembly Hall"), states=("IL",), team_ids=("356",)),
    CanonicalVenueDef("simon-skjodt-assembly-hall", "Simon Skjodt Assembly Hall", "Bloomington, IN", ("Simon Skjodt Assembly Hall", "Assembly Hall", "Assembly Hall (Indiana)"), states=("IN",), team_ids=("84",)),
    CanonicalVenueDef("xfinity-center", "XFINITY Center", "College Park, MD", ("XFINITY Center", "Comcast Center"), team_ids=("120",)),
    CanonicalVenueDef("food-city-center", "Food City Center", "Knoxville, TN", ("Food City Center", "Thompson-Boling Arena"), team_ids=("2633",)),
    CanonicalVenueDef("jersey-mikes-arena", "Jersey Mike's Arena", "Piscataway, NJ", ("Jersey Mike's Arena", "Jersey Mikes Arena", "Rutgers Athletic Center", "Louis Brown Athletic Center"), team_ids=("164",)),
    CanonicalVenueDef("mckale-center", "McKale Center at ALKEME Arena", "Tucson, AZ", ("McKale Center at ALKEME Arena", "McKale Center", "McKale Memorial Center"), team_ids=("12",)),
    CanonicalVenueDef("gampel-pavilion", "M&T Bank Center at Gampel Pavilion", "Storrs, CT", ("M&T Bank Center at Gampel Pavilion", "Gampel Pavilion", "Harry A. Gampel Pavilion"), team_ids=("41",)),
    CanonicalVenueDef("tower-hill-arena", "Tower Hill Arena at Stephen C. O'Connell Center", "Gainesville, FL", ("Tower Hill Arena", "Exactech Arena at Stephen C. O'Connell Center", "Exactech Arena", "Stephen C. O'Connell Center"), team_ids=("57",)),
    CanonicalVenueDef("schottenstein-center", "Schottenstein Center", "Columbus, OH", ("Schottenstein Center", "Value City Arena", "Value City Arena at the Jerome Schottenstein Center"), team_ids=("194",)),
    CanonicalVenueDef("finneran-pavilion", "Finneran Pavilion", "Villanova, PA", ("Finneran Pavilion", "The Pavilion", "The Pavilion (Villanova)"), states=("PA",), team_ids=("222",)),
    CanonicalVenueDef("university-credit-union-center-davis", "University Credit Union Center", "Davis, CA", ("University Credit Union Center", "The Pavilion", "The Pavilion (UC Davis)", "Recreation Hall"), states=("CA",), team_ids=("302",)),
    CanonicalVenueDef("neville-arena", "Neville Arena", "Auburn, AL", ("Neville Arena", "Auburn Arena"), team_ids=("2",)),
    CanonicalVenueDef("hope-coliseum", "Hope Coliseum", "Morgantown, WV", ("Hope Coliseum", "WVU Coliseum"), team_ids=("277",)),
    CanonicalVenueDef("williams-arena", "Williams Arena", "Minneapolis, MN", ("Williams Arena", "The Barn by Blue Cross and Blue Shield of Minnesota"), team_ids=("135",)),
    CanonicalVenueDef("allen-fieldhouse", "Allen Fieldhouse", "Lawrence, KS", ("Allen Fieldhouse", "Phog Allen Fieldhouse"), team_ids=("2305",)),
    CanonicalVenueDef("bramlage-coliseum", "Bramlage Coliseum", "Manhattan, KS", ("Bramlage Coliseum", "Fred Bramlage Coliseum"), team_ids=("2306",)),
    CanonicalVenueDef("hilton-coliseum", "Hilton Coliseum", "Ames, IA", ("Hilton Coliseum", "James H. Hilton Coliseum"), team_ids=("66",)),
    CanonicalVenueDef("conte-forum", "Conte Forum", "Chestnut Hill, MA", ("Conte Forum", "Silvio O. Conte Forum", "Silvio Conte Forum"), team_ids=("103",)),
    CanonicalVenueDef("cu-events-center", "CU Events Center", "Boulder, CO", ("CU Events Center", "Coors Events Center"), team_ids=("38",)),
    CanonicalVenueDef("mccamish-pavilion", "McCamish Pavilion", "Atlanta, GA", ("McCamish Pavilion", "Alexander Memorial Coliseum"), team_ids=("59",)),
    CanonicalVenueDef("watsco-center", "Watsco Center", "Coral Gables, FL", ("Watsco Center", "BankUnited Center"), team_ids=("2390",)),
    CanonicalVenueDef("crisler-center", "Crisler Center", "Ann Arbor, MI", ("Crisler Center", "Crisler Arena"), team_ids=("130",)),
    CanonicalVenueDef("breslin-center", "Breslin Center", "East Lansing, MI", ("Breslin Center", "Jack Breslin Student Events Center"), team_ids=("127",)),
    CanonicalVenueDef("purcell-pavilion", "Purcell Pavilion", "South Bend, IN", ("Purcell Pavilion", "Purcell Pavilion at the Joyce Center"), team_ids=("87",)),
    CanonicalVenueDef("schollmaier-arena", "Schollmaier Arena", "Fort Worth, TX", ("Schollmaier Arena", "Ed and Rae Schollmaier Arena", "Daniel-Meyer Coliseum"), team_ids=("2628",)),
    CanonicalVenueDef("united-supermarkets-arena", "United Supermarkets Arena", "Lubbock, TX", ("United Supermarkets Arena", "United Spirit Arena"), team_ids=("2641",)),
    CanonicalVenueDef("memorial-gymnasium-tn", "Memorial Gymnasium", "Nashville, TN", ("Memorial Gymnasium (TN)", "Memorial Gymnasium (Vanderbilt)", "Memorial Gymnasium (Vandy)", "Memorial Gym", "Memorial Gymnasium"), states=("TN",), team_ids=("238",)),
    CanonicalVenueDef("ljvm-coliseum", "LJVM Coliseum", "Winston-Salem, NC", ("LJVM Coliseum", "Lawrence Joel Veterans Memorial Coliseum", "Lawrence Joel Coliseum"), team_ids=("154",)),
    CanonicalVenueDef("beasley-coliseum", "Beasley Coliseum", "Pullman, WA", ("Beasley Coliseum", "Friel Court at Beasley Coliseum", "Friel Court", "Wallis Beasley Performing Arts Coliseum"), team_ids=("265",)),
    CanonicalVenueDef("fifth-third-arena", "Fifth Third Arena", "Cincinnati, OH", ("Fifth Third Arena", "Fifth Third Arena (OH)"), team_ids=("2132",)),
    CanonicalVenueDef("moody-coliseum-dallas", "Moody Coliseum", "Dallas, TX", ("Moody Coliseum (Dallas)", "Moody Coliseum"), states=("TX",), team_ids=("2567",)),
    CanonicalVenueDef("moody-coliseum-abilene", "Moody Coliseum (Abilene)", "Abilene, TX", ("Moody Coliseum (Abilene)", "Moody Coliseum"), states=("TX",), team_ids=("2000",)),
    CanonicalVenueDef("sandy-and-john-black-pavilion", "The Sandy and John Black Pavilion at Ole Miss", "Oxford, MS", ("The Sandy and John Black Pavilion at Ole Miss", "The Pavilion at Ole Miss"), team_ids=("145",)),
    CanonicalVenueDef("viejas-arena", "Viejas Arena", "San Diego, CA", ("Viejas Arena", "Viejas Arena at Aztec Bowl", "Cox Arena"), team_ids=("21",)),
    CanonicalVenueDef("the-pit", "The Pit", "Albuquerque, NM", ("The Pit", "Dreamstyle Arena", "WisePies Arena", "University Arena"), states=("NM",), team_ids=("167",)),
    CanonicalVenueDef("global-credit-union-arena", "Global Credit Union Arena", "Phoenix, AZ", ("Global Credit Union Arena", "GCU Arena"), team_ids=("2253",)),
    CanonicalVenueDef("addition-financial-arena", "Addition Financial Arena", "Orlando, FL", ("Addition Financial Arena", "CFE Arena", "UCF Arena"), team_ids=("2116",)),
    CanonicalVenueDef("yuengling-center", "Yuengling Center", "Tampa, FL", ("Yuengling Center", "USF Sun Dome", "Sun Dome"), team_ids=("58",)),
    CanonicalVenueDef("eaglebank-arena", "EagleBank Arena", "Fairfax, VA", ("EagleBank Arena", "Patriot Center"), team_ids=("2244",)),
    CanonicalVenueDef("siegel-center", "Siegel Center", "Richmond, VA", ("Siegel Center", "Stuart C. Siegel Center", "Stuart Siegel Center"), team_ids=("2670",)),
    CanonicalVenueDef("cefcu-arena", "CEFCU Arena", "Normal, IL", ("CEFCU Arena", "Redbird Arena"), team_ids=("2287",)),
    CanonicalVenueDef("credit-union-1-arena", "Credit Union 1 Arena", "Chicago, IL", ("Credit Union 1 Arena", "UIC Pavilion", "University of Illinois at Chicago Pavilition"), team_ids=("82",)),
    CanonicalVenueDef("great-southern-bank-arena", "Great Southern Bank Arena", "Springfield, MO", ("Great Southern Bank Arena", "JQH Arena"), team_ids=("2623",)),
    CanonicalVenueDef("banterra-center", "Banterra Center", "Carbondale, IL", ("Banterra Center", "SIU Arena"), team_ids=("79",)),
    CanonicalVenueDef("broadview-center-albany", "Broadview Center", "Albany, NY", ("Broadview Center", "SEFCU Arena"), team_ids=("399",)),
    CanonicalVenueDef("broadview-arena-buffalo", "Broadview Arena", "Buffalo, NY", ("Broadview Arena", "Alumni Arena"), states=("NY",), team_ids=("2084",)),
    CanonicalVenueDef("first-national-bank-arena", "First National Bank Arena", "Jonesboro, AR", ("First National Bank Arena", "ASU Convocation Center", "Convocation Center"), states=("AR",), team_ids=("2032",)),
    CanonicalVenueDef("gervin-gameabove-center", "Gervin GameAbove Center", "Ypsilanti, MI", ("Gervin GameAbove Center", "Convocation Center (MI)", "Convocation Center"), states=("MI",), team_ids=("2199",)),
    CanonicalVenueDef("niu-convocation-center", "NIU Convocation Center", "DeKalb, IL", ("NIU Convocation Center", "Convocation Center"), states=("IL",), team_ids=("2459",)),
    CanonicalVenueDef("convocation-center-ohio", "Convocation Center (OH)", "Athens, OH", ("Convocation Center (OH)", "Convocation Center"), states=("OH",), team_ids=("195",)),
    CanonicalVenueDef("convocation-center-hampton", "Hampton Convocation Center", "Hampton, VA", ("Convocation Center (VA)", "Hampton Convocation Center", "Hampton University Convocation Center"), states=("VA",), team_ids=("2261",)),
    CanonicalVenueDef("vystar-arena-kennesaw", "VyStar Arena", "Kennesaw, GA", ("VyStar Arena", "KSU Convocation Center", "Kennesaw State University Convocation Center"), team_ids=("338",)),
    CanonicalVenueDef("ocean-bank-convocation-center", "Ocean Bank Convocation Center", "Miami, FL", ("Ocean Bank Convocation Center", "FIU Arena", "U.S. Century Bank Arena"), team_ids=("2229",)),
    CanonicalVenueDef("eleanor-baldwin-arena", "Abessinio Court at Eleanor R. Baldwin Arena", "Boca Raton, FL", ("Abessinio Court at Eleanor R. Baldwin Arena", "Eleanor R. Baldwin Arena", "FAU Arena"), team_ids=("2226",)),
    CanonicalVenueDef("chartway-arena", "Chartway Arena", "Norfolk, VA", ("Chartway Arena", "Ted Constant Convocation Center", "Constant Convocation Center"), team_ids=("295",)),
    CanonicalVenueDef("truist-arena", "Truist Arena", "Highland Heights, KY", ("Truist Arena", "BB&T Arena", "The Bank of Kentucky Center", "Bank of Kentucky Center"), states=("KY",), team_ids=("94",)),
    CanonicalVenueDef("upmc-cooper-fieldhouse", "UPMC Cooper Fieldhouse", "Pittsburgh, PA", ("UPMC Cooper Fieldhouse", "A.J. Palumbo Center"), team_ids=("2184",)),
    CanonicalVenueDef("bogota-savings-bank-center", "Bogota Savings Bank Center", "Hackensack, NJ", ("Bogota Savings Bank Center", "Stratis Arena at the Rothman Center", "Rothman Center"), team_ids=("161",)),
    CanonicalVenueDef("university-credit-union-pavilion", "University Credit Union Pavilion", "Moraga, CA", ("University Credit Union Pavilion", "McKeon Pavilion"), team_ids=("2608",)),
    CanonicalVenueDef("the-sobrato-center", "The Sobrato Center", "San Francisco, CA", ("The Sobrato Center", "War Memorial at the Sobrato Center", "War Memorial Gymnasium"), team_ids=("2539",)),
    CanonicalVenueDef("provident-credit-union-event-center", "Provident Credit Union Event Center", "San Jose, CA", ("Provident Credit Union Event Center", "Event Center (San Jose St.)", "San Jose State Event Center"), team_ids=("23",)),
    CanonicalVenueDef("td-arena", "TD Arena", "Charleston, SC", ("TD Arena", "TD Bank Arena", "Carolina First Arena"), team_ids=("232",)),
    CanonicalVenueDef("uw-milwaukee-panther-arena", "UW-Milwaukee Panther Arena", "Milwaukee, WI", ("UW-Milwaukee Panther Arena", "US Cellular Arena", "U.S. Cellular Arena"), states=("WI",), team_ids=("270",)),
    CanonicalVenueDef("mac-center", "M.A.C. Center", "Kent, OH", ("M.A.C. Center", "MAC Center", "Memorial A & C Center", "Memorial Athletic and Convocation Center"), team_ids=("2309",)),
    CanonicalVenueDef("mt-bank-arena", "M&T Bank Arena", "Hamden, CT", ("M&T Bank Arena", "People's United Center", "TD Bank Sports Center", "TD Banknorth SportsCenter"), team_ids=("2514",)),
    CanonicalVenueDef("first-bank-and-trust-arena", "First Bank & Trust Arena", "Brookings, SD", ("First Bank & Trust Arena", "Frost Arena"), team_ids=("2571",)),
    CanonicalVenueDef("baptist-health-arena", "Baptist Health Arena", "Richmond, KY", ("Baptist Health Arena", "McBrayer Arena", "Alumni Coliseum Arena"), team_ids=("2198",)),
    CanonicalVenueDef("groniger-arena", "Groniger Arena", "Charleston, IL", ("Groniger Arena", "Lantz Arena"), team_ids=("2197",)),
    CanonicalVenueDef("premier-america-credit-union-arena", "Premier America Credit Union Arena", "Northridge, CA", ("Premier America Credit Union Arena", "Matadome"), team_ids=("2463",)),
    CanonicalVenueDef("fowler-events-center", "Dale E. and Sarah Ann Fowler Events Center", "Riverside, CA", ("Dale E. and Sarah Ann Fowler Events Center", "CBU Events Center"), team_ids=("2856",)),
    CanonicalVenueDef("buccaneer-fieldhouse", "Buccaneer Fieldhouse", "Charleston, SC", ("Buccaneer Fieldhouse", "CSU Field House", "CSU Fieldhouse"), team_ids=("2127",)),
    CanonicalVenueDef("b1bank-fant-coliseum", "b1Bank Fant Coliseum", "Monroe, LA", ("b1Bank Fant Coliseum", "Fant-Ewing Coliseum"), team_ids=("2433",)),
    CanonicalVenueDef("lbs-financial-credit-union-pyramid", "LBS Financial Credit Union Pyramid", "Long Beach, CA", ("LBS Financial Credit Union Pyramid", "Walter Pyramid", "The Pyramid"), team_ids=("299",)),
    CanonicalVenueDef("john-glaser-arena", "John Glaser Arena", "Philadelphia, PA", ("John Glaser Arena", "Tom Gola Arena"), team_ids=("2325",)),
    CanonicalVenueDef("ou-credit-union-orena", "OU Credit Union O'rena", "Rochester, MI", ("OU Credit Union O'rena", "Athletics Center O'rena", "Athletics Center Orena"), team_ids=("2473",)),
    CanonicalVenueDef("first-community-arena", "First Community Arena", "Edwardsville, IL", ("First Community Arena", "First Community Arena at the Vadalabene Center", "Vadalabene Center", "Sam M. Vadalabene Center"), team_ids=("2565",)),
    CanonicalVenueDef("liontree-arena", "LionTree Arena", "La Jolla, CA", ("LionTree Arena", "RIMAC Arena"), team_ids=("28",)),
    CanonicalVenueDef("canastra-hammer-arena", "Canastra Hammer Arena", "Lawrenceville, NJ", ("Canastra Hammer Arena", "Alumni Gymnasium (Rider)", "Alumni Gymnasium"), states=("NJ",), team_ids=("2520",)),
    CanonicalVenueDef("bank-of-colorado-arena", "Bank of Colorado Arena", "Greeley, CO", ("Bank of Colorado Arena", "Butler-Hancock Sports Pavilion", "Butler-Hancock Hall"), team_ids=("2458",)),
    CanonicalVenueDef("hackensack-meridian-athletic-center", "Hackensack Meridian Athletic Center", "West Long Branch, NJ", ("Hackensack Meridian Athletic Center", "OceanFirst Bank Center", "Multipurpose Activity Center"), team_ids=("2405",)),
    CanonicalVenueDef("insight-credit-union-arena", "Insight Credit Union Arena at Edmunds Center", "DeLand, FL", ("Insight Credit Union Arena at Edmunds Center", "Edmunds Center"), team_ids=("56",)),
    CanonicalVenueDef("stony-brook-arena", "Stony Brook Arena", "Stony Brook, NY", ("Stony Brook Arena", "Island FCU Arena", "Island Federal Credit Union Arena"), team_ids=("2619",)),
    CanonicalVenueDef("cbs-bank-arena-flowers-hall", "CB&S Bank Arena at Flowers Hall", "Florence, AL", ("CB&S Bank Arena at Flowers Hall", "Flowers Hall"), team_ids=("2453",)),
    CanonicalVenueDef("townsley-law-arena", "Townsley Law Arena", "Lake Charles, LA", ("Townsley Law Arena", "Legacy Center"), team_ids=("2377",)),
    CanonicalVenueDef("hilliard-center", "Hilliard Center", "Corpus Christi, TX", ("Hilliard Center", "American Bank Center"), team_ids=("357",)),
    CanonicalVenueDef("chesapeake-employers-insurance-arena", "Chesapeake Employers Insurance Arena", "Baltimore, MD", ("Chesapeake Employers Insurance Arena", "UMBC Event Center"), team_ids=("2378",)),
    CanonicalVenueDef("kennedy-family-athletic-complex", "Kennedy Family Athletic Complex", "Lowell, MA", ("Kennedy Family Athletic Complex", "Costello Athletic Center"), team_ids=("2349",)),
    CanonicalVenueDef("bodford-arena", "Bodford Arena", "Greensboro, NC", ("Bodford Arena", "Michael B. Fleming Gymnasium"), team_ids=("2430",)),
    CanonicalVenueDef("liberty-arena-in", "Liberty Arena (IN)", "Evansville, IN", ("Liberty Arena (IN)", "Screaming Eagles Arena"), states=("IN",), team_ids=("88",)),
    CanonicalVenueDef("liberty-arena-va", "Liberty Arena (VA)", "Lynchburg, VA", ("Liberty Arena (VA)", "Liberty Arena"), states=("VA",), team_ids=("2335",)),
    CanonicalVenueDef("america-first-event-center", "America First Event Center", "Cedar City, UT", ("America First Event Center", "America First Events Center", "Centrum Arena"), team_ids=("253",)),
    CanonicalVenueDef("zidian-family-arena", "Zidian Family Arena at Beeghly Center", "Youngstown, OH", ("Zidian Family Arena at Beeghly Center", "Beeghly Center", "Beeghly Physical Education Center"), team_ids=("2754",)),
    CanonicalVenueDef("brooklyn-athletic-center", "Brooklyn Athletic Center", "Brooklyn, NY", ("Brooklyn Athletic Center", "Steinberg Wellness Center", "Wellness"), team_ids=("112358",)),
    CanonicalVenueDef("fogelman-arena-devlin", "Avron B. Fogelman Arena in the Devlin Fieldhouse", "New Orleans, LA", ("Avron B. Fogelman Arena in the Devlin Fieldhouse", "Devlin Fieldhouse", "Devlin FIeldhouse", "Fogelman Arena"), team_ids=("2655",)),
    CanonicalVenueDef("the-super-pit", "The Super Pit", "Denton, TX", ("The Super Pit", "UNT Coliseum"), team_ids=("249",)),
    CanonicalVenueDef("hawkins-arena", "Hawkins Arena", "Macon, GA", ("Hawkins Arena", "University Center"), states=("GA",), team_ids=("2382",)),
    CanonicalVenueDef("university-center-la", "Pride Roofing University Center", "Hammond, LA", ("Pride Roofing University Center", "University Center (LA)", "University Center"), states=("LA",), team_ids=("2545",)),
    CanonicalVenueDef("uccu-center", "UCCU Center", "Orem, UT", ("UCCU Center", "UCCU Events Center", "Events Center"), states=("UT",), team_ids=("3084",)),
    CanonicalVenueDef("events-center-binghamton", "Events Center (Binghamton)", "Vestal, NY", ("Events Center (Binghamton)", "Binghamton University Events Center", "Events Center"), states=("NY",), team_ids=("2066",)),
    CanonicalVenueDef("alumni-hall-navy", "Alumni Hall (Navy)", "Annapolis, MD", ("Alumni Hall (Navy)", "Alumni Hall"), states=("MD",), team_ids=("2426",)),
    CanonicalVenueDef("memorial-hall-de", "Memorial Hall (DE)", "Dover, DE", ("Memorial Hall (DE)", "Memorial Hall (Dover", "Memorial Hall"), states=("DE",), team_ids=("2169",)),
    CanonicalVenueDef("freedom-hall-tn", "Freedom Hall (TN)", "Johnson City, TN", ("Freedom Hall (TN)", "Freedom Hall Civic Center"), states=("TN",), team_ids=("2193",)),
    CanonicalVenueDef("joel-diane-bloom-wec", "Joel & Diane Bloom Wellness and Events Center", "Newark, NJ", ("Joel & Diane Bloom Wellness and Events Center", "NJIT Wellness and Events Center"), team_ids=("2885",)),
    CanonicalVenueDef("qubein-center", "Qubein Center", "High Point, NC", ("Qubein Center", "Nido and Mariana Qubein Arena"), team_ids=("2272",)),
    CanonicalVenueDef("secu-arena", "SECU Arena", "Towson, MD", ("SECU Arena", "TU Arena"), team_ids=("119",)),
    CanonicalVenueDef("utrgv-fieldhouse", "UTRGV Fieldhouse", "Edinburg, TX", ("UTRGV Fieldhouse", "UTPA Fieldhouse"), team_ids=("292",)),
    CanonicalVenueDef("iccu-dome-isu", "ICCU Dome", "Pocatello, ID", ("ICCU Dome", "Holt Arena"), team_ids=("304",)),
    CanonicalVenueDef("elam-center", "Kathleen and Tom Elam Center", "Martin, TN", ("Kathleen and Tom Elam Center", "Skyhawk Arena"), team_ids=("2630",)),
    CanonicalVenueDef("memorial-coliseum-in", "Allen County War Memorial Coliseum", "Fort Wayne, IN", ("Allen County War Memorial Coliseum", "Memorial Coliseum (IN)"), team_ids=("2870",)),
    CanonicalVenueDef("james-a-rhodes-arena", "James A. Rhodes Arena", "Akron, OH", ("James A. Rhodes Arena", "James A. Rhodes H&PE Building"), team_ids=("2006",)),
    CanonicalVenueDef("davey-whitney-complex", "Davey L. Whitney Complex", "Lorman, MS", ("Davey L. Whitney Complex", "Davey Whitney Complex", "David L. Whitney Gymnasium"), team_ids=("2016",)),
    CanonicalVenueDef("bender-arena", "Bender Arena", "Washington, DC", ("Bender Arena", "Bender Arena Sports Center"), team_ids=("44",)),
    CanonicalVenueDef("worthen-arena", "Worthen Arena", "Muncie, IN", ("Worthen Arena", "John E. Worthen Arena", "John E Worthen Arena"), team_ids=("2050",)),
    CanonicalVenueDef("curb-event-center", "Curb Event Center Arena", "Nashville, TN", ("Curb Event Center Arena", "Curb Event Center"), team_ids=("2057",)),
    CanonicalVenueDef("moore-gymnasium-fl", "Moore Gymnasium (FL)", "Daytona Beach, FL", ("Moore Gymnasium (FL)", "Moore Gymnasium", "Moore Gym"), states=("FL",), team_ids=("2065",)),
    CanonicalVenueDef("pizzitola-sports-center", "Pizzitola Sports Center", "Providence, RI", ("Pizzitola Sports Center", "Paul Bailey Pizzitola Sports Center"), team_ids=("225",)),
    CanonicalVenueDef("mott-athletics-center", "Mott Athletics Center", "San Luis Obispo, CA", ("Mott Athletics Center", "Robert A. Mott Athletics Center", "Robert A. Mott Gym", "Robert A. Mott Gymnasium"), team_ids=("13",)),
    CanonicalVenueDef("pope-convocation-center", "John W. Pope Jr. Convocation Center", "Buies Creek, NC", ("John W. Pope Jr. Convocation Center", "John W. Pope  Jr. Convocation Center", "Pope Convocation Center"), team_ids=("2097",)),
    CanonicalVenueDef("detrick-gymnasium", "Detrick Gymnasium", "New Britain, CT", ("Detrick Gymnasium", "William H. Detrick Gymnasium"), team_ids=("2115",)),
    CanonicalVenueDef("halton-arena", "Halton Arena", "Charlotte, NC", ("Halton Arena", "Dale F. Halton Arena"), team_ids=("2429",)),
    CanonicalVenueDef("htc-center", "The HTC Center", "Conway, SC", ("The HTC Center", "HTC Center"), team_ids=("324",)),
    CanonicalVenueDef("levien-gymnasium", "Levien Gymnasium", "New York, NY", ("Levien Gymnasium", "Francis S. Levien Gymnasium"), team_ids=("171",)),
    CanonicalVenueDef("newman-arena", "Newman Arena", "Ithaca, NY", ("Newman Arena", "Newman Arena at The Fieldhouse"), team_ids=("172",)),
    CanonicalVenueDef("leede-arena", "Leede Arena", "Hanover, NH", ("Leede Arena", "Edward Leede Arena"), team_ids=("159",)),
    CanonicalVenueDef("belk-arena", "John M. Belk Arena", "Davidson, NC", ("John M. Belk Arena", "Belk Arena"), team_ids=("2166",)),
    CanonicalVenueDef("bob-carpenter-center", "Bob Carpenter Center", "Newark, DE", ("Bob Carpenter Center", "Bob Carpenter Center Acierno Arena"), team_ids=("48",)),
    CanonicalVenueDef("daskalakis-athletic-center", "Daskalakis Athletic Center", "Philadelphia, PA", ("Daskalakis Athletic Center", "John A Daskalakis Center"), team_ids=("2182",)),
    CanonicalVenueDef("minges-coliseum", "Williams Arena at Minges Coliseum", "Greenville, NC", ("Williams Arena at Minges Coliseum", "Minges Coliseum"), team_ids=("151",)),
    CanonicalVenueDef("donald-l-tucker-center", "Donald L. Tucker Center", "Tallahassee, FL", ("Donald L. Tucker Center", "Tucker Center"), team_ids=("52",)),
    CanonicalVenueDef("rose-hill-gym", "Rose Hill Gym", "Bronx, NY", ("Rose Hill Gym", "Rose Hill Gymnasium"), team_ids=("2230",)),
    CanonicalVenueDef("hobdy-assembly-center", "Fredrick C. Hobdy Assembly Center", "Grambling, LA", ("Fredrick C. Hobdy Assembly Center", "Assembly Center"), states=("LA",), team_ids=("2755",)),
    CanonicalVenueDef("mack-sports-complex", "David S. Mack Sports and Exhibition Complex", "Hempstead, NY", ("David S. Mack Sports and Exhibition Complex", "Mack Sports Complex"), team_ids=("2275",)),
    CanonicalVenueDef("hart-center-arena", "Hart Center Arena", "Worcester, MA", ("Hart Center Arena", "Hart Center", "Hart Recreation Center"), team_ids=("107",)),
    CanonicalVenueDef("burr-gymnasium", "Burr Gymnasium", "Washington, DC", ("Burr Gymnasium", "Burr Arena"), team_ids=("47",)),
    CanonicalVenueDef("mcdermott-center", "McDermott Center", "San Antonio, TX", ("McDermott Center", "Alice P. McDermott Convocation Center", "McDermott Convocation Center"), team_ids=("2916",)),
    CanonicalVenueDef("williams-assembly-center", "Lee E. Williams Athletics and Assembly Center", "Jackson, MS", ("Lee E. Williams Athletics and Assembly Center", "Lee E. Williams Athletic and Assembly Center", "Williams Assembly Center", "Williams Center"), team_ids=("2296",)),
    CanonicalVenueDef("cajundome", "Cajundome", "Lafayette, LA", ("Cajundome", "Cajun Dome"), team_ids=("309",)),
    CanonicalVenueDef("kirby-sports-center", "Kirby Sports Center", "Easton, PA", ("Kirby Sports Center", "Allan P. Kirby Arena"), team_ids=("322",)),
    CanonicalVenueDef("gentile-arena", "Gentile Arena", "Chicago, IL", ("Gentile Arena", "Joseph J. Gentile Arena", "Joseph J. Gentile Center"), team_ids=("2350",)),
    CanonicalVenueDef("gersten-pavilion", "Gersten Pavilion", "Los Angeles, CA", ("Gersten Pavilion", "Albert Gersten Pavilion"), team_ids=("2351",)),
    CanonicalVenueDef("hytche-center", "Hytche Center", "Princess Anne, MD", ("Hytche Center", "Hytche Athletic Center", "Hytche Arena", "William P Hytche Athletic Center"), team_ids=("2379",)),
    CanonicalVenueDef("mccann-arena", "McCann Arena", "Poughkeepsie, NY", ("McCann Arena", "McCann Center"), team_ids=("2368",)),
    CanonicalVenueDef("cam-henderson-center", "Cam Henderson Center", "Huntington, WV", ("Cam Henderson Center", "Henderson Center"), team_ids=("276",)),
    CanonicalVenueDef("mullins-center", "Mullins Center", "Amherst, MA", ("Mullins Center", "William D. Mullins Memorial Center", "William D. Mullins Center"), team_ids=("113",)),
    CanonicalVenueDef("millett-hall", "Millett Hall", "Oxford, OH", ("Millett Hall", "John D. Millett Hall"), team_ids=("193",)),
    CanonicalVenueDef("murphy-center", "Murphy Center", "Murfreesboro, TN", ("Murphy Center", "Murphy Athletic Center"), team_ids=("2393",)),
    CanonicalVenueDef("worthington-arena", "Worthington Arena", "Bozeman, MT", ("Worthington Arena", "Brick Breeden Fieldhouse", "Max Worthington Arena"), team_ids=("147",)),
    CanonicalVenueDef("walkup-skydome", "J. Lawrence Walkup Skydome", "Flagstaff, AZ", ("J. Lawrence Walkup Skydome", "Walkup Skydome"), team_ids=("2464",)),
    CanonicalVenueDef("corbett-sports-center", "Ellis Corbett Sports Center", "Greensboro, NC", ("Ellis Corbett Sports Center", "Corbett Sports Center"), team_ids=("2448",)),
    CanonicalVenueDef("mcdougald-mclendon-arena", "McDougald-McLendon Arena", "Durham, NC", ("McDougald-McLendon Arena", "McDougald-McLendon Gymnasium"), team_ids=("2428",)),
    CanonicalVenueDef("lundholm-gymnasium", "Lundholm Gymnasium", "Durham, NH", ("Lundholm Gymnasium", "Lundholm Gym"), team_ids=("160",)),
    CanonicalVenueDef("stopher-gymnasium", "David R. Stopher Gymnasium", "Thibodaux, LA", ("David R. Stopher Gymnasium", "Stopher Gymnasium", "David R. Stopher Gym"), team_ids=("2447",)),
    CanonicalVenueDef("echols-hall", "Joseph G. Echols Hall", "Norfolk, VA", ("Joseph G. Echols Hall", "Echols Hall"), team_ids=("2450",)),
    CanonicalVenueDef("spanos-center", "Alex G. Spanos Center", "Stockton, CA", ("Alex G. Spanos Center", "Spanos Center"), team_ids=("279",)),
    CanonicalVenueDef("chiles-center", "Chiles Center", "Portland, OR", ("Chiles Center", "Earle A. Chiles Center"), team_ids=("2501",)),
    CanonicalVenueDef("viking-pavilion", "Viking Pavilion", "Portland, OR", ("Viking Pavilion", "Stott Center", "Peter W Stott Center"), team_ids=("2502",)),
    CanonicalVenueDef("william-j-nicks-building", "William J. Nicks Building", "Prairie View, TX", ("William J. Nicks Building", "William Nicks Building", "William Nicks Center"), team_ids=("2504",)),
    CanonicalVenueDef("templeton-center", "Templeton Center", "Clinton, SC", ("Templeton Center", "Ross E. Templeton P.E. Center"), team_ids=("2506",)),
    CanonicalVenueDef("jadwin-gymnasium", "Jadwin Gymnasium", "Princeton, NJ", ("Jadwin Gymnasium", "L. Stockwell Jadwin Gymnasium"), team_ids=("163",)),
    CanonicalVenueDef("ryan-center", "Thomas M. Ryan Center", "Kingston, RI", ("Thomas M. Ryan Center", "Ryan Center"), team_ids=("227",)),
    CanonicalVenueDef("shm-memorial-center", "Smith-Hammond-Middleton Memorial Center", "Orangeburg, SC", ("Smith-Hammond-Middleton Memorial Center", "S-H-M Memorial Center", "Smith-Hammond-Middleton Center"), team_ids=("2569",)),
    CanonicalVenueDef("william-r-johnson-coliseum", "William R. Johnson Coliseum", "Nacogdoches, TX", ("William R. Johnson Coliseum", "Johnson Coliseum"), team_ids=("2617",)),
    CanonicalVenueDef("bernard-g-johnson-coliseum", "Bernard G. Johnson Coliseum", "Huntsville, TX", ("Bernard G. Johnson Coliseum", "William R. Johnson Coliseum", "Johnson Coliseum"), team_ids=("2534",)),
    CanonicalVenueDef("william-h-pitt-center", "William H. Pitt Center", "Fairfield, CT", ("William H. Pitt Center", "William Pitt Center - West Gym"), team_ids=("2529",)),
    CanonicalVenueDef("hagan-arena", "Michael J. Hagan '85 Arena", "Philadelphia, PA", ("Michael J. Hagan '85 Arena", "Hagan Arena"), team_ids=("2603",)),
    CanonicalVenueDef("swisher-gymnasium", "Swisher Gymnasium", "Jacksonville, FL", ("Swisher Gymnasium", "Swisher Gym"), team_ids=("294",)),
    CanonicalVenueDef("hooper-eblen-center", "Hooper Eblen Center", "Cookeville, TN", ("Hooper Eblen Center", "Hooper Eblen Arena"), team_ids=("2635",)),
    CanonicalVenueDef("hpe-arena", "H&PE Arena", "Houston, TX", ("H&PE Arena", "Health & PE Center"), team_ids=("2640",)),
    CanonicalVenueDef("strahan-arena", "Strahan Arena at the University Events Center", "San Marcos, TX", ("Strahan Arena at the University Events Center", "Strahan Coliseum"), team_ids=("326",)),
    CanonicalVenueDef("savage-arena", "Savage Arena", "Toledo, OH", ("Savage Arena", "Savage Hall"), team_ids=("2649",)),
    CanonicalVenueDef("reynolds-center", "Reynolds Center", "Tulsa, OK", ("Reynolds Center", "Donald W. Reynolds Center", "Donald Reynolds Center"), team_ids=("202",)),
    CanonicalVenueDef("src-arena", "SRC Arena", "Riverside, CA", ("SRC Arena", "Student Recreation Center"), team_ids=("27",)),
    CanonicalVenueDef("swinney-center", "Swinney Center", "Kansas City, MO", ("Swinney Center", "Swinney Recreation Center"), team_ids=("140",)),
    CanonicalVenueDef("trask-coliseum", "Trask Coliseum", "Wilmington, NC", ("Trask Coliseum", "Raiford G. Trask Coliseum"), team_ids=("350",)),
    CanonicalVenueDef("hodge-center", "G.B. Hodge Center", "Spartanburg, SC", ("G.B. Hodge Center", "Hodge Center"), team_ids=("2908",)),
    CanonicalVenueDef("patrick-gymnasium", "Patrick Gymnasium", "Burlington, VT", ("Patrick Gymnasium", "Roy L Patrick Gymnasium"), team_ids=("261",)),
    CanonicalVenueDef("ramsey-center", "Ramsey Center", "Cullowhee, NC", ("Ramsey Center", "Ramsey Regional Activity Center"), team_ids=("2717",)),
    CanonicalVenueDef("university-arena-mi", "University Arena (MI)", "Kalamazoo, MI", ("University Arena (MI)", "University Arena in Read Fieldhouse"), team_ids=("2711",)),
    CanonicalVenueDef("nutter-center", "Nutter Center", "Fairborn, OH", ("Nutter Center", "Ervin J. Nutter Center"), team_ids=("2750",)),
    CanonicalVenueDef("holmes-convocation-center", "Holmes Convocation Center", "Boone, NC", ("Holmes Convocation Center", "Holmes Center"), team_ids=("2026",)),
    CanonicalVenueDef("charles-e-smith-center", "Charles E. Smith Center", "Washington, DC", ("Charles E. Smith Center", "Charles E. Smith Athletic Center"), team_ids=("45",)),
    CanonicalVenueDef("save-mart-center", "Save Mart Center", "Fresno, CA", ("Save Mart Center", "Save Mart Center at Fresno State"), team_ids=("278",)),
    CanonicalVenueDef("sharp-gymnasium", "Sharp Gymnasium", "Houston, TX", ("Sharp Gymnasium", "Frank and Lucille Sharp Gymnasium"), team_ids=("2277",)),
    CanonicalVenueDef("haas-pavilion", "Haas Pavilion", "Berkeley, CA", ("Haas Pavilion", "Haas Pavillion"), team_ids=("25",)),
    CanonicalVenueDef("koessler-athletic-center", "Koessler Athletic Center", "Buffalo, NY", ("Koessler Athletic Center", "Koessier Center"), team_ids=("2099",)),
    CanonicalVenueDef("frank-erwin-center", "Frank Erwin Center", "Austin, TX", ("Frank Erwin Center", "Frank Erwin Special Events Center"), team_ids=("251",)),
    CanonicalVenueDef("reynolds-coliseum", "Reynolds Coliseum", "Raleigh, NC", ("Reynolds Coliseum", "William Neal Reynolds Coliseum")),
    CanonicalVenueDef("municipal-auditorium-mo", "Municipal Auditorium (MO)", "Kansas City, MO", ("Municipal Auditorium (MO)", "Municipal Auditorium"), states=("MO",)),
    CanonicalVenueDef("skip-chappelle-court", "Skip Chappelle Court in Memorial Gymnasium", "Orono, ME", ("Skip Chappelle Court in Memorial Gymnasium", "The Pit in Memorial Gymnasium"), team_ids=("311",)),
    CanonicalVenueDef("elmore-gymnasium", "T.M. Elmore Gymnasium", "Normal, AL", ("T.M. Elmore Gymnasium", "Elmore Gymnasium", "Elmore Building"), team_ids=("2010",)),
    CanonicalVenueDef("winfield-dunn-center", "Winfield Dunn Center", "Clarksville, TN", ("Winfield Dunn Center", "Dave Aaron Arena", "Dunn Center"), team_ids=("2046",)),
    CanonicalVenueDef("cowan-spectrum", "Cowan Spectrum", "Moscow, ID", ("Cowan Spectrum", "Cowan Spectrum at the Kibbie Dome"), team_ids=("70",)),
    CanonicalVenueDef("harrison-hper-complex", "R.W. Harrison HPER Complex", "Itta Bena, MS", ("R.W. Harrison HPER Complex", "Harrison Complex"), team_ids=("2400",)),
    CanonicalVenueDef("webster-bank-arena", "Total Mortgage Arena", "Bridgeport, CT", ("Total Mortgage Arena", "Webster Bank Arena", "Webster Bank Arena at Harbor Yard")),
    CanonicalVenueDef("hornet-gym", "The Nest", "Sacramento, CA", ("The Nest", "Hornet Gym"), team_ids=("16",)),
    CanonicalVenueDef("historic-memorial-coliseum-ky", "Historic Memorial Coliseum", "Lexington, KY", ("Historic Memorial Coliseum", "Memorial Coliseum (KY)", "Memorial Coliseum"), states=("KY",), team_ids=("96",)),
    CanonicalVenueDef("kress-events-center", "Kress Events Center", "Green Bay, WI", ("Kress Events Center", "Kress Center"), team_ids=("2739",)),
    CanonicalVenueDef("cox-pavilion", "Cox Pavilion", "Las Vegas, NV", ("Cox Pavilion", "The Pavilion"), states=("NV",), team_ids=("2439",)),
    CanonicalVenueDef("alumni-hall-ri", "Alumni Hall (RI)", "Providence, RI", ("Alumni Hall (RI)", "Alumni Hall"), states=("RI",), team_ids=("2507",)),
)


def _clean_text(raw: str) -> str:
    s = html.unescape(str(raw or "")).strip()
    # Normalize smart quotes/apostrophes & dashes
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _norm_key(name: str) -> str:
    """Loose normalization key for matching alias strings (handles punctuation/initial spacing)."""
    s = _clean_text(name).lower()
    # Normalize spaced initials: "h. o." -> "h.o.", "w. s." -> "w.s.", "e. a." -> "e.a.", "f. g." -> "f.g."
    s = re.sub(r"\b([a-z])\.\s+([a-z])\.", r"\1.\2.", s)
    # Remove punctuation differences (apostrophes, periods, hyphens)
    s = re.sub(r"['’.,]", "", s)
    s = re.sub(r"[-–—]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _norm_city_state(raw_city: str, raw_state: str = "") -> tuple[str, str]:
    c = _clean_text(raw_city)
    st = _clean_text(raw_state)
    if not st and "," in c:
        parts = [p.strip() for p in c.split(",")]
        c = parts[0]
        st = parts[1] if len(parts) >= 2 else ""
    st_low = st.lower().strip(" ()")
    if st_low in _STATE_FULL_TO_ABBR:
        st_code = _STATE_FULL_TO_ABBR[st_low]
    elif len(st.strip(" ()")) == 2 and st.strip(" ()").upper() in _VALID_US_STATES:
        st_code = st.strip(" ()").upper()
    else:
        st_code = st.strip(" ()")
    c_clean = c.strip(" ()")
    if c_clean and st_code:
        return f"{c_clean}, {st_code}", st_code
    return c_clean, st_code


def parse_raw_location(raw_loc: str) -> tuple[str, str, str]:
    """
    Parse raw ESPN/SQL location string into (venue_name, city_state, state_code).
    Examples:
      'Fertitta Center (Houston, TX)' -> ('Fertitta Center', 'Houston, TX', 'TX')
      'NRG Stadium (Houston, Texas)'  -> ('NRG Stadium', 'Houston, TX', 'TX')
      'Qwest Center Omaha, Omaha, NE' -> ('Qwest Center Omaha', 'Omaha, NE', 'NE')
      'Hofheinz Pavilion'             -> ('Hofheinz Pavilion', '', '')
    """
    s = _clean_text(raw_loc)
    if not s:
        return "", "", ""

    m = _PAREN_LOC_RE.search(s)
    if m:
        city_state, st_code = _norm_city_state(m.group(1), m.group(2))
        vname = s[: m.start()].strip()
        return vname, city_state, st_code

    # Handle malformed trailing open paren like "Memorial Hall (Dover, DE" or "Imperial Arena (Nassau, Bahamas)"
    if "(" in s and "," in s and ")" not in s[s.rfind("("):]:
        idx = s.rfind("(")
        vname = s[:idx].strip()
        city_state, st_code = _norm_city_state(s[idx + 1 :])
        return vname, city_state, st_code

    # Comma-separated legacy SQL format: "Venue Name, City, ST"
    if "," in s:
        parts = [p.strip() for p in s.split(",")]
        if len(parts) >= 3:
            last = parts[-1].strip()
            if last.lower() in _STATE_FULL_TO_ABBR or (len(last) == 2 and last.upper() in _VALID_US_STATES):
                vname = ", ".join(parts[:-2]).strip()
                city_state, st_code = _norm_city_state(parts[-2], last)
                return vname, city_state, st_code
        if len(parts) == 2:
            # e.g., "Venue Name, City" or "Venue, Bahamas"
            vname = parts[0].strip()
            city_state, st_code = _norm_city_state(parts[1])
            return vname, city_state, st_code

    return s, "", ""


def slugify_venue(text: str) -> str:
    s = _clean_text(text).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"['’.]", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


# Pre-index canonical venue definitions by normalized alias key
_DEF_BY_VID: dict[str, CanonicalVenueDef] = {d.vid: d for d in CANONICAL_VENUE_DEFS}
_ALIAS_INDEX: dict[str, list[CanonicalVenueDef]] = {}
for _d in CANONICAL_VENUE_DEFS:
    for _al in (_d.name, *_d.aliases):
        _k = _norm_key(_al)
        if _k:
            _ALIAS_INDEX.setdefault(_k, [])
            if _d not in _ALIAS_INDEX[_k]:
                _ALIAS_INDEX[_k].append(_d)

# Also index leading-"the "-stripped keys for non-ambiguous lookup
_ALIAS_INDEX_NOTHE: dict[str, list[CanonicalVenueDef]] = {}
for _k, _defs in _ALIAS_INDEX.items():
    _k2 = _k[4:] if _k.startswith("the ") else _k
    for _d in _defs:
        _ALIAS_INDEX_NOTHE.setdefault(_k2, [])
        if _d not in _ALIAS_INDEX_NOTHE[_k2]:
            _ALIAS_INDEX_NOTHE[_k2].append(_d)

# Common generic arena names that appear in many cities and MUST include city/state in fallback IDs
_GENERIC_NAMES = {
    "convocation center", "events center", "event center", "memorial gymnasium",
    "memorial gym", "memorial hall", "memorial coliseum", "alumni hall", "alumni gym",
    "alumni gymnasium", "alumni arena", "university center", "university arena",
    "field house", "fieldhouse", "the pavilion", "pavilion", "civic center",
    "municipal auditorium", "recreation center", "student recreation center",
    "athletic center", "athletics center", "activity center", "activities center",
    "sports center", "wellness center", "coliseum", "arena", "gymnasium",
    "freedom hall", "moody coliseum", "assembly hall", "wells fargo arena",
    "ford center", "liberty arena", "moore gymnasium", "johnson coliseum",
}


class VenueResolver:
    """
    Stateful per-build canonical venue resolver.
    Resolves every game location (with optional home_team_id / neutral context) to a stable
    `(vid, canonical_name, canonical_city, nba_tag, matched_alias)` tuple and records all
    observed historical aliases per canonical venue ID.
    """

    def __init__(self, school_meta: dict | None = None):
        self.school_meta = school_meta or {}
        # Pre-compute school (city, state) lookup for non-neutral home games lacking city/state in `loc`
        self._team_city: dict[str, tuple[str, str]] = {}
        for tid_s, m in self.school_meta.items():
            c = (m.get("city") or "").strip()
            st = (m.get("state") or "").strip().upper()
            if c and st:
                self._team_city[str(tid_s)] = (f"{c}, {st}", st)
        # Fallback dynamic registry so identical normalized fallback venues share 1 ID
        self._fallback_by_key: dict[tuple[str, str], str] = {}
        self._fallback_name_to_vids: dict[str, set[str]] = {}
        self._used_vids: set[str] = set(_DEF_BY_VID.keys())

    def _match_canonical_def(
        self,
        raw_vname: str,
        st_code: str,
        home_tid: str,
        is_neutral: bool,
    ) -> CanonicalVenueDef | None:
        nk = _norm_key(raw_vname)
        cands = _ALIAS_INDEX.get(nk)
        if not cands:
            nk2 = nk[4:] if nk.startswith("the ") else nk
            cands = _ALIAS_INDEX_NOTHE.get(nk2)
        if not cands:
            return None

        # 1. Unambiguous non-generic venue name: always match directly regardless of missing/mislabeled neut flag
        if len(cands) == 1 and nk not in _GENERIC_NAMES:
            return cands[0]

        # 2. Exact team_id match (for non-neutral home games on ambiguous/generic names!)
        if home_tid and not is_neutral:
            for d in cands:
                if d.team_ids and home_tid in d.team_ids:
                    return d

        # 3. Exact state match
        if st_code:
            st_u = st_code.upper()
            state_matches = []
            for d in cands:
                d_st = d.city.split(",")[-1].strip().upper() if "," in d.city else ""
                if (d.states and st_u in d.states) or (d_st and d_st == st_u):
                    state_matches.append(d)
            if len(state_matches) == 1:
                return state_matches[0]
            if len(state_matches) > 1 and home_tid:
                for d in state_matches:
                    if d.team_ids and home_tid in d.team_ids:
                        return d
                return state_matches[0]
            if any(d.states or d.team_ids for d in cands):
                return None

        # 4. Neutral-site disambiguation for city-less "Wells Fargo Arena" (Des Moines NCAA/neutral site)
        if is_neutral and nk == "wells fargo arena":
            return _DEF_BY_VID.get("caseys-center")

        # 5. Single unconstrained candidate
        if len(cands) == 1:
            d = cands[0]
            if (d.states or d.team_ids) and nk in _GENERIC_NAMES:
                return None
            return d

        return None

    def resolve(
        self,
        raw_loc: str,
        home_team_id: int | str | None = None,
        is_neutral: bool = False,
    ) -> tuple[str, str, str, str]:
        """
        Return `(vid, canonical_name, canonical_city, nba_tag)`.
        Returns `("", "", "", "")` if `raw_loc` is empty/unusable.
        """
        vname, city_state, st_code = parse_raw_location(raw_loc)
        if not vname or len(vname) < 3:
            return "", "", "", ""

        home_tid = str(home_team_id) if home_team_id not in (None, "", 0, "0") else ""

        # Attach home school's city/state when non-neutral home game omits city/state
        if not city_state and home_tid and not is_neutral and home_tid in self._team_city:
            city_state, st_code = self._team_city[home_tid]

        # 1. Check curated canonical venue definitions
        cdef = self._match_canonical_def(vname, st_code, home_tid, is_neutral)
        if cdef is not None:
            return cdef.vid, cdef.name, cdef.city or city_state, NBA_ARENA_BY_ID.get(cdef.vid, "")

        # 2. Fallback normalization for all other venues
        # Clean minor punctuation/spacing variants (e.g. "H. O. Clemmons" -> "H.O. Clemmons")
        disp_name = re.sub(r"\b([A-Z])\.\s+([A-Z])\.", r"\1.\2.", vname)
        base_nk = _norm_key(disp_name)
        # Strip leading "the " for matching (e.g. "The Knapp Center" == "Knapp Center")
        match_nk = base_nk[4:] if base_nk.startswith("the ") else base_nk

        # If a state is known, key by (match_nk, st_code); for generic names include city too
        st_key = st_code.upper() if st_code else ""
        if match_nk in _GENERIC_NAMES and city_state:
            loc_key = slugify_venue(city_state)
        else:
            loc_key = st_key

        # If this fallback game lacks city/state, check if this exact normalized name already has a single known vid
        if not loc_key and match_nk in self._fallback_name_to_vids and len(self._fallback_name_to_vids[match_nk]) == 1:
            existing_vid = next(iter(self._fallback_name_to_vids[match_nk]))
            return existing_vid, disp_name, city_state, NBA_ARENA_BY_ID.get(existing_vid, "")

        fb_key = (match_nk, loc_key)
        if fb_key in self._fallback_by_key:
            vid = self._fallback_by_key[fb_key]
            return vid, disp_name, city_state, NBA_ARENA_BY_ID.get(vid, "")

        # Also check if we previously saw this exact venue without a state and now have a state -> upgrade
        if loc_key and (match_nk, "") in self._fallback_by_key and match_nk not in _GENERIC_NAMES:
            vid = self._fallback_by_key[(match_nk, "")]
            self._fallback_by_key[fb_key] = vid
            return vid, disp_name, city_state, NBA_ARENA_BY_ID.get(vid, "")

        # Mint deterministic slug ID
        base_slug = slugify_venue(disp_name)
        if not base_slug:
            return "", "", "", ""
        if match_nk in _GENERIC_NAMES and city_state:
            candidate = slugify_venue(f"{disp_name}-{city_state}")
        elif base_slug in self._used_vids and city_state:
            candidate = slugify_venue(f"{disp_name}-{city_state}")
        else:
            candidate = base_slug
            if candidate in self._used_vids:
                suffix = slugify_venue(st_key) or "2"
                candidate = f"{base_slug}-{suffix}"
                n = 2
                while candidate in self._used_vids:
                    n += 1
                    candidate = f"{base_slug}-{n}"

        self._used_vids.add(candidate)
        self._fallback_by_key[fb_key] = candidate
        self._fallback_name_to_vids.setdefault(match_nk, set()).add(candidate)
        return candidate, disp_name, city_state, NBA_ARENA_BY_ID.get(candidate, "")

    def aliases_for(self, vid: str) -> list[str]:
        """Return curated former/alternate names (excluding current canonical display name)."""
        cdef = _DEF_BY_VID.get(vid)
        if not cdef:
            return []
        cur_low = cdef.name.lower()
        out = []
        seen = {cur_low}
        for a in cdef.aliases:
            al = a.lower()
            if al not in seen:
                seen.add(al)
                out.append(a)
        return out
