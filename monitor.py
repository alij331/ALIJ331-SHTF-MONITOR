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
# Tries these free-tier models in order if one returns HTTP 503, 429, or times out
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


def normalize_publisher(source_name):
    """Collapse regional/topic sub-feeds into their parent publisher for source counting."""
    s = (source_name or "Unknown Source").strip()
    if s.startswith("BBC News"):
        return "BBC News"
    if s.startswith("Sky News"):
        return "Sky News"
    if s.startswith("Reuters"):
        return "Reuters"
    return s


def base_url(url):
    """Strip query parameters (like ?at_medium=RSS) so identical articles match across feeds."""
    if not url:
        return ""
    return url.split("?", 1)[0].split("#", 1)[0].rstrip("/")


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
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=48)).isoformat()
    state["incidents"] = {
        k: v for k, v in state["incidents"].items() if v.get("last_updated", "") > cutoff
    }
    state["seen_ids"] = state["seen_ids"][-1000:]
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def call_gemini(articles, active_incidents):
    active_summary = [
        {"incident_key": k, "priority": v["priority"], "title": v["title"]}
        for k, v in active_incidents.items()
    ]
    prompt = f"""
You are a crisis-monitoring analyst for someone living in Staffordshire and working in Cheshire and Manchester (UK).
Evaluate the NEW ARTICLES below against this exact scenario/priority table:
{SCENARIOS}

Active incidents currently tracked (reuse the EXACT `incident_key` if a new article refers to the same real-world event):
{json.dumps(active_summary, indent=2)}

NEW ARTICLES:
{json.dumps(articles, indent=2)}

Rules:
1. STRICTLY IGNORE routine news, politics, opinion pieces, sensationalism, AND isolated crimes (including violent assaults, sexual offences, murders, stabbings, robberies, arrests, or court cases—even if they happen in Staffordshire, Cheshire, or Manchester). Only match mass-casualty, terrorism, infrastructure, supply-chain, severe weather, or systemic crisis events from the table above.
2. Ignore events outside UK / Staffordshire / Cheshire / Manchester impact (global events only qualify if they match a scenario with UK/global impact, e.g., nuclear war, pandemic, fuel blockade, solar storm).
3. Only include an item if it represents a CREDIBLE, real-world occurrence or official warning matching one of the scenarios.
4. Merging rule: If a new article refers to the same underlying event OR a closely related warning occurring in the same region and timeframe (for example, a UK Met Office snow/ice warning overlapping with a named storm/wind warning in the same weather system), REUSE the existing `incident_key` from the active incidents list above and apply the highest applicable priority.
5. Return a JSON array of objects (empty array [] if nothing matches). Each object must have:
   - "incident_key": short lowercase slug (e.g. "uk_grid_collapse", "river_trent_flooding"). Reuse an existing key if it's the same or overlapping event.
   - "priority": integer 1-5 matching the exact priority in the table above.
   - "source_name": exact source name string from the article.
   - "title": concise alert headline (max 65 chars).
   - "summary": 1-2 clear sentences stating what happened and current impact.
   - "url": article link.
"""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    encoded_payload = json.dumps(payload).encode("utf-8")

    for model_name in MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
        for attempt in range(2):
            try:
                req = urllib.request.Request(
                    url,
                    data=encoded_payload,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": GEMINI_API_KEY,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=90) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    text = data["candidates"][0]["content"]["parts"][0]["text"]
                    print(f"Successfully analyzed with model: {model_name}")
                    return json.loads(text)
            except urllib.error.HTTPError as e:
                if e.code in (503, 429):
                    print(f"{model_name} returned HTTP {e.code} (attempt {attempt + 1}). Retrying/falling back...")
                    time.sleep(3 * (attempt + 1))
                else:
                    raise
            except (TimeoutError, urllib.error.URLError) as e:
                print(f"{model_name} timed out or network error (attempt {attempt + 1}): {e}")
                time.sleep(3 * (attempt + 1))
    raise RuntimeError("All Gemini models failed or timed out.")


def send_ntfy(title, body, priority=3, tags="warning", click_url=None, markdown=True):
    url = f"https://ntfy.sh/{NTFY_TOPIC}"
    headers = {
        "Title": title,
        "Priority": str(priority),
        "Tags": tags,
    }
    if markdown:
        headers["Markdown"] = "yes"
    if click_url:
        headers["Click"] = click_url

    req = urllib.request.Request(
        url,
        data=body.encode("utf-8"),
        headers=headers,
        method="POST",
    )
    urllib.request.urlopen(req, timeout=15)


def maybe_send_daily_digest(state):
    now_uk = datetime.now(UK_TZ)
    today_str = now_uk.strftime("%Y-%m-%d")

    if now_uk.hour < 18 or state.get("last_digest_date") == today_str:
        return

    # Collect Priority 1 & 2 incidents confirmed by >= 2 independent publishers not yet digested
    eligible = [
        (k, v)
        for k, v in state["incidents"].items()
        if v["priority"] in (1, 2)
        and len({normalize_publisher(s) for s in v.get("sources", [])}) >= 2
        and not v.get("digested", False)
    ]

    if eligible:
        eligible.sort(key=lambda item: (item[1]["priority"], len(item[1]["sources"])), reverse=True)
        top_5 = eligible[:5]
        rest = eligible[5:]

        lines = ["### Top 5 Things to Know", ""]
        for idx, (_, inc) in enumerate(top_5, 1):
            sources_str = ", ".join(inc["sources"])
            lines.append(f"{idx}. **{inc['title']} (P{inc['priority']})**")
            lines.append(f"   {inc['summary']}")
            lines.append(f"   *Confirmed by:* {sources_str}")
            lines.append("")

        if rest:
            lines.append(f"### Other Confirmed Items ({len(rest)})")
            lines.append("")
            for _, inc in rest:
                lines.append(f"* {inc['title']} *(P{inc['priority']})*")

        title = f"Daily Digest {now_uk.strftime('%-d %b %Y')}"
        body = "\n".join(lines)
        send_ntfy(title=title, body=body, priority=3, tags="newspaper", markdown=True)
        print(f"Sent {title} with {len(eligible)} confirmed items.")

        for _, inc in eligible:
            inc["digested"] = True
    else:
        print("Daily Digest check: No P1/P2 items reached 2 independent publishers today.")

    state["last_digest_date"] = today_str


def main():
    state = load_state()
    seen = set(state["seen_ids"])
    new_articles = []
    pending_uids = []

    print(f"--- Run started at {datetime.now(UK_TZ).strftime('%Y-%m-%d %H:%M:%S %Z')} ---")

    for source_name, feed_url in RSS_FEEDS:
        try:
            feed = feedparser.parse(feed_url)
            added_from_feed = 0
            for entry in feed.entries[:10]:
                uid = hashlib.md5((entry.get("id") or entry.get("link", "")).encode("utf-8")).hexdigest()
                if uid in seen:
                    continue
                seen.add(uid)
                pending_uids.append(uid)
                new_articles.append({
                    "source_name": source_name,
                    "title": entry.get("title", ""),
                    "summary": entry.get("summary", "")[:400],
                    "url": entry.get("link", ""),
                })
                added_from_feed += 1
            if added_from_feed > 0:
                print(f"  + {source_name}: {added_from_feed} new article(s)")
        except Exception as e:
            print(f"Error reading {source_name}: {e}")

    print(f"Total new articles to check: {len(new_articles)}")

    if not new_articles:
        print("No new articles since last run. Skipping Gemini call.")
    else:
        try:
            matches = call_gemini(new_articles, state["incidents"])
            state["seen_ids"].extend(pending_uids)
        except Exception as e:
            print(f"Gemini API error: {e}")
            print("Leaving articles unmarked so they will be retried on the next run.")
            matches = None

        if matches is not None:
            if not matches:
                print(f"Gemini checked {len(new_articles)} articles and found 0 matching scenarios (all ignored).")
            else:
                print(f"Gemini matched {len(matches)} item(s):")

            now_iso = datetime.now(timezone.utc).isoformat()

            for m in matches:
                if not isinstance(m, dict):
                    print(f"  ! Skipping non-dict match item: {m}")
                    continue

                key = m.get("incident_key") or m.get("key")
                prio_raw = m.get("priority")
                src = m.get("source_name") or m.get("source") or "Unknown Source"
                title = m.get("title") or "Alert"
                summary = m.get("summary") or ""
                url = m.get("url") or m.get("link") or ""

                if not key or prio_raw is None:
                    print(f"  ! Skipping incomplete match item (missing key/priority): {m}")
                    continue

                try:
                    prio = int(prio_raw)
                except (ValueError, TypeError):
                    print(f"  ! Skipping match item with invalid priority '{prio_raw}': {m}")
                    continue

                if key not in state["incidents"]:
                    state["incidents"][key] = {
                        "priority": prio,
                        "title": title,
                        "summary": summary,
                        "url": url,
                        "sources": [],
                        "article_urls": [],
                        "sent_count": 0,
                        "digested": False,
                        "last_updated": now_iso,
                    }

                inc = state["incidents"][key]
                inc.setdefault("article_urls", [])
                inc["last_updated"] = now_iso
                if prio > inc["priority"]:
                    inc["priority"] = prio

                pub = normalize_publisher(src)
                clean_url = base_url(url)

                # Only count if both the parent publisher AND the base article URL are new
                existing_pubs = {normalize_publisher(s) for s in inc["sources"]}
                if clean_url and clean_url in inc["article_urls"]:
                    print(f"  - Duplicate article URL ignored for {key}: {clean_url}")
                elif pub not in existing_pubs:
                    inc["sources"].append(pub)
                    if clean_url:
                        inc["article_urls"].append(clean_url)

                src_count = len({normalize_publisher(s) for s in inc["sources"]})
                sent = inc["sent_count"]

                print(f"  -> [P{inc['priority']}] {inc['title']} | key={key} | independent_publishers={src_count} ({', '.join(inc['sources'])}) | alerts_sent={sent}")

                if inc["priority"] == 5:
                    if sent == 0 and src_count >= 1:
                        send_ntfy(
                            title=f"[URGENT P5] {inc['title']}",
                            body=f"{inc['summary']}\n\n*Source:* {pub}\n{inc['url']}",
                            priority=5,
                            tags="rotating_light,warning",
                            click_url=inc["url"],
                        )
                        inc["sent_count"] = 1
                        print(f"     SENT P5 (1/2): {inc['title']}")
                    elif sent == 1 and src_count >= 2:
                        send_ntfy(
                            title=f"[CONFIRMED P5] {inc['title']}",
                            body=f"Confirmed by a 2nd source.\n\n{inc['summary']}\n\n*Sources:* {', '.join(inc['sources'])}\n{inc['url']}",
                            priority=5,
                            tags="rotating_light,white_check_mark",
                            click_url=inc["url"],
                        )
                        inc["sent_count"] = 2
                        print(f"     SENT P5 (2/2): {inc['title']}")

                elif inc["priority"] == 4:
                    if sent == 0 and src_count >= 2:
                        send_ntfy(
                            title=f"[HIGH P4] {inc['title']}",
                            body=f"{inc['summary']}\n\n*Confirmed by:* {', '.join(inc['sources'])}\n{inc['url']}",
                            priority=4,
                            tags="warning",
                            click_url=inc["url"],
                        )
                        inc["sent_count"] = 1
                        print(f"     SENT P4 (1/2): {inc['title']}")
                    elif sent == 1 and src_count >= 3:
                        send_ntfy(
                            title=f"[CONFIRMED P4] {inc['title']}",
                            body=f"Confirmed by a 3rd source.\n\n{inc['summary']}\n\n*Sources:* {', '.join(inc['sources'])}\n{inc['url']}",
                            priority=4,
                            tags="warning,white_check_mark",
                            click_url=inc["url"],
                        )
                        inc["sent_count"] = 2
                        print(f"     SENT P4 (2/2): {inc['title']}")

                elif inc["priority"] == 3:
                    # 1 alert only on 2 independent publishers
                    if sent == 0 and src_count >= 2:
                        send_ntfy(
                            title=f"[P3] {inc['title']}",
                            body=f"{inc['summary']}\n\n*Confirmed by:* {', '.join(inc['sources'])}\n{inc['url']}",
                            priority=3,
                            tags="bell",
                            click_url=inc["url"],
                        )
                        inc["sent_count"] = 1
                        print(f"     SENT P3 (1/1): {inc['title']}")

    maybe_send_daily_digest(state)
    save_state(state)
    print(f"--- Run complete. Currently tracking {len(state['incidents'])} active incident(s). ---")


if __name__ == "__main__":
    main()
