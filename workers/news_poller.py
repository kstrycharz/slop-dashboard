"""
Aggregates news from RSS feeds and yfinance.
Categorizes into: stocks, global, cyber/DIB.
Polls every 2 hours. Drops articles older than 48 hours.
Publishes a 'schedule:ai_digest' signal after each poll so the API
can generate AI summaries 1 hour later (once all feeds are populated).
"""
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone, timedelta

import feedparser
import redis
import yfinance as yf

logging.basicConfig(level=logging.INFO, format="%(asctime)s [news] %(message)s")
log = logging.getLogger(__name__)

REDIS_URL     = os.getenv("REDIS_URL", "redis://redis:6379")
POLL_INTERVAL = int(os.getenv("NEWS_POLL_INTERVAL", 7200))   # 2 hours
MAX_AGE_HOURS = int(os.getenv("NEWS_MAX_AGE_HOURS",   48))   # drop articles older than this

# ── RSS Feed Sources ────────────────────────────────────────────────────────

GLOBAL_FEEDS = [
    ("NPR Top News",     "https://feeds.npr.org/1001/rss.xml"),           # replaced dead Reuters
    ("The Guardian",     "https://www.theguardian.com/world/rss"),         # replaced dead AP
    ("BBC World",        "http://feeds.bbci.co.uk/news/world/rss.xml"),
    ("White House",      "https://www.whitehouse.gov/feed/"),
    ("Politico",         "https://rss.politico.com/politics-news.xml"),
    ("MarketWatch",      "https://feeds.marketwatch.com/marketwatch/topstories/"),
    ("Yahoo Finance",    "https://finance.yahoo.com/news/rssindex"),
    ("WSJ Markets",      "https://feeds.content.dowjones.io/public/rss/mw_marketpulse"),
]

CYBER_FEEDS = [
    ("Krebs on Security", "https://krebsonsecurity.com/feed/"),
    ("Bleeping Computer", "https://www.bleepingcomputer.com/feed/"),
    ("Dark Reading",      "https://www.darkreading.com/rss.xml"),
    ("SANS ISC",          "https://isc.sans.edu/rssfeed_full.xml"),
    ("The Hacker News",   "https://feeds.feedburner.com/TheHackersNews"),
    ("Defense One",       "https://www.defenseone.com/rss/all/"),
    ("Breaking Defense",  "https://breakingdefense.com/feed/"),
    ("CISA Alerts",       "https://www.cisa.gov/uscert/ncas/alerts.xml"),
]

CYBER_KEYWORDS = [
    "cyber", "hack", "breach", "vulnerability", "ransomware", "malware",
    "ai", "artificial intelligence", "machine learning", "dib", "defense",
    "cmmc", "dod", "pentagon", "contractor", "classified", "national security",
    "zero day", "exploit", "phishing", "apt",
]

FINANCE_KEYWORDS = [
    "stock", "market", "earnings", "fed", "interest rate", "inflation",
    "recession", "gdp", "jobs", "unemployment", "s&p", "nasdaq", "dow",
    "treasury", "bond", "yield", "ipo", "merger", "acquisition",
]


def article_id(url: str) -> str:
    return hashlib.md5(url.encode()).hexdigest()[:12]


def parse_date(entry) -> str:
    published = entry.get("published_parsed") or entry.get("updated_parsed")
    if published:
        return datetime(*published[:6], tzinfo=timezone.utc).isoformat()
    return datetime.now(timezone.utc).isoformat()


def is_fresh(article: dict) -> bool:
    """Return True if article is within MAX_AGE_HOURS old."""
    try:
        pub_str = article.get("published_at", "")
        pub = datetime.fromisoformat(pub_str.replace("Z", "+00:00"))
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - pub) < timedelta(hours=MAX_AGE_HOURS)
    except Exception:
        return True  # keep if date can't be parsed


def fetch_feed(name: str, url: str, category: str) -> list:
    try:
        feed = feedparser.parse(url, agent="Mozilla/5.0 (compatible; DashboardRSS/1.0)")
        articles = []
        for entry in feed.entries[:15]:
            title   = entry.get("title", "")
            summary = entry.get("summary", "") or entry.get("description", "")
            link    = entry.get("link", "")
            if not title or not link:
                continue
            articles.append({
                "id":              article_id(link),
                "title":           title,
                "summary":         summary[:400] if summary else None,
                "url":             link,
                "source":          name,
                "published_at":    parse_date(entry),
                "category":        category,
                "tickers":         [],
                "sentiment":       None,
                "sentiment_score": None,
                "tags":            [],
            })
        return articles
    except Exception as e:
        log.warning(f"Feed error {name}: {e}")
        return []


