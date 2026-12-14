import uuid

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.exc import IntegrityError

from app.db import Base, get_session_factory
from app.models import ProcessedEvent


def test_notifications_metadata_schema() -> None:
    assert Base.metadata.schema == "notifications"
    assert set(Base.metadata.tables.keys()) == {"notifications.processed_events"}


def test_alembic_script_directory_loads() -> None:
    cfg = Config("alembic.ini")
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["0001_initial_notifications"]


@pytest.mark.asyncio
async def test_postgres_processed_event_unique_constraint(clean_state: None) -> None:
    factory = get_session_factory()
    event_id = uuid.uuid4()
    async with factory() as session:
        session.add(
            ProcessedEvent(
                event_id=event_id,
                order_id=uuid.uuid4(),
                event_type="ORDER_CONFIRMED",
                user_id=uuid.uuid4(),
                request_id="req-1",
                payload_json="{}",
            )
        )
        await session.commit()

        session.add(
            ProcessedEvent(
                event_id=event_id,
                order_id=uuid.uuid4(),
                event_type="ORDER_CONFIRMED",
                user_id=uuid.uuid4(),
                request_id="req-2",
                payload_json="{}",
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()
