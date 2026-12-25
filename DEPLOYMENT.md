# Deployment checklist

1. Create the Render web service from this repository in Singapore, Starter plan.
2. Confirm the persistent disk is mounted at `/var/data`.
3. Add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in Render Environment.
4. Deploy and confirm `/health` returns HTTP 200.
5. Create a TradingView alert using **Order fills only** and the Render `/webhook` URL.
6. Use a private Telegram test destination first.
7. Test a long entry, short entry, long close, short close, duplicate webhook, and a Telegram delivery failure.
8. Confirm the rendered text, tick-size rounding, symbol isolation, queue counts and retry behavior.
9. Keep the strategy and relay in paper/demo validation until TradingView and Telegram outputs match.

## Webhook payload expectation

The strategy's order-fill alert message is the Pine `{{strategy.order.alert_message}}` value. TradingView also supplies the chart ticker, order fill price, time and order id in the webhook JSON. The relay expects the JSON keys `ticker`, `message`, and `price`.
