from pydantic import BaseModel
from typing import Optional
from datetime import datetime


class Holding(BaseModel):
    ticker: str
    name: str
    quantity: float
    average_buy_price: float
    current_price: float
    equity: float
    percent_change_today: float
    dollar_change_today: float
    total_return_percent: float
    total_return_dollar: float
    pe_ratio: Optional[float] = None
    updated_at: datetime


class PortfolioSummary(BaseModel):
    total_equity: float
    total_cost: float
    total_return_dollar: float
    total_return_percent: float
    daily_change_dollar: float
    daily_change_percent: float
    buying_power: float
    updated_at: datetime


class Mover(BaseModel):
    ticker: str
    name: str
    percent_change: float
    dollar_change: float
    direction: str  # "up" | "down"


class ESPPHolding(BaseModel):
    ticker: str
    name: str
    shares: float
    cost_basis: float
    current_price: float
    current_value: float
    total_return_dollar: float
    total_return_percent: float
    updated_at: datetime
