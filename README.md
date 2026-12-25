# WCC Trailing Wider TP — Telegram Relay

Independent relay for the frozen WCC Trailing Wider TP Pine strategy. It does not modify the existing WCC Config C relay.

## Supported TradingView order-fill messages

The Pine strategy sends the following prefixes. This service forwards only entry events to Telegram:

- `WCC_LONG|TP%|SL%|leverage|margin|price_multiplier|template`
- `WCC_SHORT|TP%|SL%|leverage|margin|price_multiplier|template`
- `WCC_CLOSE_LONG|/close {{SYMBOL}}`
- `WCC_CLOSE_SHORT|/close {{SYMBOL}}`

TradingView webhook JSON must include `ticker` and `message`; entry events also require `price`. Standard order-fill fields such as `time` and `order_id` are retained in the event identity. Valid `WCC_CLOSE_LONG` and `WCC_CLOSE_SHORT` events are symbol-validated, normalized to the matching Cornix `/close BASE/QUOTE` command, persisted to the SQLite outbox, and delivered to Telegram. Entry events are validated locally, persisted to the same outbox, and acknowledged immediately. Binance exchangeInfo lookup, tick rounding, and entry-message rendering happen in the background delivery worker. Close commands are also queued for retry/deduplication. Note: Cornix `/close SYMBOL` closes all active signals for that symbol; the direction label is retained for audit but the command itself is not side-specific.

The relay substitutes `{entry}`, `{tp}`, `{sl}`, `{leverage}`, and `{margin}` in the supplied entry template. Pine encodes line breaks as `~`; the relay restores them. Binance USD-M Futures exchange information supplies the symbol tick size. Entry, TP and SL use direction-aware Decimal rounding.

## Runtime configuration

Set these Render environment variables:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `DATABASE_PATH=/var/data/wcc_relay.sqlite3`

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
