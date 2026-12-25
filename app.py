import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
import time
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from pathlib import Path

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("wcc-wider-tp")
TICKER_RE = re.compile(r"^[A-Z0-9]{2,30}(?:[.][A-Z0-9]{1,5})?$")
DB_PATH = os.getenv("DATABASE_PATH", "/tmp/wcc_relay.sqlite3")
DB_LOCK = threading.Lock()
EXCHANGE_TTL = 3600
_exchange_cache = {"expires": 0.0, "symbols": {}}
_exchange_lock = threading.Lock()
STOP = threading.Event()


@contextmanager
def db():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with DB_LOCK, db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                ticker TEXT NOT NULL,
                kind TEXT NOT NULL,
                telegram_text TEXT NOT NULL,
                payload TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                attempts INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                last_error TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_status_created ON events(status, created_at)")
        # Recover events interrupted while being delivered before a process restart.
        conn.execute("UPDATE events SET status='retry', updated_at=? WHERE status='sending'", (time.time(),))


def normalize_symbol(ticker):
    return ticker.removesuffix(".P")


def cornix_symbol(ticker):
    symbol = normalize_symbol(ticker)
    quotes = ("USDT", "USDC", "BUSD", "FDUSD", "TUSD", "BTC", "ETH", "BNB")
    for quote in sorted(quotes, key=len, reverse=True):
        if symbol.endswith(quote) and len(symbol) > len(quote):
            return symbol[:-len(quote)] + "/" + quote
    raise ValueError("cannot map ticker to a Cornix symbol")


def binance_rules(ticker):
    symbol = normalize_symbol(ticker)
    now = time.monotonic()
    with _exchange_lock:
        if now >= _exchange_cache["expires"]:
            response = requests.get("https://fapi.binance.com/fapi/v1/exchangeInfo", timeout=8)
            response.raise_for_status()
            body = response.json()
            parsed = {}
            for item in body.get("symbols", []):
                price_filter = next((f for f in item.get("filters", []) if f.get("filterType") == "PRICE_FILTER"), None)
                if price_filter and price_filter.get("tickSize"):
                    parsed[item["symbol"]] = {
                        "tick": Decimal(price_filter["tickSize"]),
                        "status": item.get("status"),
                    }
            _exchange_cache.update({"symbols": parsed, "expires": now + EXCHANGE_TTL})
        rule = _exchange_cache["symbols"].get(symbol)
        if not rule or rule["status"] != "TRADING":
            raise ValueError("ticker is not a trading Binance USD-M futures contract")
        return rule


def price_to_tick(value, tick, rounding=ROUND_HALF_UP):
    value, tick = Decimal(str(value)), Decimal(str(tick))
    if not value.is_finite() or value <= 0 or not tick.is_finite() or tick <= 0:
        raise ValueError("invalid price or tick size")
    result = (value / tick).to_integral_value(rounding=rounding) * tick
    return format(result.quantize(tick), "f")


def validate_close_payload(payload):
    """Validate a symbol-scoped Pine close event and render Cornix's close command."""
    ticker = payload.get("ticker")
    message = payload.get("message")
    if not isinstance(ticker, str) or not TICKER_RE.fullmatch(ticker):
        raise ValueError("invalid ticker")
    if not isinstance(message, str) or len(message) > 12000:
        raise ValueError("invalid close message")

    parts = message.replace("~", "\\n").strip().split("|", 1)
    if len(parts) != 2 or parts[0] not in ("WCC_CLOSE_LONG", "WCC_CLOSE_SHORT"):
        raise ValueError("unsupported or malformed WCC close")
    command = parts[1].strip().split()
    if len(command) != 2 or command[0].lower() != "/close":
        raise ValueError("expected symbol-scoped /close command")

    requested = command[1]
    expected = cornix_symbol(ticker)
    if requested != "{{SYMBOL}}" and requested.replace("/", "").upper() != normalize_symbol(ticker).upper():
        raise ValueError("close symbol does not match webhook ticker")
    return parts[0], "/close " + expected


