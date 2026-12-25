# WCC Trailing Wider TP — Telegram Relay

Independent relay for the frozen WCC Trailing Wider TP Pine strategy. It does not modify the existing WCC Config C relay.

## Supported TradingView order-fill messages

The Pine strategy sends the following prefixes. This service forwards only entry events to Telegram:

- `WCC_LONG|TP%|SL%|leverage|margin|price_multiplier|template`
- `WCC_SHORT|TP%|SL%|leverage|margin|price_multiplier|template`
- `WCC_CLOSE_LONG|/close {{SYMBOL}}`
- `WCC_CLOSE_SHORT|/close {{SYMBOL}}`

TradingView webhook JSON must include `ticker`, `message`, and (for entry events) `price`. Standard order-fill fields such as `time` and `order_id` are retained in the event identity. With `FORWARD_CLOSE_EVENTS=false` (default), close events are validated and stored with status `ignored` for audit/deduplication; they are acknowledged with HTTP 200 but are never sent to Telegram. Set this variable to `true` only to restore Pine close forwarding. LONG and SHORT entry events continue through the persistent Telegram outbox.

The relay substitutes `{entry}`, `{tp}`, `{sl}`, `{leverage}`, and `{margin}` in the supplied entry template. Pine encodes line breaks as `~`; the relay restores them. Binance USD-M Futures exchange information supplies the symbol tick size. Entry, TP and SL use direction-aware Decimal rounding.

## Runtime configuration

Set these Render environment variables:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `DATABASE_PATH=/var/data/wcc_relay.sqlite3`
- `FORWARD_CLOSE_EVENTS=false` (default; keep false for Cornix-managed trailing exits)

The Render blueprint mounts a persistent disk at `/var/data`. Keep one Gunicorn worker: the SQLite outbox and in-process worker are designed for a single service instance.

## Endpoints

- `GET /health` — health and outbox counts.
- `POST /webhook` — validate events; durably enqueue LONG/SHORT entries, and persist exit events as ignored without forwarding them.

## Important operating notes

- No webhook secret is configured, per the requested setup. Anyone who discovers the URL could submit messages; use a long, unguessable URL path or add authentication before exposing it publicly.
- This relay forwards only LONG/SHORT entry signal text. Pine close events are deliberately suppressed so Cornix can manage exits using its own trailing-stop configuration. The relay does not place exchange orders and does not know Cornix's actual position state.
- The durable SQLite outbox retries failed Telegram sends up to five attempts. A process crash during Telegram delivery can still create an at-least-once duplicate; inspect logs and Telegram before manually replaying events.
- Run one service instance and one Gunicorn worker to preserve ordered delivery.
- Validate with a private Telegram test channel and TradingView paper alerts before using a production signal channel. This is not approval for live trading.
