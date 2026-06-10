from fastapi import APIRouter, HTTPException
from services import cache
from models.portfolio import ESPPHolding

router = APIRouter(prefix="/espp", tags=["espp"])


@router.get("/holdings", response_model=ESPPHolding)
async def get_espp():
    data = await cache.get("espp:holdings")
    if not data:
        raise HTTPException(503, "ESPP data not yet available.")
    return data
