import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from routers import portfolio, espp, news, ai, admin
from services import ollama as ollama_service
from services import websocket as ws_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s [api] %(message)s")

FRONTEND_DIR = os.getenv("FRONTEND_DIR", "/frontend")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Redis pub/sub listener for WebSocket fan-out
    listener_task = asyncio.create_task(ws_service.redis_listener())
    # Preload AI models in the background so first requests don't cold-start
    warmup_task = asyncio.create_task(ollama_service.warmup())
    yield
    for task in (listener_task, warmup_task):
        task.cancel()
    await ollama_service.close()


app = FastAPI(
    title="Personal Intelligence Dashboard API",
    version="1.0.0",
    lifespan=lifespan,
)

_cors_raw = os.getenv("CORS_ORIGINS", "*")
_cors_origins = [o.strip() for o in _cors_raw.split(",")] if _cors_raw != "*" else ["*"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1024)

app.include_router(portfolio.router)
app.include_router(espp.router)
app.include_router(news.router)
app.include_router(ai.router)
app.include_router(admin.router)   # not in schema — admin only


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/")
async def serve_dashboard():
    return FileResponse(os.path.join(FRONTEND_DIR, "Dashboard.html"))


@app.get("/admin")
async def serve_admin():
    return FileResponse(os.path.join(FRONTEND_DIR, "admin.html"))


@app.get("/mobile")
async def serve_mobile():
    return FileResponse(os.path.join(FRONTEND_DIR, "mobile.html"))


# Serve frontend assets — mount at both /static and root-relative paths the HTML expects
if os.path.isdir(FRONTEND_DIR):
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="frontend")
    js_dir = os.path.join(FRONTEND_DIR, "js")
    if os.path.isdir(js_dir):
        app.mount("/js", StaticFiles(directory=js_dir), name="js")

@app.get("/styles.css")
async def serve_css():
    return FileResponse(os.path.join(FRONTEND_DIR, "styles.css"))


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await ws_service.connect(websocket)
    try:
        while True:
            # Data is pushed via Redis pub/sub; inbound traffic is just the
            # client heartbeat, which we echo so the client can detect a
            # half-dead connection and reconnect.
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_json({"channel": "sys:pong", "data": {}})
    except WebSocketDisconnect:
        ws_service.disconnect(websocket)
    except Exception:
        ws_service.disconnect(websocket)
