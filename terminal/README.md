# MarketPulse Terminal

A Windows app that shows the droplet's live prices, positions, OI and bots, and sends alerts.

- `app/` is the Windows app (Electron). GitHub builds the installer on every push to `marketpulse-terminal`; it is on the Releases page.
- `server/server.py` runs on the droplet and feeds the app. It never places, changes or cancels an order. Its only write is the bots' buying switches (Stop all buying, Allow new buys again).

## Connect
1. Install Tailscale on the laptop and the droplet, with the same account.
2. On the droplet: `MPT_HOST=<droplet's Tailscale address> /root/venv/bin/python terminal/server/server.py`. Never use the public address: the link is private only because of Tailscale.
3. The key is in `/root/.marketpulse_terminal_key`. Enter the Tailscale address and the key in the app's Settings page.

## Tests
`python terminal/server/test_server.py`, and `npm test` in `app/`.

## Pattern alerts

`server/pattern_alerts.py` runs from cron every 5 minutes in market hours. It sends a phone message (to `PATTERN_ALERT_TOPIC`, else `NTFY_TOPIC`)
for the chart patterns that held up in a one-year test: the squeeze, double bottom, big rising channel and big ascending triangle.
Each one says bullish (CE side) or bearish (PE side). Patterns marked "(weak)" on the chart were a coin flip in that test and are never sent.
It places no orders. `--replay` prints what it would have sent on the last four days, `--test` sends one test message.
