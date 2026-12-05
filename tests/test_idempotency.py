from __future__ import annotations

import asyncio
import os

import httpx
import pytest

from app.services.idempotency import canonical_request_hash
from tests.conftest import seed_sku

BASE_URL = os.getenv("BASE_URL", "http://localhost:8000")
ENDPOINT = "POST /reservations"


def normalized_payload(sku_id: str, qty: int, node_id: str | None = None):
    return {
        "items": [{
            "sku_id": sku_id,
            "qty": qty,
            "preferred_node_id": node_id,
        }],
        "customer_lat": None,
        "customer_lon": None,
        "ttl_seconds": None,
    }


def count_reservations(db, key: str) -> int:
    with db.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM reservations WHERE idempotency_key=%s", (key,))
        count = cur.fetchone()[0]
    db.commit()
    return count


def get_stock(db, sku: str, node: str):
    with db.cursor() as cur:
        cur.execute(
            """SELECT COALESCE(SUM(available),0),COALESCE(SUM(reserved),0)
               FROM inventory_shards WHERE sku_id=%s AND node_id=%s""",
            (sku, node),
        )
        result = cur.fetchone()
    db.commit()
    return result


@pytest.mark.asyncio
async def test_sequential_replay_returns_exact_original_response_and_mutates_once(db):
    seed_sku(db, "SKU-IDEMP-SEQ", "W-IDEMP-SEQ", 10, 0, 4)
    body = {"items": [{"sku_id": "SKU-IDEMP-SEQ", "qty": 2}]}
    headers = {"Idempotency-Key": "k-seq-1"}
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        first = await client.post("/reservations", headers=headers, json=body)
        replay = await client.post("/reservations", headers=headers, json=body)
    assert first.status_code == 201
    assert replay.status_code == first.status_code
    assert replay.json() == first.json()
    assert count_reservations(db, "k-seq-1") == 1
    assert get_stock(db, "SKU-IDEMP-SEQ", "W-IDEMP-SEQ") == (8, 2)


@pytest.mark.asyncio
async def test_inflight_duplicate_waits_across_replicas_and_replays(db):
    seed_sku(db, "SKU-IDEMP-FLIGHT", "W-IDEMP-FLIGHT", 10, 0, 4)
    body = {"items": [{"sku_id": "SKU-IDEMP-FLIGHT", "qty": 3}]}
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        first_task = asyncio.create_task(client.post(
            "/reservations",
            headers={"Idempotency-Key": "k-inflight-1", "X-Test-Delay-Ms": "700"},
            json=body,
        ))
        await asyncio.sleep(0.15)
        second_task = asyncio.create_task(client.post(
            "/reservations", headers={"Idempotency-Key": "k-inflight-1"}, json=body
        ))
        first, second = await asyncio.gather(first_task, second_task)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    assert count_reservations(db, "k-inflight-1") == 1
    assert get_stock(db, "SKU-IDEMP-FLIGHT", "W-IDEMP-FLIGHT") == (7, 3)


@pytest.mark.asyncio
async def test_long_running_request_is_not_taken_over_and_retry_replays(db):
    seed_sku(db, "SKU-IDEMP-LONG", "W-IDEMP-LONG", 10, 0, 4)
    body = {"items": [{"sku_id": "SKU-IDEMP-LONG", "qty": 3}]}
    key = "k-long-running-1"
    headers = {"Idempotency-Key": key}

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=45) as client:
        # The request deliberately runs longer than the 14-second duplicate wait.
        # Its 30-second lease must remain live, so the duplicate cannot take over.
        first_task = asyncio.create_task(client.post(
            "/reservations",
            headers={**headers, "X-Test-Delay-Ms": "15000"},
            json=body,
        ))
        await asyncio.sleep(0.2)
        duplicate = await client.post("/reservations", headers=headers, json=body)

        assert duplicate.status_code == 409
        assert duplicate.headers.get("Retry-After") == "1"
        assert duplicate.json()["error"] == "IDEMPOTENCY_IN_PROGRESS"

        first = await first_task
        assert first.status_code == 201

        replay = await client.post("/reservations", headers=headers, json=body)

    assert replay.status_code == first.status_code
    assert replay.json() == first.json()
    assert count_reservations(db, key) == 1
    assert get_stock(db, "SKU-IDEMP-LONG", "W-IDEMP-LONG") == (7, 3)


@pytest.mark.asyncio
async def test_high_concurrency_duplicate_burst_executes_once(db):
    seed_sku(db, "SKU-IDEMP-BURST", "W-IDEMP-BURST", 20, 0, 8)
    body = {"items": [{"sku_id": "SKU-IDEMP-BURST", "qty": 4}]}
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        responses = await asyncio.gather(*[
            client.post("/reservations", headers={"Idempotency-Key": "k-burst-1"}, json=body)
            for _ in range(15)
        ])
    assert all(response.status_code == 201 for response in responses)
    assert all(response.json() == responses[0].json() for response in responses)
    assert count_reservations(db, "k-burst-1") == 1
    assert get_stock(db, "SKU-IDEMP-BURST", "W-IDEMP-BURST") == (16, 4)


