"""'Did you know?' facts for the TV screen, written and checked by hand.

Each place fact says where it is, so the map can go there; each names where
the fact comes from. Only settled, long-standing facts: nothing that changes
year to year (passenger rankings, fleet sizes) unless it says which year.

TYPE_FACTS add one line to a plane scene, keyed by ICAO type code.

MARKS name the exact spot a fact is about when its place name is a whole
city; PHOTOS say what to look for on Wikimedia Commons (and the words a
photo's title or description must have) for a fact about one landmark.
"""
from __future__ import annotations

import re

PLACE_FACTS = [
    {"key": "waterloo-platforms", "place": "London Waterloo", "lat": 51.5031, "lon": -0.1132, "zoom": 13.4,
     "text": "London Waterloo has 24 platforms, more than any other station in Britain.", "source": "Network Rail"},
    {"key": "clapham-junction", "place": "Clapham Junction", "lat": 51.4642, "lon": -0.1703, "zoom": 13.2,
     "text": "Around 2,000 trains a day pass through Clapham Junction, more than any other station in Britain.",
     "source": "Network Rail"},
    {"key": "underground-1863", "place": "London", "lat": 51.5203, "lon": -0.1060, "zoom": 12.6,
     "text": "The world's first underground railway opened in London in 1863, between Paddington and Farringdon.",
     "source": "Transport for London"},
    {"key": "gatwick-runway", "place": "Gatwick Airport", "lat": 51.1537, "lon": -0.1821, "zoom": 12.2,
     "text": "Gatwick is the world's busiest airport with a single runway in use.", "source": "Gatwick Airport"},
    {"key": "heathrow-2024", "place": "Heathrow Airport", "lat": 51.4700, "lon": -0.4543, "zoom": 11.8,
     "text": "Almost 84 million passengers flew through Heathrow in 2024, a record for the airport.",
     "source": "Heathrow Airport traffic figures, 2024"},
    {"key": "mallard", "place": "Stoke Bank, Lincolnshire", "lat": 52.7930, "lon": -0.6280, "zoom": 11.0,
     "text": "On Stoke Bank, south of Grantham, the steam engine Mallard reached 126 mph in 1938: still the world record for steam.",
     "source": "National Railway Museum"},
    {"key": "flying-scotsman-100", "place": "East Coast Main Line", "lat": 52.95, "lon": -0.65, "zoom": 9.0,
     "text": "In 1934 Flying Scotsman became the first steam engine officially recorded at 100 mph, on the East Coast Main Line.",
     "source": "National Railway Museum"},
    {"key": "stockton-darlington", "place": "Darlington", "lat": 54.5235, "lon": -1.5466, "zoom": 11.2,
     "text": "The Stockton and Darlington Railway opened in 1825: the world's first public railway to use steam engines.",
     "source": "National Railway Museum"},
    {"key": "liverpool-road", "place": "Manchester", "lat": 53.4770, "lon": -2.2550, "zoom": 13.0,
     "text": "Manchester's Liverpool Road, opened in 1830, is the world's oldest surviving passenger railway station.",
     "source": "Science and Industry Museum"},
    {"key": "liverpool-manchester", "place": "Liverpool", "lat": 53.42, "lon": -2.70, "zoom": 9.6,
     "text": "The Liverpool and Manchester Railway of 1830 was the world's first inter-city railway, every train hauled by steam.",
     "source": "Science and Industry Museum"},
    {"key": "forth-bridge", "place": "Forth Bridge", "lat": 55.9999, "lon": -3.3884, "zoom": 12.2,
     "text": "The Forth Bridge opened in 1890 and became a UNESCO World Heritage Site in 2015.", "source": "UNESCO"},
    {"key": "waverley-novel", "place": "Edinburgh Waverley", "lat": 55.9521, "lon": -3.1893, "zoom": 13.2,
     "text": "Edinburgh Waverley takes its name from Waverley, the novels of Sir Walter Scott.", "source": "Network Rail"},
    {"key": "tay-bridge", "place": "Tay Bridge", "lat": 56.4372, "lon": -2.9890, "zoom": 11.6,
     "text": "The Tay Bridge at Dundee is about two miles long. It opened in 1887, replacing the bridge lost in the 1879 disaster.",
     "source": "Network Rail"},
    {"key": "ribblehead", "place": "Ribblehead Viaduct", "lat": 54.2104, "lon": -2.3701, "zoom": 12.0,
     "text": "Ribblehead Viaduct on the Settle–Carlisle line has 24 arches and opened in 1876.", "source": "Network Rail"},
    {"key": "corrour", "place": "Corrour", "lat": 56.7602, "lon": -4.6907, "zoom": 10.4,
     "text": "Corrour, on Rannoch Moor, is the highest station on Britain's main-line railways, about 408 m up. No public road reaches it.",
     "source": "Network Rail"},
    {"key": "dent", "place": "Dent", "lat": 54.2826, "lon": -2.3637, "zoom": 11.8,
     "text": "Dent, on the Settle–Carlisle line, is the highest main-line station in England.", "source": "Network Rail"},
    {"key": "llanfair", "place": "Llanfairpwll", "lat": 53.2210, "lon": -4.2090, "zoom": 12.0,
     "text": "The station in Llanfairpwll on Anglesey has a 58-letter name: the longest station name in Britain.",
     "source": "Transport for Wales"},
    {"key": "severn-tunnel", "place": "Severn Tunnel", "lat": 51.5730, "lon": -2.6960, "zoom": 11.4,
     "text": "The Severn Tunnel opened in 1886. For more than a century it was the longest main-line railway tunnel in Britain.",
     "source": "Network Rail"},
    {"key": "royal-albert-bridge", "place": "Saltash", "lat": 50.4076, "lon": -4.2034, "zoom": 12.6,
     "text": "Brunel's Royal Albert Bridge has carried trains over the Tamar between Devon and Cornwall since 1859.",
     "source": "Network Rail"},
    {"key": "dawlish", "place": "Dawlish", "lat": 50.5797, "lon": -3.4646, "zoom": 12.6,
     "text": "In February 2014 storms washed away the sea wall at Dawlish, leaving the railway hanging in mid-air. The line was shut for two months.",
     "source": "Network Rail"},
    {"key": "high-level-bridge", "place": "Newcastle", "lat": 54.9658, "lon": -1.6107, "zoom": 13.4,
     "text": "Newcastle's High Level Bridge, opened in 1849, carries trains on its top deck and cars below.",
     "source": "Network Rail"},
    {"key": "elizabeth-line", "place": "London", "lat": 51.5154, "lon": -0.1755, "zoom": 11.4,
     "text": "The Elizabeth line opened in May 2022, running under central London from Paddington to Whitechapel and beyond.",
     "source": "Transport for London"},
    {"key": "hs1", "place": "Kent", "lat": 51.30, "lon": 0.70, "zoom": 9.4,
     "text": "On High Speed 1 through Kent, Eurostar trains run at up to 186 mph (300 km/h).", "source": "HS1 Ltd"},
    {"key": "belfast-grand-central", "place": "Belfast", "lat": 54.5940, "lon": -5.9420, "zoom": 13.0,
     "text": "Belfast Grand Central opened in 2024, the biggest public transport hub on the island of Ireland.",
     "source": "Translink"},
    {"key": "manchester-airport", "place": "Manchester Airport", "lat": 53.3588, "lon": -2.2727, "zoom": 12.0,
     "text": "Manchester is the UK's busiest airport outside London.", "source": "Civil Aviation Authority"},
    {"key": "edinburgh-airport", "place": "Edinburgh Airport", "lat": 55.9500, "lon": -3.3725, "zoom": 12.0,
     "text": "Edinburgh is Scotland's busiest airport.", "source": "Civil Aviation Authority"},
    {"key": "coastguard-bases", "place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0,
     "text": "HM Coastguard search and rescue helicopters fly from ten bases around the UK, ready day and night.",
     "source": "Maritime and Coastguard Agency"},
    {"key": "rail-network-size", "place": "Great Britain", "lat": 54.3, "lon": -2.6, "zoom": 6.0,
     "text": "Britain's main-line railway has about 20,000 miles of track and around 2,500 stations.",
     "source": "Network Rail"},
    {"key": "glenfinnan", "place": "Glenfinnan Viaduct", "lat": 56.8763, "lon": -5.4318, "zoom": 12.2,
     "text": "Glenfinnan Viaduct, opened in 1901, was one of the first big structures built of mass concrete. Steam trains still cross it in summer.",
     "source": "Network Rail"},
]

