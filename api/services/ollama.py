import asyncio
import json
import logging
import os
import re
from typing import Any, Optional

import httpx

log = logging.getLogger(__name__)

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://ollama:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "phi3:mini")
OLLAMA_BRIEFING_MODEL = os.getenv("OLLAMA_BRIEFING_MODEL", "phi3-briefing")
OLLAMA_JSON_MODEL = os.getenv("OLLAMA_JSON_MODEL", "gemma2:2b")  # better at structured JSON output

# Keep models resident in memory between requests — avoids ~20-60s cold loads
# on every digest. Override with e.g. "5m" on RAM-constrained hosts.
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")

# Ollama runs with OLLAMA_NUM_PARALLEL=1; serializing client-side keeps queued
# requests from burning their timeout while an earlier generation runs.
_MAX_CONCURRENCY = int(os.getenv("OLLAMA_MAX_CONCURRENCY", "1"))
_semaphore = asyncio.Semaphore(_MAX_CONCURRENCY)

# Single pooled client for all calls (created lazily on the running loop).
_client: Optional[httpx.AsyncClient] = None


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            base_url=OLLAMA_HOST,
            timeout=httpx.Timeout(120, connect=5),
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        )
    return _client


async def close():
    global _client
    if _client and not _client.is_closed:
        await _client.aclose()
    _client = None


SYSTEM_PROMPTS = {
    "portfolio_analyst": """You are a concise portfolio analyst. Using only the data provided, write exactly 3 plain-text sentences separated by spaces. Do not use markdown, bullet points, headers, or JSON. Do not invent any numbers or tickers not present in the data. Sentence 1: state whether the portfolio is up or down today and the total equity value. Sentence 2: name the top gaining and top losing ticker with their day percentages. Sentence 3: state one risk or notable item from the news headlines. Output only the 3 sentences and nothing else.""",

    "news_sentiment": """You are a financial news sentiment analyzer.
Given a headline and summary, return a sentiment score from -1.0 (very negative) to 1.0 (very positive)
and a one-sentence impact assessment. Output valid JSON only.""",

    "daily_briefing": """You are a personal financial briefing writer. You receive market and news data. Write a short plain-text briefing of at most 3 sentences, using ONLY facts present in the data.

Sentence 1 — Portfolio: whether the portfolio is up or down today, the leading and lagging tickers with their day percentages, and the total equity. Example shape: "Portfolio is up today — XYZ leads at 2.1%, ABC lags at -1.4%, with overall equity at $12,345.67."
Sentence 2 — Markets: paraphrase the most important stock or market headline provided.
Sentence 3 — World: paraphrase the most significant remaining headline provided.

Hard rules:
- Exactly 3 sentences. Stop immediately after the period of the third sentence.
- NEVER invent tickers, prices, percentages, or news that are not in the data.
- If the data for a sentence is missing, write fewer sentences. Do not explain why.
- Output ONLY the briefing prose. Never mention these instructions, the data format, field names, JSON, or anything you skipped or omitted. No notes, no parentheticals about your process, no markdown.""",

    "cyber_digest": """You output ONLY this JSON structure, nothing else:
{"digest":"string","items":[{"headline":"string","tags":["string"],"priority":"string"}]}
The "digest" field is a 2-sentence summary of the most critical cybersecurity and defense news.
The "items" array has up to 5 entries. Each tag is one of: cmmc, ai, dib, threat, policy, breach.
Each priority is one of: high, medium, low. No markdown. No explanation. Just the JSON.""",

    "global_digest": """You output ONLY this JSON structure, nothing else:
{"digest":"string"}
The "digest" is 1-2 sentences summarizing the single most important story from the provided headlines. Be specific — name the event, country, or company. Use plain text only. No markdown. Just the JSON.""",
}


# Small models occasionally narrate their instructions ("(Note: ... as
# instructed)") or cite internal snapshot field names as if they were sources.
# Strip parenthetical meta-notes, then drop any sentence that references the
# prompt's internals.
_META_NOTE_RE = re.compile(r"\s*[(\[](?:note|n\.b\.|meta|remark)\b[^)\]]*[)\]]", re.I)
_INTERNAL_TERMS_RE = re.compile(
    r"watch_headlines|top_winner|top_loser|portfolio_summary|total_equity"
    r"|as instructed|json context|structured json|these instructions", re.I)


def sanitize_briefing(text: str, max_sentences: int = 4) -> str:
    text = _META_NOTE_RE.sub(" ", text or "")
    sentences = re.split(r"(?<=[.!?])\s+", text)
    kept = [s for s in sentences if s and not _INTERNAL_TERMS_RE.search(s)]
    # phi3 sometimes ignores the length rule — clamp so the card stays a briefing
    kept = kept[:max_sentences]
    return re.sub(r"\s{2,}", " ", " ".join(kept)).strip()


