import os
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from app.config import get_settings
from app.db import Base, get_db
from app.main import create_app


@pytest.fixture
async def api_client() -> AsyncIterator[AsyncClient]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"inventory": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client

    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.mark.asyncio
async def test_stock_upsert_and_get(api_client: AsyncClient) -> None:
    pid = str(uuid.uuid4())

    missing = await api_client.get(f"/internal/inventory/stock/{pid}")
    assert missing.status_code == 404

    created = await api_client.put(f"/internal/inventory/stock/{pid}", json={"available": 25})
    assert created.status_code == 200
    body = created.json()
    assert body["product_id"] == pid
    assert body["available"] == 25
    assert body["reserved"] == 0

    fetched = await api_client.get(f"/internal/inventory/stock/{pid}")
    assert fetched.status_code == 200
    assert fetched.json()["available"] == 25


@pytest.mark.asyncio
async def test_reserve_idempotency_and_commit_flow(api_client: AsyncClient) -> None:
    p1 = str(uuid.uuid4())
    p2 = str(uuid.uuid4())
    await api_client.put(f"/internal/inventory/stock/{p1}", json={"available": 10})
    await api_client.put(f"/internal/inventory/stock/{p2}", json={"available": 5})

    oid = str(uuid.uuid4())
    # Duplicate product_ids in payload should merge cleanly
    resp1 = await api_client.post(
        "/internal/inventory/reserve",
        json={
            "order_id": oid,
            "items": [
                {"product_id": p1, "quantity": 2},
                {"product_id": p2, "quantity": 1},
                {"product_id": p1, "quantity": 1},
            ],
        },
    )
    assert resp1.status_code == 200
    assert resp1.json()["status"] == "RESERVED"

    s1 = (await api_client.get(f"/internal/inventory/stock/{p1}")).json()
    s2 = (await api_client.get(f"/internal/inventory/stock/{p2}")).json()
    assert (s1["available"], s1["reserved"]) == (7, 3)
    assert (s2["available"], s2["reserved"]) == (4, 1)

    # Idempotent replay (different item order, identical normalized quantities)
    resp2 = await api_client.post(
        "/internal/inventory/reserve",
        json={
            "order_id": oid,
            "items": [
                {"product_id": p2, "quantity": 1},
                {"product_id": p1, "quantity": 3},
            ],
        },
    )
    assert resp2.status_code == 200
    assert resp2.json()["status"] == "RESERVED"

    # Stock must NOT be deducted twice
    s1_after = (await api_client.get(f"/internal/inventory/stock/{p1}")).json()
    assert (s1_after["available"], s1_after["reserved"]) == (7, 3)

    # Different items for same order_id -> 409
    mismatch = await api_client.post(
        "/internal/inventory/reserve",
        json={"order_id": oid, "items": [{"product_id": p1, "quantity": 4}]},
    )
    assert mismatch.status_code == 409

    # Commit reservation -> COMMITTED and reserved drops to 0
    commit1 = await api_client.post("/internal/inventory/commit", json={"order_id": oid})
    assert commit1.status_code == 200
    assert commit1.json()["status"] == "COMMITTED"

    # Idempotent commit replay
    commit2 = await api_client.post("/internal/inventory/commit", json={"order_id": oid})
    assert commit2.status_code == 200
    assert commit2.json()["status"] == "COMMITTED"

    s1_committed = (await api_client.get(f"/internal/inventory/stock/{p1}")).json()
    s2_committed = (await api_client.get(f"/internal/inventory/stock/{p2}")).json()
    assert (s1_committed["available"], s1_committed["reserved"]) == (7, 0)
    assert (s2_committed["available"], s2_committed["reserved"]) == (4, 0)

    # Reserve replay on COMMITTED with matching items -> 200
    replay_committed = await api_client.post(
        "/internal/inventory/reserve",
        json={
            "order_id": oid,
            "items": [
                {"product_id": p1, "quantity": 3},
                {"product_id": p2, "quantity": 1},
            ],
        },
    )
    assert replay_committed.status_code == 200
    assert replay_committed.json()["status"] == "COMMITTED"

    # Reserve on COMMITTED with different items -> 409
    mismatch_committed = await api_client.post(
        "/internal/inventory/reserve",
        json={"order_id": oid, "items": [{"product_id": p1, "quantity": 9}]},
    )
    assert mismatch_committed.status_code == 409

    # Cannot release after COMMITTED -> 409
    release_committed = await api_client.post("/internal/inventory/release", json={"order_id": oid})
    assert release_committed.status_code == 409


@pytest.mark.asyncio
async def test_reserve_insufficient_stock_is_atomic(api_client: AsyncClient) -> None:
    p1 = str(uuid.uuid4())
    p2 = str(uuid.uuid4())
    await api_client.put(f"/internal/inventory/stock/{p1}", json={"available": 10})
    await api_client.put(f"/internal/inventory/stock/{p2}", json={"available": 1})

    oid = str(uuid.uuid4())
    resp = await api_client.post(
        "/internal/inventory/reserve",
        json={
            "order_id": oid,
            "items": [
                {"product_id": p1, "quantity": 5},
                {"product_id": p2, "quantity": 2},
            ],
        },
    )
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": "Insufficient stock",
        "product_id": p2,
        "requested": 2,
        "available": 1,
    }

    # p1 must remain untouched at 10 available, 0 reserved
    s1 = (await api_client.get(f"/internal/inventory/stock/{p1}")).json()
    s2 = (await api_client.get(f"/internal/inventory/stock/{p2}")).json()
    assert (s1["available"], s1["reserved"]) == (10, 0)
    assert (s2["available"], s2["reserved"]) == (1, 0)


