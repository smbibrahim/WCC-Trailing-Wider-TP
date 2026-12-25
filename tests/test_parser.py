import pytest
import app


def test_close_is_symbol_scoped(monkeypatch):
    kind, text = app.decode({
        "ticker": "ICPUSDT.P",
        "message": "WCC_CLOSE_LONG|/close {{SYMBOL}}"
    })
    assert kind == "WCC_CLOSE_LONG"
    assert text == "/close ICP/USDT"


def test_close_rejects_mismatched_symbol():
    with pytest.raises(ValueError):
        app.decode({
            "ticker": "ICPUSDT.P",
            "message": "WCC_CLOSE_SHORT|/close BTC/USDT"
        })


def test_unknown_event_rejected():
    with pytest.raises(ValueError):
        app.decode({"ticker": "ICPUSDT.P", "message": "UNKNOWN|x"})
