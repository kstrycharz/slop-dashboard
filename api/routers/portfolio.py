from fastapi import APIRouter, HTTPException
from typing import List
from services import cache
from models.portfolio import Holding, PortfolioSummary, Mover

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


@router.get("/summary", response_model=PortfolioSummary)
async def get_summary():
    data = await cache.get("portfolio:summary")
    if not data:
        raise HTTPException(503, "Portfolio data not yet available. Worker may be starting.")
    return data


@router.get("/holdings", response_model=List[Holding])
async def get_holdings():
    data = await cache.get("portfolio:holdings")
    if not data:
        raise HTTPException(503, "Holdings not yet available.")
    return data


@router.get("/movers", response_model=List[Mover])
async def get_movers(limit: int = 5):
    data = await cache.get("portfolio:movers")
    if not data:
        raise HTTPException(503, "Movers not yet available.")
    return data[:limit]


@router.get("/history")
async def get_history(span: str = "week"):
    """span: day | week | month | 3month | year | 5year"""
    data = await cache.get(f"portfolio:history:{span}")
    if not data:
        raise HTTPException(503, "History not yet available.")
    return data
