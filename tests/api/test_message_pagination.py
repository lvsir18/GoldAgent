from datetime import datetime, timezone

from fastapi.testclient import TestClient

from backend.app.api.app import create_app
from backend.app.db.models import MessageRecord
from src.settings import AppSettings


def test_message_pages_use_a_stable_session_scoped_cursor(tmp_path):
    settings = AppSettings(database={"url": f"sqlite:///{tmp_path / 'history.db'}"}, security={"demo_mode": True})
    app = create_app(settings)
    with TestClient(app) as client:
        first = client.post("/api/v1/sessions", json={"title": "Long conversation"}).json()["data"]["id"]
        other = client.post("/api/v1/sessions", json={"title": "Other conversation"}).json()["data"]["id"]

        async def seed(session_id, numbers):
            async with app.state.database.session() as db:
                db.add_all([MessageRecord(id=f"m-{number:03}", session_id=session_id, role="user",
                    content=f"Synthetic message {number}", created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)) for number in numbers])

        client.portal.call(seed, first, range(1, 8))
        client.portal.call(seed, other, [100])
        url = f"/api/v1/sessions/{first}/messages"

        def page(**params):
            response = client.get(url, params=params)
            assert response.status_code == 200
            body = response.json()
            return [item["id"] for item in body["data"]], body["meta"]["next_before"]

        assert page(limit=3) == (["m-005", "m-006", "m-007"], "m-005")
        client.portal.call(seed, first, [8])
        assert page(limit=3, before="m-005") == (["m-002", "m-003", "m-004"], "m-002")
        assert page(limit=3, before="m-002") == (["m-001"], None)
        assert page(before="m-005") == (["m-001", "m-002", "m-003", "m-004"], None)
        assert client.get(url, params={"limit": 3, "before": "m-100"}).status_code == 404
        assert client.get(url, params={"limit": 101}).status_code == 422
        assert len(client.get(url).json()["data"]) == 8