def _strip_code_fences(text: str) -> str:
    """Strip markdown code fences the model sometimes wraps JSON in."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]  # drop opening fence line
    if text.endswith("```"):
        text = text.rsplit("```", 1)[0]
    return text.strip()


def _chat_payload(system: str, user_content: str, model: str | None, json_mode: bool, stream: bool) -> dict:
    payload = {
        "model": model or OLLAMA_MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ],
        "stream": stream,
        "keep_alive": OLLAMA_KEEP_ALIVE,
        "options": {"temperature": 0.15, "num_predict": 1024},
    }
    if json_mode:
        payload["format"] = "json"
    return payload


async def _chat(
    system: str,
    user_content: str,
    timeout: int = 60,
    model: str | None = None,
    json_mode: bool = False,
    retries: int = 1,
) -> str:
    payload = _chat_payload(system, user_content, model, json_mode, stream=False)
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            async with _semaphore:
                r = await _get_client().post("/api/chat", json=payload, timeout=timeout)
                r.raise_for_status()
                return r.json()["message"]["content"]
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last_exc = e
            if attempt < retries:
                log.warning("ollama %s attempt %d failed (%s), retrying", payload["model"], attempt + 1, e)
                await asyncio.sleep(1.5)
    raise last_exc  # type: ignore[misc]


async def warmup():
    """Preload the briefing + JSON models so the first real request is fast.
    A 1-token generate loads the model into memory with keep_alive applied."""
    for model in dict.fromkeys([OLLAMA_BRIEFING_MODEL, OLLAMA_JSON_MODEL]):
        try:
            async with _semaphore:
                await _get_client().post("/api/generate", json={
                    "model": model,
                    "prompt": "hi",
                    "stream": False,
                    "keep_alive": OLLAMA_KEEP_ALIVE,
                    "options": {"num_predict": 1},
                }, timeout=300)
            log.info("ollama warmup: %s loaded", model)
        except Exception as e:
            log.warning("ollama warmup failed for %s: %s", model, e)


async def analyze_portfolio(
    holdings: list,
    movers: list,
    stock_headlines: list | None = None,
    finance_headlines: list | None = None,
    headlines: list | None = None,  # legacy compat
) -> dict:
    slim = [
        {
            "ticker": h.get("ticker"),
            "name": h.get("name", ""),
            "day_pct": h.get("percent_change_today"),
            "total_return_pct": h.get("total_return_percent"),
            "equity": h.get("equity"),
        }
        for h in (holdings or [])
    ]
    # Accept old single-list call or new split lists
    stock_hl = stock_headlines or headlines or []
    finance_hl = finance_headlines or []
    context = json.dumps({
        "holdings": slim,
        "top_movers": movers[:5],
        "stock_news": stock_hl[:12],
        "finance_and_macro_news": finance_hl[:10],
    }, default=str)
    try:
        raw = await _chat(
            SYSTEM_PROMPTS["portfolio_analyst"],
            f"Portfolio data:\n{context}",
            timeout=90, model=OLLAMA_BRIEFING_MODEL, json_mode=False,
        )
        log.info("portfolio analysis raw: %r", raw[:400])
        summary = _strip_code_fences(raw.strip())
        if not summary:
            summary = "Portfolio analysis unavailable — model returned empty response."
    except Exception as e:
        log.error("portfolio analysis failed: %s", e)
        summary = f"Portfolio analysis unavailable — {e}"
    return {"signals": [], "top_risk": "", "summary": summary}


async def score_sentiment(title: str, summary: str, tickers: list) -> dict:
    context = f"Headline: {title}\nSummary: {summary}\nRelated tickers: {', '.join(tickers)}"
    raw = await _chat(SYSTEM_PROMPTS["news_sentiment"], context, timeout=30)
    try:
        return json.loads(_strip_code_fences(raw))
    except Exception:
        return {"sentiment": "neutral", "score": 0.0, "impact": raw}


def build_briefing_snapshot(
    summary: dict | None,
    holdings: list | None,
    movers: list | None,
    news_stocks: list | None,
    news_global: list | None,
    news_cyber: list | None,
    weather: dict | None,
) -> dict:
    """
    Assembles a curated context snapshot for the briefing model.
    Pre-computes key signals so the model just fills in a template.
    The model never calls Robinhood — only sees this snapshot.
    """
    h_list = holdings or []
    s = summary or {}

    # Pick biggest winner and loser by today's % change
    sorted_by_day = sorted(
        [h for h in h_list if h.get("percent_change_today") is not None],
        key=lambda h: float(h.get("percent_change_today", 0)),
    )
    top_loser  = sorted_by_day[0]  if sorted_by_day else None
    top_winner = sorted_by_day[-1] if sorted_by_day else None

    def _pick(h, fields):
        return {f: h[f] for f in fields if f in h} if h else None

    keep = ["ticker", "name", "percent_change_today", "dollar_change_today", "equity"]

    # Top 5 watch headlines — stock news first, then global, then cyber
    def _headlines(arts, n):
        return [a["title"] for a in (arts or [])[:n] if a.get("title")]

    watch_headlines = (
        _headlines(news_stocks, 3) +
        _headlines(news_global, 3) +
        _headlines(news_cyber, 2)
    )

    wx = (weather or {}).get("current", {})

    return {
        "total_equity":   s.get("total_equity"),
        "daily_change_pct": s.get("daily_change_percent"),
        "daily_change_dollar": s.get("daily_change_dollar"),
        "top_winner":     _pick(top_winner, keep),
        "top_loser":      _pick(top_loser, keep),
        "top_holdings":   [_pick(h, keep) for h in sorted(h_list, key=lambda h: float(h.get("equity", 0)), reverse=True)[:3]],
        "watch_headlines": watch_headlines,
        "weather": {
            "condition": wx.get("condition"),
            "temp_f": wx.get("temperature_f"),
            "location": wx.get("location"),
        } if wx else {},
    }


async def generate_briefing(snapshot: dict) -> str:
    context = json.dumps(snapshot, default=str)
    text = await _chat(
        SYSTEM_PROMPTS["daily_briefing"],
        f"Generate my morning briefing from this context:\n{context}",
        timeout=90,
        model=OLLAMA_BRIEFING_MODEL,
    )
    return sanitize_briefing(text)


async def stream_briefing(snapshot: dict):
    """Async generator yielding text tokens from Ollama streaming API."""
    context = json.dumps(snapshot, default=str)
    payload = _chat_payload(
        SYSTEM_PROMPTS["daily_briefing"],
        f"Generate my morning briefing from this context:\n{context}",
        model=OLLAMA_BRIEFING_MODEL, json_mode=False, stream=True,
    )
    async with _semaphore:
        async with _get_client().stream("POST", "/api/chat", json=payload, timeout=180) as r:
            r.raise_for_status()
            async for line in r.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                    token = chunk.get("message", {}).get("content", "")
                    if token:
                        yield token
                    if chunk.get("done"):
                        break
                except Exception:
                    pass


async def global_digest(articles: list) -> dict:
    slim = [{"title": a.get("title", ""), "source": a.get("source", "")} for a in (articles or [])[:10]]
    context = json.dumps({"articles": slim}, default=str)
    raw = await _chat(SYSTEM_PROMPTS["global_digest"], context, timeout=90, model=OLLAMA_JSON_MODEL, json_mode=True)
    try:
        parsed = json.loads(_strip_code_fences(raw))
        return {"digest": parsed.get("digest") or parsed.get("summary") or ""}
    except Exception:
        return {"raw": raw, "parse_error": True}


async def cyber_digest(articles: list) -> dict:
    # Slim articles — only title + source, top 10 by recency
    slim = [{"title": a.get("title", ""), "source": a.get("source", "")} for a in (articles or [])[:10]]
    context = json.dumps({"articles": slim}, default=str)
    raw = await _chat(SYSTEM_PROMPTS["cyber_digest"], context, timeout=120, model=OLLAMA_JSON_MODEL, json_mode=True)
    try:
        parsed = json.loads(_strip_code_fences(raw))
        # Normalize — frontend expects "digest" string + "items" array
        digest_text = (
            parsed.get("digest")
            or parsed.get("summary")
            or parsed.get("overview")
            or ""
        )
        items = parsed.get("items") or parsed.get("articles") or []
        return {"digest": digest_text, "items": items}
    except Exception:
        return {"raw": raw, "parse_error": True}


async def health() -> dict:
    try:
        r = await _get_client().get("/api/tags", timeout=5)
        models = [m["name"] for m in r.json().get("models", [])]
        loaded = []
        try:
            ps = await _get_client().get("/api/ps", timeout=5)
            loaded = [m["name"] for m in ps.json().get("models", [])]
        except Exception:
            pass
        return {
            "status": "ok",
            "models": models,
            "loaded": loaded,
            "briefing_model": OLLAMA_BRIEFING_MODEL,
            "json_model": OLLAMA_JSON_MODEL,
            "keep_alive": OLLAMA_KEEP_ALIVE,
        }
    except Exception as e:
        return {"status": "unavailable", "error": str(e)}
