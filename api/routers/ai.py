import json
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from services import cache, digests, ollama

router = APIRouter(prefix="/ai", tags=["ai"])


@router.get("/analyze-portfolio")
async def analyze_portfolio():
    """On-demand portfolio analysis. Returns cached result if fresh;
    fresh results are also broadcast to all WebSocket clients."""
    result = await digests.generate_portfolio()
    if not result:
        raise HTTPException(503, "Portfolio data not available yet.")
    return result


@router.get("/briefing/stream")
async def briefing_stream():
    """SSE endpoint — streams tokens from Ollama as they're generated."""
    async def _generate():
        # Cached? Send full text as one chunk then DONE
        cached = await cache.get("ai:briefing")
        if cached:
            text = cached.get("briefing", "") if isinstance(cached, dict) else str(cached)
            model = cached.get("model", ollama.OLLAMA_BRIEFING_MODEL) if isinstance(cached, dict) else ollama.OLLAMA_BRIEFING_MODEL
            gen_at = cached.get("generated_at", "") if isinstance(cached, dict) else ""
            yield f"data: {json.dumps({'token': text, 'cached': True})}\n\n"
            yield f"data: {json.dumps({'done': True, 'model': model, 'generated_at': gen_at})}\n\n"
            return

        summary  = await cache.get("portfolio:summary")
        holdings = await cache.get("portfolio:holdings")

        if not summary or not holdings:
            msg = "Portfolio data not yet available — market may be closed or sync pending."
            yield f"data: {json.dumps({'token': msg, 'cached': True})}\n\n"
            yield f"data: {json.dumps({'done': True, 'model': 'none', 'generated_at': datetime.now(timezone.utc).isoformat()})}\n\n"
            return

        snapshot = ollama.build_briefing_snapshot(
            summary=summary,
            holdings=holdings,
            movers=await cache.get("portfolio:movers"),
            news_stocks=await cache.get("news:stocks"),
            news_global=await cache.get("news:global"),
            news_cyber=await cache.get("news:cyber"),
            weather=await cache.get("weather:current"),
        )

        full_text = ""
        try:
            async for token in ollama.stream_briefing(snapshot):
                full_text += token
                yield f"data: {json.dumps({'token': token})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
            return

        gen_at = datetime.now(timezone.utc).isoformat()
        clean_text = ollama.sanitize_briefing(full_text)
        if clean_text != full_text:
            # leaked meta-notes were streamed live — replace the client's text
            yield f"data: {json.dumps({'token': clean_text, 'cached': True})}\n\n"
        result = {"briefing": clean_text, "model": ollama.OLLAMA_BRIEFING_MODEL, "generated_at": gen_at}
        await cache.set("ai:briefing", result, ttl_key="ai_briefing")
        # Publish through Redis — every API process pushes to its WS clients
        await cache.publish("ai:briefing", result)
        yield f"data: {json.dumps({'done': True, 'model': ollama.OLLAMA_BRIEFING_MODEL, 'generated_at': gen_at})}\n\n"

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/briefing")
async def get_briefing():
    result = await digests.generate_briefing()
    if not result:
        return {
            "briefing": "Portfolio data not yet available — market may be closed or sync pending.",
            "model": "none",
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
    return result


@router.get("/global-digest")
async def get_global_digest():
    result = await digests.generate_global()
    if not result:
        raise HTTPException(503, "Global news not available yet.")
    return result


@router.get("/cyber-digest")
async def get_cyber_digest():
    result = await digests.generate_cyber()
    if not result:
        raise HTTPException(503, "Cyber news not available yet.")
    return result


@router.get("/status")
async def ai_status():
    return await ollama.health()
