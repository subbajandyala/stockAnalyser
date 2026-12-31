# MarketPulse View

A Windows desk for NIFTY and SENSEX: live prices, charts with candle and chart patterns, price levels and option OI. It is view-only. It cannot place, change or cancel an order.

It uses **your own** Kite key and talks only to Zerodha. There is no server in between.

## What you need
- Windows 10 or 11, 64-bit
- A Zerodha account
- Your own Kite Connect app with the paid data plan, from https://developers.kite.trade

## Set up once
1. On developers.kite.trade open your app and copy the **API key** and **API secret**. If the redirect URL is empty, put `https://127.0.0.1`.
2. Download and run `MarketPulse-View-Setup-….exe` below. Windows may warn that it is not commonly downloaded, because the app is not signed.
3. In **Settings**, enter the key and secret and click **Log in to Kite**. The login page is Zerodha's own.

## Every morning
Click **Log in to Kite** once. Zerodha ends each login overnight.

The first load takes about a minute, because the app reads the whole morning's OI for each option.

## Alerts
While the app is open in market hours it tells you about a 5-minute pattern, a turn in the 3-minute OI, or the price reaching a wall or main level. Your own computer works them out. They say what happened, not what to do.

## Good to know
- Never share your API secret. It is kept on your computer, locked by Windows.
- If another program uses the same Kite key, a new login here can end its session, and both share Kite's request limits.
- The numbers and patterns are information, not advice.

The pictures use made-up demo numbers.
