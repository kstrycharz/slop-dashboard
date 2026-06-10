from fastapi import APIRouter, HTTPException
from typing import List, Optional
from services import cache
from models.news import NewsArticle, Weather

router = APIRouter(tags=["news"])


@router.get("/news/stocks", response_model=List[NewsArticle])
async def get_stock_news(ticker: Optional[str] = None, limit: int = 20):
    data = await cache.get("news:stocks")
    if not data:
        raise HTTPException(503, "Stock news not yet available.")
    if ticker:
        data = [a for a in data if ticker.upper() in [t.upper() for t in a.get("tickers", [])]]
    return data[:limit]


@router.get("/news/global", response_model=List[NewsArticle])
async def get_global_news(limit: int = 30):
    data = await cache.get("news:global")
    if not data:
        raise HTTPException(503, "Global news not yet available.")
    return data[:limit]


@router.get("/news/cyber", response_model=List[NewsArticle])
async def get_cyber_news(limit: int = 20):
    data = await cache.get("news:cyber")
    if not data:
        raise HTTPException(503, "Cyber news not yet available.")
    return data[:limit]


@router.get("/weather", response_model=Weather)
async def get_weather():
    data = await cache.get("weather:current")
    if not data:
        raise HTTPException(503, "Weather data not yet available.")
    return data
