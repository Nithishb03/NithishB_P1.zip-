"""Cross-replica, crash-safe idempotency claims and response replay."""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

from psycopg.types.json import Jsonb


class Action(str, Enum):
    EXECUTE = "EXECUTE"
    REPLAY = "REPLAY"
    RECOVER = "RECOVER"


class IdempotencyConflictError(Exception):
    """A key was reused for a different operation or request body."""


class IdempotencyInProgressError(Exception):
    """The original owner still holds a live lease past the bounded wait."""


@dataclass(frozen=True)
class ClaimResult:
    action: Action
    response_status: int | None = None
    response_body: dict[str, Any] | None = None


def require_idempotency_key(key: str | None) -> str:
    if key is None or not key.strip():
        raise ValueError("MISSING_IDEMPOTENCY_KEY")
    return key.strip()


def canonical_request_hash(endpoint: str, payload_dict: dict[str, Any]) -> str:
    canonical_json = json.dumps(
        payload_dict, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(f"{endpoint}|{canonical_json}".encode("utf-8")).hexdigest()


async def claim_or_wait(
    pool,
    key: str,
    endpoint: str,
    request_hash: str,
    lease_seconds: int = 15,
    wait_timeout_seconds: float = 12.0,
    poll_interval_seconds: float = 0.05,
) -> ClaimResult:
    """Claim, replay, or take over an expired idempotency lease."""
    deadline = time.monotonic() + wait_timeout_seconds
    while True:
        async with pool.connection() as conn:
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO idempotency_keys
                            (key, endpoint, request_hash, status, locked_until, created_at, updated_at)
                        VALUES (%s, %s, %s, 'IN_PROGRESS',
                                NOW() + make_interval(secs => %s), NOW(), NOW())
                        ON CONFLICT (key) DO NOTHING
                        RETURNING key
                        """,
                        (key, endpoint, request_hash, lease_seconds),
                    )
                    inserted = await cur.fetchone()
                    if inserted:
                        return ClaimResult(Action.EXECUTE)

        # A conflicting owner may finish, disappear, or leave an expired lease.
        while time.monotonic() < deadline:
            async with pool.connection() as conn:
                async with conn.transaction():
                    async with conn.cursor() as cur:
                        await cur.execute(
                            """
                            SELECT endpoint, request_hash, status, response_status,
                                   response_body, (locked_until <= NOW()) AS lease_expired
                            FROM idempotency_keys
                            WHERE key = %s
                            """,
                            (key,),
                        )
                        row = await cur.fetchone()
                        if row is None:
                            break
                        stored_endpoint, stored_hash, state, response_status, response_body, expired = row
                        if stored_endpoint != endpoint or stored_hash != request_hash:
                            raise IdempotencyConflictError(
                                "Idempotency key was already used with a different endpoint or request"
                            )
                        if state == "COMPLETED":
                            return ClaimResult(
                                Action.REPLAY,
                                int(response_status),
                                response_body,
                            )
                        if expired:
                            await cur.execute(
                                """
                                UPDATE idempotency_keys
                                SET locked_until = NOW() + make_interval(secs => %s),
                                    updated_at = NOW()
                                WHERE key = %s AND status = 'IN_PROGRESS'
                                  AND locked_until <= NOW()
                                RETURNING key
                                """,
                                (lease_seconds, key),
                            )
                            takeover = await cur.fetchone()
                            if takeover:
                                return ClaimResult(Action.RECOVER)
            # A tiny jitter prevents duplicate retries from polling in lockstep.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            await asyncio.sleep(min(poll_interval_seconds + random.uniform(0, 0.01), remaining))
        else:
            raise IdempotencyInProgressError("The original request is still in progress")

        if time.monotonic() >= deadline:
            raise IdempotencyInProgressError("The original request is still in progress")
        # Row disappeared: loop to the atomic INSERT and attempt a fresh claim.


async def complete_in_cur(cur, key: str, response_status: int, response_body: dict[str, Any]) -> None:
    """Persist the response in the same transaction as the domain mutation."""
    await cur.execute(
        """
        UPDATE idempotency_keys
        SET status = 'COMPLETED', response_status = %s,
            response_body = %s, updated_at = NOW()
        WHERE key = %s AND status = 'IN_PROGRESS'
        """,
        (response_status, Jsonb(response_body), key),
    )
    if cur.rowcount != 1:
        raise RuntimeError("Could not complete the active idempotency claim")


async def complete_standalone(pool, key: str, response_status: int,
                              response_body: dict[str, Any]) -> None:
    """Commit a terminal response after a domain transaction has rolled back."""
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await complete_in_cur(cur, key, response_status, response_body)


async def release_on_unexpected_error(pool, key: str) -> None:
    """Remove only an unfinished claim so a retry can safely attempt execution."""
    async with pool.connection() as conn:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute(
                    "DELETE FROM idempotency_keys WHERE key = %s AND status = 'IN_PROGRESS'",
                    (key,),
                )
