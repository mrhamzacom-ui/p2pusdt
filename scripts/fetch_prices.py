#!/usr/bin/env python3
"""Fetch P2P USDT prices (Binance: EGP, SAR; Bybit: BRL) and write prices.json.
Stdlib only. On a pair failure, keeps the previous values from the existing prices.json.
"""
import json, os, statistics, subprocess, sys, time, urllib.request, datetime

BINANCE_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
BYBIT_URL = "https://api2.bybit.com/fiat/otc/item/online"
FX_URL = "https://open.er-api.com/v6/latest/USD"
OUT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "prices.json"))
HDRS = {"User-Agent": "Mozilla/5.0 (compatible; p2pusdt-price-bot)", "Content-Type": "application/json"}

def _open(req, tries=3):
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.load(r)
        except Exception as e:
            last = e
            time.sleep(2 * (i + 1))
    raise last

def post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=HDRS)
    return _open(req)

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; p2pusdt-price-bot)"})
    return _open(req)

def median(vals):
    return round(statistics.median(vals), 6) if vals else None

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

def binance_pair(fiat):
    """tradeType=BUY returns sell ads (what a user pays to BUY USDT); SELL returns buy ads."""
    out = {}
    for query, label in [("BUY", "buy"), ("SELL", "sell")]:
        d = post(BINANCE_URL, {"fiat": fiat, "asset": "USDT", "tradeType": query,
                               "page": 1, "rows": 20, "payTypes": [], "publisherType": None})
        prices = []
        for a in (d.get("data") or []):
            adv, advr = a.get("adv", {}), a.get("advertiser", {})
            fr = advr.get("monthFinishRate"); mc = advr.get("monthOrderCount") or 0
            if fr is not None and float(fr) < 0.95:
                continue
            if int(mc) < 50:
                continue
            try:
                prices.append(float(adv["price"]))
            except (KeyError, TypeError, ValueError):
                continue
        top = prices[:10]
        out[label] = median(top)
        out[label + "_ads_used"] = len(top)
        if out[label] is None:
            raise RuntimeError(f"binance {fiat} {query}: no usable ads")
    return out

def post_bybit(payload):
    body = json.dumps(payload)
    try:
        req = urllib.request.Request(BYBIT_URL, data=body.encode(), headers=HDRS)
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except Exception:
        # urllib's TLS fingerprint sometimes gets stalled; curl works reliably
        out = subprocess.run(["curl", "-s", "-m", "20", BYBIT_URL, "-H", "Content-Type: application/json",
                              "-H", "User-Agent: Mozilla/5.0", "--data", body],
                             capture_output=True, text=True, timeout=30)
        return json.loads(out.stdout)

def bybit_pair(fiat):
    """side 1 = advertiser sells USDT (user BUY price); side 0 = advertiser buys (user SELL price)."""
    out = {}
    for side, label in [("1", "buy"), ("0", "sell")]:
        d = post_bybit({"userId": "", "tokenId": "USDT", "currencyId": fiat, "payment": [],
                        "side": side, "size": "20", "page": "1", "amount": ""})
        items = ((d.get("result") or {}).get("items")) or []
        prices = []
        for it in items:
            rate = it.get("recentExecuteRate"); n = it.get("recentOrderNum") or 0
            try:
                if rate is not None and float(rate) < 95:
                    continue
                if int(n) < 50:
                    continue
                prices.append(float(it["price"]))
            except (KeyError, TypeError, ValueError):
                continue
        top = prices[:10]
        out[label] = median(top)
        out[label + "_ads_used"] = len(top)
        if out[label] is None:
            raise RuntimeError(f"bybit {fiat} side {side}: no usable ads")
    return out

def main():
    try:
        with open(OUT, encoding="utf-8") as f:
            prev = json.load(f)
    except Exception:
        prev = {}
    prev_pairs = prev.get("pairs", {})

    official = {}
    try:
        fx = get(FX_URL)
        rates = fx.get("rates", {})
        official = {k: rates[k] for k in ("EGP", "SAR", "BRL") if k in rates}
        official_at = fx.get("time_last_update_utc")
    except Exception as e:
        print("FX fetch failed:", e)
        official_at = prev.get("official_at")

    plan = [("USDT_EGP", "EGP", "binance-p2p", binance_pair),
            ("USDT_SAR", "SAR", "binance-p2p", binance_pair),
            ("USDT_BRL", "BRL", "bybit-p2p", bybit_pair)]
    pairs, ok, failed = {}, 0, []
    for key, fiat, source, fn in plan:
        try:
            res = fn(fiat)
            entry = {"asset": "USDT", "fiat": fiat, "source": source,
                     "buy": res["buy"], "sell": res["sell"],
                     "buy_ads_used": res["buy_ads_used"], "sell_ads_used": res["sell_ads_used"],
                     "updated_at": now_iso()}
            off = official.get(fiat)
            if off and entry["buy"]:
                entry["official"] = off
                entry["spread_pct"] = round((entry["buy"] - off) / off * 100, 2)
            pairs[key] = entry
            ok += 1
            print(key, "OK", entry["buy"], entry["sell"])
        except Exception as e:
            failed.append(f"{key}: {e}")
            if key in prev_pairs:
                pairs[key] = prev_pairs[key]
                pairs[key]["stale_carryover"] = True
                print(key, "FAILED, keeping previous:", e)
            else:
                print(key, "FAILED, no previous data:", e)

    if not pairs:
        print("No pairs at all; not writing file")
        sys.exit(1)
    out = {"generated_at": now_iso(), "official_at": official_at,
           "official_source": "open.er-api.com USD reference rate", "pairs": pairs}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("wrote", OUT, "ok:", ok, "failed:", failed)

if __name__ == "__main__":
    main()
