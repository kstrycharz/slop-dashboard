from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime


class NewsArticle(BaseModel):
    id: str
    title: str
    summary: Optional[str] = None
    url: str
    source: str
    published_at: datetime
    category: str           # "finance" | "global" | "cyber" | "dib" | "weather"
    tickers: List[str] = [] # related holdings if applicable
    sentiment: Optional[str] = None   # "positive" | "negative" | "neutral"
    sentiment_score: Optional[float] = None
    tags: List[str] = []


class WeatherCurrent(BaseModel):
    location: str
    temperature_f: float
    feels_like_f: float
    condition: str
    humidity: int
    wind_mph: float
    wind_direction: str
    visibility_miles: float
    updated_at: datetime


class WeatherForecast(BaseModel):
    date: str
    high_f: float
    low_f: float
    condition: str
    precipitation_chance: int


class Weather(BaseModel):
    current: WeatherCurrent
    forecast: List[WeatherForecast]