@pytest.mark.asyncio
async def test_reusing_key_with_different_payload_is_rejected(db):
    seed_sku(db, "SKU-IDEMP-MISMATCH", "W-IDEMP-MISMATCH", 10, 0, 4)
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        first = await client.post("/reservations",
            headers={"Idempotency-Key": "k-mismatch-1"},
            json={"items": [{"sku_id": "SKU-IDEMP-MISMATCH", "qty": 1}]})
        mismatch = await client.post("/reservations",
            headers={"Idempotency-Key": "k-mismatch-1"},
            json={"items": [{"sku_id": "SKU-IDEMP-MISMATCH", "qty": 2}]})
    assert first.status_code == 201
    assert mismatch.status_code == 409
    assert mismatch.json()["error"] == "IDEMPOTENCY_KEY_REUSE_MISMATCH"
    assert count_reservations(db, "k-mismatch-1") == 1
    assert get_stock(db, "SKU-IDEMP-MISMATCH", "W-IDEMP-MISMATCH") == (9, 1)


@pytest.mark.asyncio
async def test_out_of_stock_terminal_response_is_replayed_exactly(db):
    seed_sku(db, "SKU-IDEMP-OOS", "W-IDEMP-OOS", 1, 0, 4)
    body = {"items": [{"sku_id": "SKU-IDEMP-OOS", "qty": 2,
                       "preferred_node_id": "W-IDEMP-OOS"}]}
    headers = {"Idempotency-Key": "k-oos-1"}
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        first = await client.post("/reservations", headers=headers, json=body)
        replay = await client.post("/reservations", headers=headers, json=body)
    assert first.status_code == replay.status_code == 409
    assert first.json() == replay.json()
    assert first.json()["detail"]["error"] == "OUT_OF_STOCK"
    assert count_reservations(db, "k-oos-1") == 0
    assert get_stock(db, "SKU-IDEMP-OOS", "W-IDEMP-OOS") == (1, 0)


@pytest.mark.asyncio
async def test_expired_lease_recovery_before_and_after_domain_commit(db):
    # Case A: owner died before committing a reservation; the new owner executes.
    seed_sku(db, "SKU-IDEMP-CRASH-A", "W-IDEMP-CRASH-A", 8, 0, 4)
    key_a = "k-crash-before-commit"
    payload_a = normalized_payload("SKU-IDEMP-CRASH-A", 2)
    hash_a = canonical_request_hash(ENDPOINT, payload_a)
    with db.cursor() as cur:
        cur.execute(
            """INSERT INTO idempotency_keys
               (key,endpoint,request_hash,status,locked_until,created_at,updated_at)
               VALUES (%s,%s,%s,'IN_PROGRESS',NOW()-INTERVAL '5 seconds',NOW(),NOW())""",
            (key_a, ENDPOINT, hash_a),
        )
    db.commit()
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        recovered_a = await client.post("/reservations",
            headers={"Idempotency-Key": key_a},
            json={"items": [{"sku_id": "SKU-IDEMP-CRASH-A", "qty": 2}]})
    assert recovered_a.status_code == 201, recovered_a.text
    assert count_reservations(db, key_a) == 1
    with db.cursor() as cur:
        cur.execute("SELECT status FROM idempotency_keys WHERE key=%s", (key_a,))
        assert cur.fetchone()[0] == "COMPLETED"
    db.commit()

    # Case B: domain reservation committed, but completion marker was lost/reset.
    seed_sku(db, "SKU-IDEMP-CRASH-B", "W-IDEMP-CRASH-B", 8, 0, 4)
    key_b = "k-crash-after-commit"
    body_b = {"items": [{"sku_id": "SKU-IDEMP-CRASH-B", "qty": 3}]}
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        original = await client.post("/reservations",
            headers={"Idempotency-Key": key_b}, json=body_b)
    assert original.status_code == 201
    with db.cursor() as cur:
        cur.execute(
            """UPDATE idempotency_keys
               SET status='IN_PROGRESS',response_status=NULL,response_body=NULL,
                   locked_until=NOW()-INTERVAL '5 seconds',updated_at=NOW()
               WHERE key=%s""",
            (key_b,),
        )
    db.commit()
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        recovered_b = await client.post("/reservations",
            headers={"Idempotency-Key": key_b}, json=body_b)
    assert recovered_b.status_code == 201
    assert recovered_b.json() == original.json()
    assert count_reservations(db, key_b) == 1
    assert get_stock(db, "SKU-IDEMP-CRASH-B", "W-IDEMP-CRASH-B") == (5, 3)
    with db.cursor() as cur:
        cur.execute("SELECT status FROM idempotency_keys WHERE key=%s", (key_b,))
        assert cur.fetchone()[0] == "COMPLETED"
    db.commit()


@pytest.mark.asyncio
async def test_missing_idempotency_key_returns_clear_bad_request(db):
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30) as client:
        response = await client.post("/reservations",
            json={"items": [{"sku_id": "SKU-NO-KEY", "qty": 1}]})
    assert response.status_code == 400
    assert response.json()["error"] == "MISSING_IDEMPOTENCY_KEY"
