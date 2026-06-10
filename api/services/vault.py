"""
Secret storage — two backends:
  1. Infisical (when INFISICAL_TOKEN + INFISICAL_PROJECT_ID are set)
  2. Redis (fallback — secrets stored under vault:* keys, internal network only)
"""
import os
import logging
import httpx
from services.cache import get_redis

log = logging.getLogger(__name__)

INFISICAL_URL   = os.getenv("INFISICAL_URL", "http://infisical:8080")
INFISICAL_TOKEN = os.getenv("INFISICAL_TOKEN", "").strip()
PROJECT_ID      = os.getenv("INFISICAL_PROJECT_ID", "").strip()
ENVIRONMENT     = os.getenv("INFISICAL_ENVIRONMENT", "prod")

def _infisical_ready() -> bool:
    return bool(INFISICAL_TOKEN and PROJECT_ID)

def _headers():
    return {"Authorization": f"Bearer {INFISICAL_TOKEN}", "Content-Type": "application/json"}


# ── Health ─────────────────────────────────────────────────────────────────────

async def health() -> dict:
    if _infisical_ready():
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.get(f"{INFISICAL_URL}/api/status")
                r.raise_for_status()
                secrets = await _list_secrets(client)
                return {"ok": True, "vault_url": INFISICAL_URL, "backend": "infisical", "secrets_count": len(secrets)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # Redis fallback
    try:
        r = await get_redis()
        keys = await r.keys("vault:*")
        return {"ok": True, "vault_url": "redis://redis:6379", "backend": "redis", "secrets_count": len(keys)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── Get ────────────────────────────────────────────────────────────────────────

async def get(key: str) -> str | None:
    if _infisical_ready():
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.get(
                    f"{INFISICAL_URL}/api/v3/secrets/raw/{key}",
                    headers=_headers(),
                    params={"workspaceId": PROJECT_ID, "environment": ENVIRONMENT},
                )
                if r.status_code == 200:
                    return r.json().get("secret", {}).get("secretValue")
        except Exception as e:
            log.warning(f"Infisical get {key} failed: {e}")

    # Redis fallback
    try:
        r = await get_redis()
        val = await r.get(f"vault:{key}")
        if val:
            return val
    except Exception as e:
        log.warning(f"Redis vault get {key} failed: {e}")

    return os.getenv(key)


# ── Set ────────────────────────────────────────────────────────────────────────

async def set(key: str, value: str) -> None:
    if _infisical_ready():
        async with httpx.AsyncClient(timeout=10) as client:
            payload = {"workspaceId": PROJECT_ID, "environment": ENVIRONMENT, "secretValue": value, "type": "shared"}
            r = await client.patch(f"{INFISICAL_URL}/api/v3/secrets/raw/{key}", headers=_headers(), json=payload)
            if r.status_code == 404:
                r = await client.post(f"{INFISICAL_URL}/api/v3/secrets/raw/{key}", headers=_headers(), json=payload)
            r.raise_for_status()
            log.info(f"Infisical secret set: {key}")
        return

    # Redis fallback — no TTL, persists until cleared
    r = await get_redis()
    await r.set(f"vault:{key}", value)
    log.info(f"Redis vault secret set: {key}")


# ── Clear ──────────────────────────────────────────────────────────────────────

async def clear_all() -> None:
    r = await get_redis()
    keys = await r.keys("vault:*")
    if keys:
        await r.delete(*keys)
    log.warning(f"Vault cleared: {len(keys)} secrets deleted from Redis")


# ── Helpers ────────────────────────────────────────────────────────────────────

async def _list_secrets(client: httpx.AsyncClient) -> list:
    if not _infisical_ready():
        return []
    r = await client.get(
        f"{INFISICAL_URL}/api/v3/secrets/raw",
        headers=_headers(),
        params={"workspaceId": PROJECT_ID, "environment": ENVIRONMENT},
    )
    return r.json().get("secrets", []) if r.status_code == 200 else []