def validate_entry_payload(payload):
    """Validate entry fields without network calls so TradingView gets a fast ACK."""
    ticker = payload.get("ticker")
    message = payload.get("message")
    if not isinstance(ticker, str) or not TICKER_RE.fullmatch(ticker):
        raise ValueError("invalid ticker")
    if not isinstance(message, str) or len(message) > 12000:
        raise ValueError("invalid message")

    parts = message.split("|", 6)
    if len(parts) != 7 or parts[0] not in ("WCC_LONG", "WCC_SHORT"):
        raise ValueError("unsupported or malformed WCC entry")

    try:
        _, tp_pct, sl_pct, leverage, margin, multiplier, template = parts
        price = Decimal(str(payload["price"])) * Decimal(multiplier)
        tp_pct, sl_pct = Decimal(tp_pct), Decimal(sl_pct)
        leverage = int(leverage)
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        raise ValueError("invalid entry parameters") from exc

    if not price.is_finite() or price <= 0 or not (0 < tp_pct < 100) or not (0 < sl_pct < 100):
        raise ValueError("invalid price, TP or SL percentage")
    if not 1 <= leverage <= 20 or margin not in ("Isolated", "Cross"):
        raise ValueError("invalid leverage or margin mode")
    return parts[0]


def decode(payload):
    kind = validate_entry_payload(payload)
    ticker = payload["ticker"]
    parts = payload["message"].split("|", 6)

    try:
        _, tp_pct, sl_pct, leverage, margin, multiplier, template = parts
        price = Decimal(str(payload["price"])) * Decimal(multiplier)
        tp_pct, sl_pct = Decimal(tp_pct), Decimal(sl_pct)
        leverage = int(leverage)
    except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
        raise ValueError("invalid entry parameters") from exc

    direction = Decimal("1") if kind == "WCC_LONG" else Decimal("-1")
    rule = binance_rules(ticker)
    tick = rule["tick"]
    raw_tp = price * (1 + direction * tp_pct / 100)
    raw_sl = price * (1 - direction * sl_pct / 100)
    values = {
        "entry": price_to_tick(price, tick),
        "tp": price_to_tick(raw_tp, tick, ROUND_CEILING if direction > 0 else ROUND_FLOOR),
        "sl": price_to_tick(raw_sl, tick, ROUND_FLOOR if direction > 0 else ROUND_CEILING),
        "leverage": str(leverage),
        "margin": margin,
    }
    rendered = template
    for key, value in values.items():
        rendered = rendered.replace("{" + key + "}", value)
    rendered = rendered.replace("~", "\n")
    if "{{SYMBOL}}" in rendered:
        rendered = rendered.replace("{{SYMBOL}}", cornix_symbol(ticker))
    return kind, rendered


def event_identity(payload):
    # TradingView order_id is the primary event discriminator; canonical payload
    # hashing keeps duplicate retries idempotent when the same webhook is resent.
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def enqueue(payload, kind, message):
    event_id = event_identity(payload)
    now = time.time()
    with DB_LOCK, db() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO events
               (event_id,ticker,kind,telegram_text,payload,status,created_at,updated_at)
               VALUES (?,?,?,?,?,'queued',?,?)""",
            (event_id, payload["ticker"], kind, message,
             json.dumps(payload, separators=(",", ":"), ensure_ascii=False), now, now),
        )
        return event_id, cur.rowcount == 1

def record_ignored_close(payload, kind):
    """Persist a validated exit event for audit/deduplication without Telegram delivery."""
    event_id = event_identity(payload)
    now = time.time()
    with DB_LOCK, db() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO events
               (event_id,ticker,kind,telegram_text,payload,status,created_at,updated_at)
               VALUES (?,?,?,'',?,'ignored',?,?)""",
            (event_id, payload["ticker"], kind,
             json.dumps(payload, separators=(",", ":"), ensure_ascii=False), now, now),
        )
        return event_id, cur.rowcount == 1


