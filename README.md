# p2pusdt — price data pipeline

Fetches live P2P USDT prices and publishes `prices.json`, consumed by the P2pusdt.com front end.

- USDT/EGP and USDT/SAR: Binance P2P public web endpoint (median of top 10 ads, advertisers filtered to >=95% 30-day completion and >=50 monthly orders). `tradeType=BUY` returns sell ads (user buy price); `tradeType=SELL` returns buy ads (user sell price).
- USDT/BRL: Bybit P2P public web endpoint (Binance P2P shows no BRL ads as of Dec 2026).
- Official reference rates: open.er-api.com (USD base, daily).

`prices.json` is updated every 15 minutes by GitHub Actions (`.github/workflows/prices.yml`). Note: both P2P endpoints are unofficial public web endpoints with no SLA; on failure the script keeps the previous values for that pair and marks them `stale_carryover`.