# One line about the type of aircraft in a plane scene.
TYPE_FACTS = {
    "A388": "The Airbus A380 is the world's largest passenger airliner, with a wingspan of almost 80 m.",
    "B744": "The Boeing 747 first flew in 1969. It was the first wide-body airliner, nicknamed the Jumbo Jet.",
    "B748": "The 747-8 is the longest version of the 747, at more than 76 m.",
    "B788": "About half of a Boeing 787 Dreamliner's structure, by weight, is carbon-fibre composite.",
    "B789": "About half of a Boeing 787 Dreamliner's structure, by weight, is carbon-fibre composite.",
    "B78X": "About half of a Boeing 787 Dreamliner's structure, by weight, is carbon-fibre composite.",
    "A359": "More than half of an Airbus A350's structure is carbon-fibre composite.",
    "A35K": "More than half of an Airbus A350's structure is carbon-fibre composite.",
    "B77W": "The Boeing 777's GE90 engines are among the most powerful jet engines ever built.",
    "EUFI": "RAF Typhoons stand ready day and night at RAF Lossiemouth and RAF Coningsby to meet aircraft that stop answering air traffic control.",
    "H47": "The Chinook's two big rotors turn opposite ways, so it needs no tail rotor.",
    "C30J": "The C-130 Hercules first flew in 1954. Versions of it are still being built today.",
    "C130": "The C-130 Hercules first flew in 1954. Versions of it are still being built today.",
    "A400": "The Airbus A400M Atlas can land on short, rough airstrips with up to 37 tonnes on board.",
    "P8": "The P-8 Poseidon hunts submarines; the RAF flies them from RAF Lossiemouth in Moray.",
    "S92": "HM Coastguard's search and rescue helicopters are flown for it by Bristow, from bases all round the UK coast.",
    "A139": "The AW139 is one of the world's most widely flown medium helicopters, used by air ambulances and police.",
    "A189": "HM Coastguard's AW189s carry infrared cameras to find people in the water at night.",
    "F35": "The F-35B can land vertically, which lets it fly from the Royal Navy's two aircraft carriers.",
    "A20N": "The 'neo' in A320neo stands for 'new engine option'.",
    "A21N": "The 'neo' in A321neo stands for 'new engine option'.",
    "B38M": "The 737 family has been built since 1967, longer than any other airliner.",
    "B738": "The 737 family has been built since 1967, longer than any other airliner.",
    "DHC6": "The Twin Otter can take off from short grass strips and beaches. One lands on the beach at Barra in the Hebrides.",
    "SPIT": "More than 20,000 Spitfires were built. A few dozen still fly, many of them in Britain.",
}