def telegram_send(message):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": message},
        timeout=12,
    )
    response.raise_for_status()
    body = response.json()
    if not body.get("ok"):
        raise RuntimeError("Telegram sendMessage returned ok=false")
    return body["result"]["message_id"]


def process_one():
    with DB_LOCK, db() as conn:
        row = conn.execute(
            "SELECT * FROM events WHERE status IN ('queued','retry') ORDER BY created_at LIMIT 1"
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE events SET status='sending', attempts=attempts+1, updated_at=? WHERE event_id=?",
            (time.time(), row["event_id"]),
        )
    try:
        message = row["telegram_text"]
        if not message:
            payload = json.loads(row["payload"])
            decoded_kind, message = decode(payload)
            if decoded_kind != row["kind"]:
                raise ValueError("queued event kind does not match its payload")
            with DB_LOCK, db() as conn:
                conn.execute(
                    "UPDATE events SET telegram_text=?, updated_at=? WHERE event_id=?",
                    (message, time.time(), row["event_id"]),
                )

        telegram_send(message)
        with DB_LOCK, db() as conn:
            conn.execute(
                "UPDATE events SET status='sent', updated_at=?, last_error=NULL WHERE event_id=?",
                (time.time(), row["event_id"]),
            )
        log.info("Delivered %s %s event=%s", row["ticker"], row["kind"], row["event_id"][:12])
    except Exception as exc:
        attempts = row["attempts"] + 1
        status = "failed" if attempts >= 5 else "retry"
        with DB_LOCK, db() as conn:
            conn.execute(
                "UPDATE events SET status=?, updated_at=?, last_error=? WHERE event_id=?",
                (status, time.time(), str(exc)[:500], row["event_id"]),
            )
        log.exception("Telegram delivery failed; event=%s status=%s", row["event_id"][:12], status)
    return True


def worker():
    while not STOP.is_set():
        try:
            did_work = process_one()
        except Exception:
            log.exception("Delivery worker error")
            did_work = False
        if not did_work:
            STOP.wait(1.0)


@app.get("/health")
def health():
    try:
        with db() as conn:
            counts = {row["status"]: row["n"] for row in conn.execute(
                "SELECT status, COUNT(*) AS n FROM events GROUP BY status"
            )}
        return jsonify(ok=True, queue=counts), 200
    except Exception:
        log.exception("Health check failed")
        return jsonify(ok=False), 503


@app.post("/webhook")
def webhook():
    try:
        payload = request.get_json(silent=False)
        if not isinstance(payload, dict):
            raise ValueError("JSON object required")

        message = payload.get("message")
        if isinstance(message, str) and "/close" in message.lower():
            # Forward only validated WCC close events. Keep the direction in the
            # event kind for audit, and normalize the symbol for Cornix.
            kind, rendered = validate_close_payload(payload)
            event_id, inserted = enqueue(payload, kind, rendered)
            log.info(
                "Close webhook accepted for Telegram delivery: ticker=%s kind=%s event=%s duplicate=%s",
                payload["ticker"], kind, event_id[:12], not inserted,
            )
            return jsonify(
                ok=True, queued=inserted, forwarded=True,
                duplicate=not inserted, event_id=event_id[:12],
            ), 202 if inserted else 200

        # Validate locally, persist the raw entry, and ACK immediately.
        # Binance exchangeInfo lookup and message rendering happen in the worker.
        kind = validate_entry_payload(payload)
        event_id, inserted = enqueue(payload, kind, "")
        log.info(
            "Entry webhook accepted: ticker=%s kind=%s event=%s duplicate=%s",
            payload["ticker"], kind, event_id[:12], not inserted,
        )
        return jsonify(ok=True, queued=inserted, duplicate=not inserted, event_id=event_id[:12]), 202 if inserted else 200
    except (ValueError, KeyError, TypeError, InvalidOperation, requests.RequestException):
        log.exception("Rejected webhook")
        return jsonify(error="invalid or unsupported webhook payload"), 400


init_db()
threading.Thread(target=worker, name="telegram-outbox", daemon=True).start()
