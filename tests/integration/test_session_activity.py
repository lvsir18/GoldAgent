"""Conversation activity order, including rows saved before parent timestamps were touched."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from backend.app.db.models import MessageRecord, SessionRecord, User
from backend.app.db.repositories import SessionRepository
from backend.app.db.session import build_database
from src.settings import AppSettings


@pytest.fixture
async def database(tmp_path):
    db = build_database(AppSettings(database={"url": f"sqlite:///{tmp_path / 'activity.db'}"}))
    await db.create_all()
    async with db.session() as session:
        session.add_all([User(id="one", email="one@fixture.invalid"), User(id="two", email="two@fixture.invalid")])
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        session.add_all([
            SessionRecord(id="old", user_id="one", title="older", created_at=start, updated_at=start),
            SessionRecord(id="new", user_id="one", title="newer", created_at=start + timedelta(days=1), updated_at=start + timedelta(days=1)),
            SessionRecord(id="private", user_id="two", title="other user", created_at=start, updated_at=start),
        ])
    try:
        yield db
    finally:
        await db.dispose()


@pytest.mark.parametrize("role", ["user", "assistant"])
async def test_new_message_updates_parent_activity(database, role):
    async with database.session() as session:
        repo = SessionRepository(session, "one")
        message = await repo.add_message("old", role, "synthetic")
        conversation = await repo.get("old")
        assert conversation.updated_at.replace(tzinfo=timezone.utc) == message.created_at.replace(tzinfo=timezone.utc)
        assert conversation.created_at.year == 2026
    async with database.session() as session:
        assert [item.id for item in await SessionRepository(session, "one").list()] == ["old", "new"]


async def test_legacy_history_uses_latest_reply_without_rewriting_stored_timestamps(database):
    async with database.session() as session:
        session.add_all([
            MessageRecord(session_id="old", role="user", content="synthetic", created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)),
            MessageRecord(session_id="old", role="assistant", content="synthetic", created_at=datetime(2026, 1, 3, tzinfo=timezone.utc)),
            MessageRecord(session_id="private", role="assistant", content="synthetic", created_at=datetime(2026, 1, 4, tzinfo=timezone.utc)),
        ])
    async with database.session() as session:
        repo = SessionRepository(session, "one")
        assert [item.id for item in await repo.list()] == ["old", "new"]
        assert [item.id for item in await repo.list(limit=1)] == ["old"]
    async with database.session() as session:
        old = await session.scalar(select(SessionRecord).where(SessionRecord.id == "old"))
        assert old.updated_at.day == 1


async def test_viewing_and_renaming_do_not_move_a_conversation_above_newer_messages(database):
    async with database.session() as session:
        session.add(MessageRecord(session_id="old", role="user", content="synthetic", created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    async with database.session() as session:
        repo = SessionRepository(session, "one")
        await repo.messages("old")
        await repo.rename("old", "renamed")
    async with database.session() as session:
        assert [item.id for item in await SessionRepository(session, "one").list()] == ["new", "old"]


async def test_another_users_session_cannot_be_touched(database):
    async with database.session() as session:
        with pytest.raises(ValueError, match="Session not found"):
            await SessionRepository(session, "one").add_message("private", "user", "synthetic")
    async with database.session() as session:
        private = await session.scalar(select(SessionRecord).where(SessionRecord.id == "private"))
        assert private.updated_at.day == 1