def place_fact(n: int) -> dict:
    """The nth fact, going round: each tour shows a different one."""
    return PLACE_FACTS[n % len(PLACE_FACTS)]


# The ring on the map is labelled with the place, or this where the place is a
# whole city and the fact is about one spot in it.
MARKS = {
    "underground-1863": "Farringdon",
    "liverpool-road": "Liverpool Road",
    "elizabeth-line": "Paddington",
    "high-level-bridge": "High Level Bridge",
    "royal-albert-bridge": "Royal Albert Bridge",
    "waterloo-platforms": "Waterloo",
}

# A fact about a line draws the line, through its stations, in its own colour,
# and the map pulls back to show all of it.
LINES = {
    "elizabeth-line": {"label": "Elizabeth line", "colour": "#6950a1", "lat": 51.52, "lon": -0.32, "zoom": 9.5, "routes": [
        # Reading to Shenfield, with the Heathrow and Abbey Wood branches.
        [(51.4588, -0.9718), (51.5187, -0.7227), (51.5118, -0.5913), (51.5031, -0.4207), (51.5148, -0.3015), (51.5154, -0.1755),
         (51.5142, -0.1494), (51.5165, -0.1310), (51.5203, -0.1053), (51.5178, -0.0823), (51.5195, -0.0596), (51.5419, -0.0034),
         (51.5590, 0.0686), (51.5748, 0.1832), (51.6309, 0.3299)],
        [(51.5031, -0.4207), (51.4713, -0.4541)],
        [(51.5195, -0.0596), (51.5059, -0.0187), (51.5095, 0.0264), (51.4919, 0.0710), (51.4910, 0.1213)],
    ]},
    "underground-1863": {"label": "Metropolitan Railway, 1863", "colour": "#9b0058", "lat": 51.524, "lon": -0.141, "zoom": 13.0, "routes": [
        # Paddington (Bishop's Road), Edgware Road, Baker Street, Portland Road,
        # Gower Street, King's Cross, Farringdon Street.
        [(51.5185, -0.1770), (51.5199, -0.1679), (51.5226, -0.1571), (51.5238, -0.1439), (51.5258, -0.1359), (51.5308, -0.1238),
         (51.5203, -0.1053)],
    ]},
    "hs1": {"label": "High Speed 1", "colour": "#1a56db", "lat": 51.36, "lon": 0.50, "zoom": 8.9, "routes": [
        # St Pancras, Stratford, Ebbsfleet, Ashford, the Channel Tunnel at Cheriton.
        [(51.5320, -0.1260), (51.5448, -0.0087), (51.4430, 0.3209), (51.1435, 0.8754), (51.0940, 1.1370)],
    ]},
}

