# WCC Trailing Wider TP — Telegram Relay

Independent relay for the frozen WCC Trailing Wider TP Pine strategy. It does not modify the existing WCC Config C relay or the strategy's H1 signal/trailing logic.

## Supported TradingView order-fill messages

The service accepts these message prefixes:

- `WCC_LONG|TP%|SL%|leverage|margin|price_multiplier|template`
- `WCC_SHORT|TP%|SL%|leverage|margin|price_multiplier|template`
- `WCC_CLOSE_LONG|/close {{SYMBOL}}`
- `WCC_CLOSE_SHORT|/close {{SYMBOL}}`

Webhook JSON must include `ticker` and `message`; entry events also require `price`. Standard order-fill fields such as `time` and `order_id` are retained in the event identity.

Valid close events are symbol-validated, normalized to the matching Cornix `/close BASE/QUOTE` command, persisted to the SQLite outbox, and delivered to Telegram. The LONG/SHORT label is retained for audit, but Cornix `/close SYMBOL` closes all active signals for that symbol; it is not side-specific.

Entry events are validated locally, persisted to the same outbox, and acknowledged immediately. Binance exchangeInfo lookup, tick rounding, and entry-message rendering happen in the background delivery worker.

## Execution latency tracing

The relay emits structured `EXEC_LATENCY` JSON log records correlated by `event_id` and TradingView `order_id`:

- `render_received` — T1, webhook received by Render.
- `outbox_queued` — T2, event committed to SQLite.
- `worker_started` — T3, background delivery worker picked up the event.
- `telegram_send_started` — Telegram API request begins.
- `telegram_accepted` — T4, Telegram Bot API accepted the message and returned a message ID.

For a true TradingView-to-Render measurement, include a root-level JSON field `"tv_event_time":"{{timenow}}"` in the TradingView webhook payload. The relay will then calculate `tv_to_render_ms` and `tv_to_telegram_accepted_ms`. A legacy `time` field is retained as context but is not used for those latency calculations because it may be the chart bar time rather than the alert-fire time. Keep the rest of the existing webhook fields and message template unchanged; add only this timestamp field at the top level.

The measurements stop at Telegram API acceptance. They do not prove that Telegram clients or Cornix received/processed the message, and they do not measure the exchange fill. Cornix receipt and exchange execution require timestamps from those systems or actual order/fill records.

## Runtime configuration

Set these Render environment variables:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `DATABASE_PATH=/var/data/wcc_relay.sqlite3`

The Render service mounts a persistent disk at `/var/data`. Keep one Gunicorn worker and one service instance; the SQLite outbox and in-process delivery worker are designed for that configuration.

## Endpoints

- `GET /health` — health and outbox counts.
- `POST /webhook` — validate, deduplicate, and queue supported TradingView entry/close events.

## Operating notes

- No webhook secret is configured. Anyone who discovers the webhook URL could submit messages; add authentication or use a long, unguessable URL path before wider exposure.
- The relay sends Telegram messages; it does not place exchange orders directly and cannot verify Cornix position state or exchange fills.
- The durable SQLite outbox retries failed Telegram sends up to five attempts. A process crash during Telegram delivery can still create an at-least-once duplicate; inspect logs and Telegram before manually replaying events.
- Validate using a private Telegram test channel and TradingView paper alerts before using a production signal channel. No live-position close test is performed by this update.
