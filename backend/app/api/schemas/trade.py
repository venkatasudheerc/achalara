"""Trade schemas"""
from pydantic import BaseModel, ConfigDict, Field
from uuid import UUID  # noqa: F401
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import List, Optional


class TradeAction(str, Enum):
    """Trade action type"""

    BUY = "BUY"
    SELL = "SELL"


class TradeCreate(BaseModel):
    """Create trade request"""

    sleeve_id: str  # UUID as string
    trade_date: date
    symbol: str
    action: TradeAction
    quantity: Decimal = Field(gt=0)
    price: Decimal = Field(gt=0)
    commission: Decimal = Field(default=0, ge=0)
    notes: str = ""


class TradeSummary(BaseModel):
    """A trade as the trade lists give it."""

    id: str
    sleeve_id: str
    trade_date: date
    symbol: str
    action: TradeAction
    quantity: float
    price: float
    commission: float
    notes: Optional[str] = None
    # ETF, STOCK, MUTUAL_FUND… as the source reported it; None for manual trades.
    security_type: Optional[str] = None

    @classmethod
    def of(cls, trade) -> "TradeSummary":
        return cls(
            id=trade.id,
            sleeve_id=trade.sleeve_id,
            trade_date=trade.trade_date,
            symbol=trade.symbol,
            action=trade.action,
            quantity=float(trade.quantity),
            price=float(trade.price),
            commission=float(trade.commission),
            notes=trade.notes,
            security_type=trade.security_type,
        )


class ClientTradesResponse(BaseModel):
    """A page of a client's trades across its sleeves, latest first."""

    client_id: str
    total: int
    skip: int
    limit: int
    trades: List[TradeSummary]


class SleeveTradesResponse(BaseModel):
    """A page of one sleeve's trades, latest first."""

    sleeve_id: str
    total: int
    trades: List[TradeSummary]


class TradeResponse(BaseModel):
    """Trade response"""

    id: str  # UUID as string
    sleeve_id: str
    trade_date: date
    symbol: str
    action: TradeAction
    quantity: Decimal
    price: Decimal
    commission: Decimal
    notes: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