def fetch_stock_news(tickers: list) -> list:
    articles = []
    seen = set()
    for ticker in tickers:
        try:
            t = yf.Ticker(ticker)
            for item in (t.news or [])[:5]:
                url = item.get("link", "")
                if not url or url in seen:
                    continue
                seen.add(url)
                articles.append({
                    "id":              article_id(url),
                    "title":           item.get("title", ""),
                    "summary":         None,
                    "url":             url,
                    "source":          item.get("publisher", "Yahoo Finance"),
                    "published_at":    datetime.utcfromtimestamp(
                                           item.get("providerPublishTime", 0)
                                       ).replace(tzinfo=timezone.utc).isoformat(),
                    "category":        "finance",
                    "tickers":         [ticker],
                    "sentiment":       None,
                    "sentiment_score": None,
                    "tags":            [],
                })
        except Exception as e:
            log.warning(f"yfinance news error {ticker}: {e}")
    return articles


def is_cyber(title: str, summary: str) -> bool:
    text = (title + " " + (summary or "")).lower()
    return any(kw in text for kw in CYBER_KEYWORDS)


def is_finance(title: str, summary: str) -> bool:
    text = (title + " " + (summary or "")).lower()
    return any(kw in text for kw in FINANCE_KEYWORDS)


def match_tickers(title: str, summary: str, tickers: list) -> list:
    import re
    text = (title + " " + (summary or "")).upper()
    matched = []
    for t in tickers:
        # Word-boundary match so "AMD" doesn't hit "AMENDED", "VTI" doesn't hit "ACTIVITIES"
        if re.search(r'\b' + re.escape(t) + r'\b', text):
            matched.append(t)
    return matched


def deduped_sorted(articles: list) -> list:
    seen = {}
    for a in articles:
        if a["id"] not in seen:
            seen[a["id"]] = a
    return sorted(seen.values(), key=lambda x: x["published_at"], reverse=True)


def poll(r: redis.Redis):
    # Get held tickers from portfolio cache
    raw_holdings = r.get("portfolio:holdings")
    tickers = []
    if raw_holdings:
        tickers = [h["ticker"] for h in json.loads(raw_holdings)]

    espp_ticker = r.get("vault:ESPP_TICKER") or os.getenv("ESPP_TICKER", "AAPL")
    if espp_ticker not in tickers:
        tickers.append(espp_ticker)

    # Fetch all feeds
    stock_news = fetch_stock_news(tickers)

    global_articles = []
    for name, url in GLOBAL_FEEDS:
        global_articles.extend(fetch_feed(name, url, "global"))

    cyber_articles = []
    for name, url in CYBER_FEEDS:
        cyber_articles.extend(fetch_feed(name, url, "cyber"))

    # Tag global articles
    for a in global_articles:
        if is_finance(a["title"], a["summary"]):
            a["tags"].append("finance")
        a["tickers"] = match_tickers(a["title"], a["summary"], tickers)

    # Dedupe, sort, and drop stale articles
    stock_out  = [a for a in deduped_sorted(stock_news)      if is_fresh(a)]
    global_out = [a for a in deduped_sorted(global_articles) if is_fresh(a)]
    cyber_out  = [a for a in deduped_sorted(cyber_articles)  if is_fresh(a)]

    # TTL: 3× poll interval so articles survive until next cycle + buffer
    ttl = POLL_INTERVAL * 3

    global_json = json.dumps(global_out[:60], default=str)
    cyber_json  = json.dumps(cyber_out[:40],  default=str)

    r.setex("news:stocks", ttl, json.dumps(stock_out[:50], default=str))
    r.setex("news:global", ttl, global_json)
    r.setex("news:cyber",  ttl, cyber_json)

    # Push fresh articles to all connected clients
    r.publish("news:global", global_json)
    r.publish("news:cyber",  cyber_json)

    # Signal the API to refresh AI digests shortly. The API debounces this
    # (repeat polls reset the timer) and skips digests that are still fresh,
    # so Ollama only regenerates when the news has actually settled.
    r.publish("schedule:ai_digest", json.dumps({
        "after_seconds": 180,
        "polled_at": datetime.now(timezone.utc).isoformat(),
    }))

    log.info(
        f"News updated: {len(stock_out)} stock, {len(global_out)} global, "
        f"{len(cyber_out)} cyber | next poll in {POLL_INTERVAL // 60}m | "
        f"AI digest refresh requested in 3m"
    )


if __name__ == "__main__":
    r = redis.from_url(REDIS_URL, decode_responses=True)
    while True:
        try:
            poll(r)
        except Exception as e:
            log.error(f"News poll error: {e}")
        time.sleep(POLL_INTERVAL)