@pytest.mark.asyncio
async def test_reserve_missing_product_returns_404(api_client: AsyncClient) -> None:
    resp = await api_client.post(
        "/internal/inventory/reserve",
        json={
            "order_id": str(uuid.uuid4()),
            "items": [{"product_id": str(uuid.uuid4()), "quantity": 1}],
        },
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_release_and_tombstone_blocks_late_reserve(api_client: AsyncClient) -> None:
    p1 = str(uuid.uuid4())
    await api_client.put(f"/internal/inventory/stock/{p1}", json={"available": 4})

    # Reserve then release
    oid1 = str(uuid.uuid4())
    r1 = await api_client.post(
        "/internal/inventory/reserve",
        json={"order_id": oid1, "items": [{"product_id": p1, "quantity": 3}]},
    )
    assert r1.status_code == 200

    rel1 = await api_client.post("/internal/inventory/release", json={"order_id": oid1})
    assert rel1.status_code == 200
    assert rel1.json()["status"] == "RELEASED"

    # Idempotent release replay
    rel1_again = await api_client.post("/internal/inventory/release", json={"order_id": oid1})
    assert rel1_again.status_code == 200
    assert rel1_again.json()["status"] == "RELEASED"

    s1 = (await api_client.get(f"/internal/inventory/stock/{p1}")).json()
    assert (s1["available"], s1["reserved"]) == (4, 0)

    # Cannot commit released reservation
    commit_rel = await api_client.post("/internal/inventory/commit", json={"order_id": oid1})
    assert commit_rel.status_code == 409

    # Release on unknown order_id creates tombstone and blocks delayed reserve
    oid2 = str(uuid.uuid4())
    tomb = await api_client.post("/internal/inventory/release", json={"order_id": oid2})
    assert tomb.status_code == 200
    assert tomb.json()["status"] == "RELEASED"

    late_reserve = await api_client.post(
        "/internal/inventory/reserve",
        json={"order_id": oid2, "items": [{"product_id": p1, "quantity": 1}]},
    )
    assert late_reserve.status_code == 409


@pytest.mark.asyncio
async def test_commit_unknown_order_returns_404(api_client: AsyncClient) -> None:
    resp = await api_client.post("/internal/inventory/commit", json={"order_id": str(uuid.uuid4())})
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_internal_api_token_enforcement(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("INTERNAL_API_TOKEN", "secret-internal-token")
    get_settings.cache_clear()
    try:
        pid = str(uuid.uuid4())
        no_tok = await api_client.get(f"/internal/inventory/stock/{pid}")
        bad_tok = await api_client.get(
            f"/internal/inventory/stock/{pid}",
            headers={"X-Internal-Token": "wrong"},
        )
        ok_tok = await api_client.put(
            f"/internal/inventory/stock/{pid}",
            json={"available": 3},
            headers={"X-Internal-Token": "secret-internal-token"},
        )
        assert no_tok.status_code == 401
        assert bad_tok.status_code == 401
        assert ok_tok.status_code == 200
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_concurrent_integrity_error_paths_on_reserve_and_release() -> None:
    """Verify IntegrityError recovery on reserve and release when another worker wins insert."""
    from unittest.mock import patch

    from sqlalchemy.exc import IntegrityError

    from app.models import Reservation, ReservationItem, ReservationStatus, StockItem
    from app.schemas import ReserveItemIn
    from app.service import release_reservation, reserve_stock

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"inventory": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    pid = uuid.uuid4()
    oid_res = uuid.uuid4()
    oid_rel = uuid.uuid4()

    async with session_factory() as setup_session:
        async with setup_session.begin():
            setup_session.add(StockItem(product_id=pid, available=5, reserved=0))

    async with session_factory() as loser_session:
        original_flush = loser_session.flush
        calls = {"reserve": 0, "release": 0}

        async def fail_first_reserve_flush(*args, **kwargs):
            calls["reserve"] += 1
            if calls["reserve"] == 1:
                async with session_factory() as winner_session:
                    async with winner_session.begin():
                        res = Reservation(order_id=oid_res, status=ReservationStatus.RESERVED)
                        res.items.append(ReservationItem(product_id=pid, quantity=2))
                        winner_session.add(res)
                raise IntegrityError("INSERT", {}, Exception("unique violation"))
            return await original_flush(*args, **kwargs)

        with patch.object(loser_session, "flush", side_effect=fail_first_reserve_flush):
            res_out = await reserve_stock(
                loser_session,
                oid_res,
                [ReserveItemIn(product_id=pid, quantity=2)],
            )
        assert calls["reserve"] == 1
        assert res_out.status == ReservationStatus.RESERVED
        assert res_out.order_id == oid_res

        async def fail_first_release_flush(*args, **kwargs):
            calls["release"] += 1
            if calls["release"] == 1:
                async with session_factory() as winner_session:
                    async with winner_session.begin():
                        tomb = Reservation(order_id=oid_rel, status=ReservationStatus.RELEASED)
                        winner_session.add(tomb)
                raise IntegrityError("INSERT", {}, Exception("unique violation"))
            return await original_flush(*args, **kwargs)

        with patch.object(loser_session, "flush", side_effect=fail_first_release_flush):
            rel_out = await release_reservation(loser_session, oid_rel)
        assert calls["release"] == 1
        assert rel_out.status == ReservationStatus.RELEASED
        assert rel_out.order_id == oid_rel

    await engine.dispose()