# A photo of the landmark itself: the Commons search and the words it must
# name, and the Wikipedia article whose lead photo is tried first.
PHOTOS = {
    "ribblehead": ("Ribblehead Viaduct", [["ribblehead"]], "Ribblehead Viaduct"),
    "forth-bridge": ("Forth Bridge railway", [["forth bridge"]], "Forth Bridge"),
    "tay-bridge": ("Tay Bridge railway Dundee", [["tay bridge", "tay rail bridge"]], "Tay Bridge"),
    "glenfinnan": ("Glenfinnan Viaduct", [["glenfinnan"]], "Glenfinnan Viaduct"),
    "royal-albert-bridge": ("Royal Albert Bridge Saltash", [["royal albert bridge"]], "Royal Albert Bridge"),
    "high-level-bridge": ("High Level Bridge Newcastle", [["high level bridge"]], "High Level Bridge"),
    "dawlish": ("Dawlish railway sea wall train", [["dawlish"]], "South Devon Railway sea wall"),
    "corrour": ("Corrour railway station", [["corrour"]], "Corrour railway station"),
    "dent": ("Dent railway station", [re.compile(r"\bdent\b")], "Dent railway station"),
    "llanfair": ("Llanfairpwll railway station", [["llanfair"]], "Llanfairpwll railway station"),
    "waterloo-platforms": ("London Waterloo station concourse", [["waterloo"]], "London Waterloo station"),
    "waverley-novel": ("Edinburgh Waverley station", [["waverley"]], "Edinburgh Waverley railway station"),
    "mallard": ("Mallard 4468 locomotive", [["mallard"]], "LNER Class A4 4468 Mallard"),
    "flying-scotsman-100": ("Flying Scotsman 60103 locomotive", [["flying scotsman"]], "LNER Class A3 4472 Flying Scotsman"),
    "liverpool-road": ("Liverpool Road railway station Manchester", [["liverpool road"]], "Liverpool Road railway station"),
    "belfast-grand-central": ("Belfast Grand Central station", [["grand central"]], "Belfast Grand Central station"),
}
