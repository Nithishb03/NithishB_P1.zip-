"""Shared request and response contracts."""
from __future__ import annotations
from datetime import datetime
from typing import Any
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

class HealthResponse(BaseModel):
    status: str
    replica_id: str
    database: str

class ReservationItemRequest(StrictModel):
    sku_id: str = Field(min_length=1, max_length=128)
    qty: int = Field(gt=0)
    preferred_node_id: str | None = Field(default=None, min_length=1, max_length=128)

class ReservationCreateRequest(StrictModel):
    items: list[ReservationItemRequest] = Field(min_length=1)
    customer_lat: float | None = Field(default=None, ge=-90, le=90)
    customer_lon: float | None = Field(default=None, ge=-180, le=180)
    ttl_seconds: int | None = Field(default=None, ge=1, le=300)

    @model_validator(mode="after")
    def validate_lines(self):
        if (self.customer_lat is None) != (self.customer_lon is None):
            raise ValueError("customer_lat and customer_lon must be supplied together")
        if len({x.sku_id for x in self.items}) != len(self.items):
            raise ValueError("Each SKU may appear only once per reservation")
        return self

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
    reservation_id: UUID | None = None
    items: list[ReservationItemRequest] | None = Field(default=None, min_length=1)
    customer_lat: float | None = Field(default=None, ge=-90, le=90)
    customer_lon: float | None = Field(default=None, ge=-180, le=180)
    amount_cents: int = Field(default=1000, gt=0)

    @model_validator(mode="after")
    def validate_mode(self):
        if (self.reservation_id is None) == (self.items is None):
            raise ValueError("Provide exactly one of reservation_id or items")
        if (self.customer_lat is None) != (self.customer_lon is None):
            raise ValueError("customer_lat and customer_lon must be supplied together")
        if self.reservation_id is not None and (self.customer_lat is not None or self.customer_lon is not None):
            raise ValueError("Customer coordinates are accepted only in direct checkout mode")
        if self.items is not None and len({x.sku_id for x in self.items}) != len(self.items):
            raise ValueError("Each SKU may appear only once per checkout")
        return self

class CheckoutResponse(BaseModel):
    order_id: UUID
    reservation_id: UUID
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
