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
- Radiation release from an overseas nuclear incident (e.g., Europe) affecting UK air/food:
