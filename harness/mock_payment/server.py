"""Deterministic, idempotent in-memory payment provider for local assessment runs."""

from __future__ import annotations

import asyncio
import random
import uuid
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

app = FastAPI(title="Inventory Assessment Payment Mock", version="1.0.0")

Outcome = Literal["succeed", "decline", "timeout_charged", "timeout_uncharged"]
CHARGES: dict[str, dict[str, str | int | None]] = {}
CHARGES_LOCK = asyncio.Lock()
TIMEOUT_DELAY_SECONDS = 3.5


class ChargeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    charge_key: str = Field(min_length=1, max_length=128)
    amount_cents: int = Field(gt=0)


def _response_for(record: dict[str, str | int | None]) -> JSONResponse:
    status = str(record["status"])
    http_status = 402 if status == "DECLINED" else 200
    return JSONResponse(
        status_code=http_status,
        content={
            "charge_key": record["charge_key"],
            "status": status,
            "payment_ref": record["payment_ref"],
        },
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/charges")
async def create_charge(
    request: ChargeRequest,
    x_mock_outcome: Outcome | None = Header(default=None, alias="X-Mock-Outcome"),
):
    # Serialize lookup + creation so concurrent retries cannot roll a second outcome.
    async with CHARGES_LOCK:
        existing = CHARGES.get(request.charge_key)
        if existing is not None:
            record = existing
            is_timeout = record["status"] == "NOT_FOUND"
        else:
            selected = x_mock_outcome
            if selected is None:
                selected = random.choices(
                    ["succeed", "decline", "timeout"],
                    weights=[80, 15, 5],
                    k=1,
                )[0]
                if selected == "timeout":
                    selected = random.choice(["timeout_charged", "timeout_uncharged"])

            if selected == "succeed":
                status = "SUCCEEDED"
                payment_ref = f"mock_{uuid.uuid4().hex}"
            elif selected == "decline":
                status = "DECLINED"
                payment_ref = None
            elif selected == "timeout_charged":
                status = "SUCCEEDED"
                payment_ref = f"mock_{uuid.uuid4().hex}"
            else:
                status = "NOT_FOUND"
                payment_ref = None

            record = {
                "charge_key": request.charge_key,
                "amount_cents": request.amount_cents,
                "status": status,
                "payment_ref": payment_ref,
            }
            CHARGES[request.charge_key] = record
            is_timeout = selected in ("timeout_charged", "timeout_uncharged")

    if is_timeout:
        # Deliberately outlast the API's 1.5-second HTTP timeout.
        await asyncio.sleep(TIMEOUT_DELAY_SECONDS)
        return JSONResponse(
            status_code=504,
            content={
                "charge_key": record["charge_key"],
                "status": "UNKNOWN",
                "payment_ref": None,
            },
        )

    return _response_for(record)


@app.get("/charges/{charge_key}")
async def get_charge(charge_key: str) -> dict[str, str | None]:
    async with CHARGES_LOCK:
        record = CHARGES.get(charge_key)
        if record is None:
            return {
                "charge_key": charge_key,
                "status": "NOT_FOUND",
                "payment_ref": None,
            }
        return {
            "charge_key": charge_key,
            "status": str(record["status"]),
            "payment_ref": (
                str(record["payment_ref"]) if record["payment_ref"] is not None else None
            ),
        }


@app.post("/admin/reset")
async def reset_charges() -> dict[str, str]:
    async with CHARGES_LOCK:
        CHARGES.clear()
    return {"status": "reset"}
