import app as relay
from unittest.mock import patch


def test_close_events_are_persisted_but_never_forwarded(tmp_path, monkeypatch):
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


def test_entries_are_queued_without_waiting_for_binance(monkeypatch):
    payload = {
        "ticker": "ICPUSDT.P",
        "price": "10",
        "message": "WCC_LONG|50|30|10|Isolated|0.9999|entry template",
    }
    monkeypatch.setattr(relay, "validate_entry_payload", lambda data: "WCC_LONG")
    monkeypatch.setattr(
        relay,
        "decode",
        lambda data: (_ for _ in ()).throw(AssertionError("decode must run in worker")),
    )

    def fake_enqueue(data, kind, message):
        assert kind == "WCC_LONG"
        assert message == ""
        return "entry-id", True

    monkeypatch.setattr(relay, "enqueue", fake_enqueue)
    response = relay.app.test_client().post("/webhook", json=payload)

    assert response.status_code == 202
    assert response.get_json()["queued"] is True
    assert response.get_json()["duplicate"] is False


def test_any_close_command_is_blacklisted_before_entry_validation(monkeypatch):
    payload = {
        "ticker": "ICNTUSDT.P",
        "time": "2026-12-25T14:00:00Z",
        "order_id": "close-test",
        "message": "OTHER_PREFIX|/close ICNT/USDT",
    }

    def unexpected_validation(_payload):
        raise AssertionError("close blacklist must run before entry validation")

    monkeypatch.setattr(relay, "validate_entry_payload", unexpected_validation)
    monkeypatch.setattr(
        relay, "record_ignored_close", lambda data, kind: ("close-id", True)
    )
    with patch.object(relay, "telegram_send") as telegram_send:
        response = relay.app.test_client().post("/webhook", json=payload)

    assert response.status_code == 200
    assert response.get_json()["ignored"] is True
    assert response.get_json()["forwarded"] is False
    telegram_send.assert_not_called()
