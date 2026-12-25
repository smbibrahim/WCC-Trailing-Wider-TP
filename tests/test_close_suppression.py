import app as relay
from unittest.mock import patch


def test_close_events_are_persisted_but_never_forwarded(tmp_path, monkeypatch):
    monkeypatch.delenv("FORWARD_CLOSE_EVENTS", raising=False)
    monkeypatch.setattr(relay, "DB_PATH", str(tmp_path / "events.sqlite3"))
    relay.init_db()

    payload = {
        "ticker": "ICPUSDT.P",
        "time": "2026-12-25T12:00:00Z",
        "order_id": "close-123",
        "message": "WCC_CLOSE_LONG|/close {{SYMBOL}}",
    }
    client = relay.app.test_client()

    with patch.object(relay, "telegram_send") as telegram_send:
        first = client.post("/webhook", json=payload)
        second = client.post("/webhook", json=payload)

    assert first.status_code == 200
    assert first.get_json()["ok"] is True
    assert first.get_json()["ignored"] is True
    assert first.get_json()["forwarded"] is False
    assert second.status_code == 200
    assert second.get_json()["duplicate"] is True
    telegram_send.assert_not_called()

    with relay.db() as conn:
        rows = conn.execute(
            "SELECT kind, status, telegram_text FROM events"
        ).fetchall()

    assert len(rows) == 1
    assert rows[0]["kind"] == "WCC_CLOSE_LONG"
    assert rows[0]["status"] == "ignored"
    assert rows[0]["telegram_text"] == ""


def test_entries_continue_to_use_the_telegram_outbox(monkeypatch):
    payload = {"ticker": "ICPUSDT.P", "price": "10", "message": "entry"}
    monkeypatch.setattr(relay, "decode", lambda data: ("WCC_LONG", "formatted entry"))
    monkeypatch.setattr(relay, "enqueue", lambda data, kind, message: ("entry-id", True))

    response = relay.app.test_client().post("/webhook", json=payload)

    assert response.status_code == 202
    assert response.get_json()["queued"] is True
    assert response.get_json()["duplicate"] is False


def test_close_forwarding_can_be_explicitly_reenabled(monkeypatch):
    monkeypatch.setenv("FORWARD_CLOSE_EVENTS", "true")
    monkeypatch.setattr(relay, "decode", lambda data: ("WCC_CLOSE_LONG", "/close ICP/USDT"))
    monkeypatch.setattr(relay, "enqueue", lambda data, kind, message: ("close-id", True))

    response = relay.app.test_client().post(
        "/webhook",
        json={"ticker": "ICPUSDT.P", "message": "ignored by mocked decoder"},
    )

    assert response.status_code == 202
    assert response.get_json()["queued"] is True
