"""
Polls President Trump's Truth Social posts (@realDonaldTrump).
Primary: the trumpstruth.org RSS mirror (Roll Call's archive) — Truth Social's
own API is fronted by Cloudflare, which 403s Python TLS fingerprints even with
a browser UA, so the direct API is only a fallback in case the mirror dies.
Publishes 'truth:posts' for WebSocket fan-out.
"""
import html
import json
import logging
import os
import re
import time
from datetime import datetime, timezone

import feedparser
import httpx
import redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s [truth] %(message)s")
log = logging.getLogger(__name__)

REDIS_URL     = os.getenv("REDIS_URL", "redis://redis:6379")
POLL_INTERVAL = int(os.getenv("TRUTH_POLL_INTERVAL", 300))   # 5 minutes
MAX_POSTS     = int(os.getenv("TRUTH_MAX_POSTS", 20))

ACCOUNT_ID = "107780257626128497"  # @realDonaldTrump
API_URL    = f"https://truthsocial.com/api/v1/accounts/{ACCOUNT_ID}/statuses"
RSS_URL    = "https://trumpstruth.org/feed"
UA         = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

TAG_RE = re.compile(r"<[^>]+>")


def strip_html(s: str) -> str:
    # Paragraph breaks become double spaces so multi-paragraph posts stay readable
    s = re.sub(r"</p>\s*<p>", "  ", s or "")
    return html.unescape(TAG_RE.sub("", s)).strip()


def fetch_api() -> list:
    resp = httpx.get(
        API_URL,
        params={"exclude_replies": "true", "limit": MAX_POSTS},
        headers={"User-Agent": UA},
        timeout=20,
    )
    resp.raise_for_status()
    posts = []
    for s in resp.json():
        reblog = s.get("reblog") or {}
        text = strip_html(s.get("content", ""))
        if not text and reblog:
            text = strip_html(reblog.get("content", ""))
        media = s.get("media_attachments") or reblog.get("media_attachments") or []
        if not text and media:
            text = f"[{(media[0].get('type') or 'media').capitalize()} post]"
        if not text:
            continue
        posts.append({
            "id":           s["id"],
            "text":         text[:600],
            "url":          s.get("url") or s.get("uri"),
            "published_at": s.get("created_at"),
            "is_retruth":   bool(s.get("reblog")),
            "has_media":    bool(media),
        })
    # Pinned posts come first regardless of age — keep the feed chronological
    posts.sort(key=lambda p: p["published_at"] or "", reverse=True)
    return posts


def fetch_rss() -> list:
    feed = feedparser.parse(RSS_URL, agent=UA)
    posts = []
    for e in feed.entries[:MAX_POSTS]:
        text = strip_html(e.get("title", ""))
        link = e.get("link", "")
        if not text or not link:
            continue
        is_retruth = text.startswith("RT @")
        has_media = False
        if text.startswith("[No Title]"):  # mirror's placeholder for media-only posts
            text = "[Media post]"
            has_media = True
        published = e.get("published_parsed")
        ts = (datetime(*published[:6], tzinfo=timezone.utc).isoformat()
              if published else datetime.now(timezone.utc).isoformat())
        posts.append({
            "id":           link.rstrip("/").split("/")[-1],
            "text":         text[:600],
            "url":          link,
            "published_at": ts,
            "is_retruth":   is_retruth,
            "has_media":    has_media,
        })
    return posts


def poll(r: redis.Redis):
    source = "trumpstruth.org"
    try:
        posts = fetch_rss()
    except Exception as e:
        log.warning(f"RSS mirror failed ({e}) — trying Truth Social API directly")
        posts = []
    if not posts:
        source = "truthsocial"
        posts = fetch_api()

    if not posts:
        log.warning("No posts fetched — keeping previous cache")
        return

    payload = json.dumps(posts, default=str)
    # TTL: 6× poll interval so posts survive transient outages of both sources
    r.setex("truth:posts", POLL_INTERVAL * 6, payload)
    r.publish("truth:posts", payload)
    log.info(f"Truth posts updated: {len(posts)} via {source} | next poll in {POLL_INTERVAL // 60}m")


if __name__ == "__main__":
    r = redis.from_url(REDIS_URL, decode_responses=True)
    while True:
        try:
            poll(r)
        except Exception as e:
            log.error(f"Truth poll error: {e}")
        time.sleep(POLL_INTERVAL)
