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
