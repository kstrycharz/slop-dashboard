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
from datetime import datetime, timezone, timedelta

import feedparser
import httpx
import redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s [truth] %(message)s")
log = logging.getLogger(__name__)

REDIS_URL     = os.getenv("REDIS_URL", "redis://redis:6379")
POLL_INTERVAL = int(os.getenv("TRUTH_POLL_INTERVAL", 300))   # 5 minutes
MAX_POSTS     = int(os.getenv("TRUTH_MAX_POSTS", 20))
MAX_AGE_HOURS = int(os.getenv("TRUTH_MAX_AGE_HOURS", 24))    # drop posts older than this

ACCOUNT_ID = "107780257626128497"  # @realDonaldTrump
API_URL    = f"https://truthsocial.com/api/v1/accounts/{ACCOUNT_ID}/statuses"
RSS_URL    = "https://trumpstruth.org/feed"
UA         = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

TAG_RE = re.compile(r"<[^>]+>")

# Post id -> media list, kept across polls so each media post's status page
# is only scraped once. Bounded since the worker runs for weeks.
_media_cache: dict = {}


def strip_html(s: str) -> str:
    # Paragraph breaks become double spaces so multi-paragraph posts stay readable
    s = re.sub(r"</p>\s*<p>", "  ", s or "")
    return html.unescape(TAG_RE.sub("", s)).strip()


def fetch_media(status_url: str) -> list:
    """Scrape a trumpstruth.org status page for attachment URLs.
    Returns [{"type": "image"|"video", "url": ...}]. Images live on the
    mirror's archive (linodeobjects), videos on Truth Social's CDN."""
    try:
        resp = httpx.get(status_url, headers={"User-Agent": UA}, timeout=15)
        resp.raise_for_status()
        m = re.search(r"status__attachments(.*?)status__footer", resp.text, re.S)
        if not m:
            return []
        block = m.group(1)
        media = [{"type": "video", "url": u} for u in re.findall(r'<video[^>]+src="([^"]+)"', block)]
        media += [{"type": "image", "url": u} for u in re.findall(r'<img[^>]+src="([^"]+)"', block)]
        return media
    except Exception as e:
        log.warning(f"media fetch failed for {status_url}: {e}")
        return []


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
        images = [a.get("preview_url") or a.get("url") for a in media
                  if a.get("type") == "image" and (a.get("preview_url") or a.get("url"))]
        if not text and media and not images:
            text = f"[{(media[0].get('type') or 'media').capitalize()} post]"
        if not text and not images:
            continue
        posts.append({
            "id":           s["id"],
            "text":         text[:600],
            "url":          s.get("url") or s.get("uri"),
            "published_at": s.get("created_at"),
            "is_retruth":   bool(s.get("reblog")),
            "has_media":    bool(media),
            "images":       images[:4],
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
        post_id = link.rstrip("/").split("/")[-1]
        is_retruth = text.startswith("RT @")
        has_media = False
        images = []
        if text.startswith("[No Title]"):  # mirror's placeholder for media-only posts
            has_media = True
            if post_id not in _media_cache:
                if len(_media_cache) > 200:
                    _media_cache.clear()
                _media_cache[post_id] = fetch_media(link)
            media = _media_cache[post_id]
            images = [m["url"] for m in media if m["type"] == "image"][:4]
            if images:
                text = ""
            elif any(m["type"] == "video" for m in media):
                text = "[Video post]"
            else:
                text = "[Media post]"
        published = e.get("published_parsed")
        ts = (datetime(*published[:6], tzinfo=timezone.utc).isoformat()
              if published else datetime.now(timezone.utc).isoformat())
        posts.append({
            "id":           post_id,
            "text":         text[:600],
            "url":          link,
            "published_at": ts,
            "is_retruth":   is_retruth,
            "has_media":    has_media,
            "images":       images,
        })
    return posts


def is_fresh(post: dict) -> bool:
    """Return True if post is within MAX_AGE_HOURS old."""
    try:
        pub = datetime.fromisoformat(post["published_at"].replace("Z", "+00:00"))
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - pub) < timedelta(hours=MAX_AGE_HOURS)
    except Exception:
        return True  # keep if date can't be parsed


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

    posts = [p for p in posts if is_fresh(p)]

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
