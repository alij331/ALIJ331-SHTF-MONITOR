import os
import json
import time
import hashlib
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import feedparser

# --- CONFIGURATION ---
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
NTFY_TOPIC = os.environ["NTFY_TOPIC"]
# Tries these free-tier models in order if one returns HTTP 503 or 429
MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-4-hydrogen"]
MEMORY_FILE = "state.json"
UK_TZ = ZoneInfo("Europe/London")

# Deduplicated RSS feeds (named clearly so the digest shows clean source names)
RSS_FEEDS = [
    ("BBC News (UK)", "https://feeds.bbci.co.uk/news/uk/rss.xml"),
    ("BBC News (World)", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("BBC News (Science & Environment)", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"),
    ("BBC News (Stoke & Staffordshire)", "https://feeds.bbci.co.uk/news/england/stoke_and_staffordshire/rss.xml"),
    ("BBC News (Manchester)", "https://feeds.bbci.co.uk/news/england/manchester/rss.xml"),
    ("Sky News (UK)", "https://feeds.skynews.com/feeds/rss/uk.xml"),
    ("Sky News (World)", "https://feeds.skynews.com/feeds/rss/world.xml"),
    ("Sky News (Tech)", "https://feeds.skynews.com/feeds/rss/technology.xml"),
    ("Reuters (UK)", "https://news.google.com/rss/search?q=site:reuters.com+when:1h&hl=en-GB&gl=GB&ceid=GB:en"),
    ("GOV.UK", "https://www.gov.uk/search/guidance-and-regulation.atom"),
    ("UK Met Office", "https://www.metoffice.gov.uk/public/data/PWSCache/WarningsRSS/Region/UK"),
    ("Environment Agency (England)", "https://environment.data.gov.uk/flood-widgets/rss-feeds/england.xml"),
    ("WHO News", "https://www.who.int/rss-feeds/news-english.xml"),
    ("USGS Earthquakes", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.atom"),
]

# Your exact 44 scenarios and priority ratings (1=Lowest, 5=Highest/Urgent)
SCENARIOS = """
- Hostile nuclear launch or missile strike against the UK: 5
- Major national power outage (total UK grid collapse / Black Start event): 5
- Cyber-attack on UK electricity or energy infrastructure: 5
- Cyber-attack on UK water infrastructure: 5
- Tactical or strategic nuclear detonation in Europe (fallout/geopolitical escalation): 4
- Accidental or malicious release of radiation from a UK nuclear facility or transport: 4
- Radiation release from an overseas nuclear incident (e.g., Europe) affecting UK air/food: 4
- Conventional military attack or airstrike on UK mainland or NATO territory: 4
- Chemical, Biological, Radiological, or Nuclear (CBRN) terrorist attack: 4
- Biological agent dispersal (targeted or wide-area urban release): 4
- Major terrorist attack in a crowded public venue (explosive or marauding attack): 4
- Aircraft attack or major commercial aviation crash in a populated area: 4
- Regional failure of the electricity network (e.g., Midlands/Staffordshire/Cheshire/Manchester grid failure): 4
- Water infrastructure failure or widespread loss of drinking water supply: 4
- Contamination of local drinking water supplies: 4
- Simultaneous loss of all fixed and mobile telecommunications: 4
- Severe space weather (solar flare / geomagnetic storm / EMP knocking out grid & satellites): 4
- Panic/run on banks, severe currency collapse, or sudden hyperinflation: 4
- Global or national digital resilience failure (major IT/cloud outage halting critical services): 3
- Technological failure or cyber-attack on a systemically important UK retail bank or payment system: 3
- Local/regional epidemic or high-consequence infectious disease outbreak (e.g., Ebola, Marburg, MERS): 3
- Severe food supply chain collapse or empty supermarket shelves (logistics/port failure): 3
- Critical shortage of essential medicines or NHS medical supply collapse: 3
- Severe windstorm / gale / tornado causing widespread structural and power damage: 3
- Major wildfire (e.g., Cannock Chase, Peak District moorland fires spreading near communities): 3
- Significant earthquake (rare in UK, or structural collapse from minor tremor/mining subsidence): 3
- Breakdown of law and order / significant disruption to the criminal justice system: 3
- Major strike action halting emergency services, energy, fuel, or food distribution: 3
- Disruption or accidental damage to the National Gas Transmission Network: 2
- Severe disruption to UK oil, gas, or petrol/diesel fuel supplies (e.g., Middle East conflict or blockades): 2
- Cyber-attack or physical disruption to UK subsea cables or internet/data infrastructure: 2
- Severe river flooding (e.g., River Trent, River Sow, local Staffordshire/Cheshire/Manchester catchments): 2
- Severe surface water / flash flooding in urban areas (e.g., Stoke-on-Trent, Cheshire, Manchester): 2
- Reservoir dam breach or failure upstream of populated areas: 2
- Severe winter weather (heavy snow, freezing rain, ice storms, prolonged sub-zero cold): 2
- Major toxic chemical release (e.g., COMAH sites, warehouses): 2
- Hazardous materials spill on road or rail routes through Staffordshire, Cheshire, or Manchester: 2
- Widespread civil unrest, rioting, or prolonged public disorder: 2
- New human pandemic (e.g., novel flu, respiratory virus with high mortality): 1
- Major outbreak of animal disease impacting UK food supply (Foot and Mouth, Avian Influenza, African Swine Fever): 1
- Major outbreak of plant pests or blight destroying crops (e.g., Xylella fastidiosa): 1
- Extreme heatwave or prolonged drought (affecting health, water, and wildfires): 1
- Hostile state interference in UK democratic processes or severe disinformation campaigns: 1
- Insolvency of a critical IT or logistics supplier running government/emergency systems: 1
"""


def load_state():
    if os.path.exists(MEMORY_FILE):
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {
        "seen_ids": [],
        "incidents": {},          # incident_key -> dict
        "last_digest_date": "",   # YYYY-MM-DD in UK time
    }


def save_state(state):
    # Prune incidents older than 48 hours to keep state.json tiny
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    state["incidents"] = {
        k: v for k, v in state["incidents"].items() if v.get("last_updated", "") > cutoff
    }
    state["seen_ids"] = state["seen_ids"][-1000:]
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def call_gemini(articles, active_incidents):
    active
