"""Shared request and response contracts for the inventory API."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HealthResponse(BaseModel):
    status: str
    replica_id: str
    database: str


class ReservationItemRequest(StrictModel):
    sku_id: str = Field(min_length=1, max_length=128)
    qty: int = Field(gt=0)


class ReservationCreateRequest(StrictModel):
    items: list[ReservationItemRequest] = Field(min_length=1)
    customer_lat: float | None = Field(default=None, ge=-90, le=90)
    customer_lon: float | None = Field(default=None, ge=-180, le=180)


class ReservationItemResponse(BaseModel):
    sku_id: str
    node_id: str
    shard_id: int
    qty: int


class ReservationResponse(BaseModel):
    reservation_id: UUID
    status: str
    expires_at: datetime
    items: list[ReservationItemResponse]


class CheckoutRequest(StrictModel):
    reservation_id: UUID
    amount_cents: int = Field(gt=0)


class CheckoutResponse(BaseModel):
    order_id: UUID
    status: str
    payment_ref: str | None = None


class AllocationNodeExplanation(BaseModel):
    node_id: str
    available_qty: int
    distance_km: float
    estimated_cost: float | None = None


class AllocationExplanation(BaseModel):
    candidates_considered: list[AllocationNodeExplanation] = Field(default_factory=list)
    candidates_pruned: list[str] = Field(default_factory=list)
    safety_stock_skips: list[str] = Field(default_factory=list)
    objective: str = "minimum_shipments_then_distance"
    greedy_upper_bound: float | None = None
    search_termination: str | None = None
    explored_nodes: int = 0
    chosen_allocations: list[dict[str, Any]] = Field(default_factory=list)
