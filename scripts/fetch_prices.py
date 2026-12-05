#!/usr/bin/env python3
"""Fetch P2P USDT prices and top ads (Binance/OKX/Bybit) and write prices.json + ads.json.
Stdlib only. On a pair failure, keeps the previous values from the existing files.
"""
import json, os, statistics, subprocess, sys, time, urllib.request, datetime

BINANCE_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
BYBIT_URL = "https://api2.bybit.com/fiat/otc/item/online"
OKX_URL = "https://www.okx.com/v3/c2c/tradingOrders/books"
FX_URL = "https://open.er-api.com/v6/latest/USD"
BASE = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
OUT = os.path.join(BASE, "prices.json")
OUT_ADS = os.path.join(BASE, "ads.json")
HDRS = {"User-Agent": "Mozilla/5.0 (compatible; p2pusdt-price-bot)", "Content-Type": "application/json"}

MIN_COMPLETION = 0.95
MIN_ORDERS = 50
TOP_N = 10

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

# ---------- Binance ----------
def binance_search(fiat, trade_type):
    d = post(BINANCE_URL, {"fiat": fiat, "asset": "USDT", "tradeType": trade_type,
                           "page": 1, "rows": 20, "payTypes": [], "publisherType": None})
    return d.get("data") or []

def binance_ads(fiat, trade_type, side_label):
    """side_label: 'buy' = user buys USDT (advertiser sells); 'sell' = user sells."""
    ads = []
    for a in binance_search(fiat, trade_type):
        adv, advr = a.get("adv", {}), a.get("advertiser", {})
        fr = advr.get("monthFinishRate"); mc = advr.get("monthOrderCount") or 0
        try:
            if fr is not None and float(fr) < MIN_COMPLETION:
                continue
            if int(mc) < MIN_ORDERS:
                continue
            payments = [tm.get("tradeMethodName") for tm in (adv.get("tradeMethods") or []) if tm.get("tradeMethodName")]
            ads.append({
                "side": side_label,
                "price": float(adv["price"]),
                "available": float(adv.get("surplusAmount") or 0),
 "id": adv.get("advNo"),
 "url": f"https://c2c.binance.com/en/adv?code={adv.get('advNo')}",
 "link_type": "ad",
                "min": float(adv.get("minSingleTransAmount") or 0),
                "max": float(adv.get("maxSingleTransAmount") or 0),
                "payments": payments,
                "merchant": advr.get("nickName"),
                "orders": int(mc),
                "completion": round(float(fr), 4) if fr is not None else None,
            })
        except (KeyError, TypeError, ValueError):
            continue
    return ads[:TOP_N]

def binance_pair(fiat):
    """tradeType=BUY returns sell ads (what a user pays to BUY USDT); SELL returns buy ads."""
    out = {}
    for query, label in [("BUY", "buy"), ("SELL", "sell")]:
        ads = binance_ads(fiat, query, label)
        out[label] = median([a["price"] for a in ads])
        out[label + "_ads_used"] = len(ads)
        if out[label] is None:
            raise RuntimeError(f"binance {fiat} {query}: no usable ads")
    return out

# ---------- Bybit ----------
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

def bybit_items(fiat, side):
    d = post_bybit({"userId": "", "tokenId": "USDT", "currencyId": fiat, "payment": [],
                    "side": side, "size": "20", "page": "1", "amount": ""})
    return ((d.get("result") or {}).get("items")) or []

def bybit_ads(fiat, side, side_label):
    ads = []
    for it in bybit_items(fiat, side):
        rate = it.get("recentExecuteRate"); n = it.get("recentOrderNum") or 0
        try:
            if rate is not None and float(rate) < MIN_COMPLETION * 100:
                continue
            if int(n) < MIN_ORDERS:
                continue
            ads.append({
                "side": side_label,
                "price": float(it["price"]),
                "available": float(it.get("lastQuantity") or 0),
 "id": it.get("id"),
 "url": f"https://www.bybit.com/fiat/trade/otc/?actionType={1 if side_label == 'buy' else 0}&token=USDT&fiat={fiat}",
 "link_type": "market",
                "min": float(it.get("minAmount") or 0),
                "max": float(it.get("maxAmount") or 0),
                "payments": [],  # Bybit returns payment ids without a public name mapping
                "merchant": it.get("nickName"),
                "orders": int(n),
                "completion": round(float(rate) / 100, 4) if rate is not None else None,
            })
        except (KeyError, TypeError, ValueError):
            continue
    return ads[:TOP_N]

def bybit_pair(fiat):
    """side 1 = advertiser sells USDT (user BUY price); side 0 = advertiser buys (user SELL price)."""
    out = {}
    for side, label in [("1", "buy"), ("0", "sell")]:
        ads = bybit_ads(fiat, side, label)
        out[label] = median([a["price"] for a in ads])
        out[label + "_ads_used"] = len(ads)
        if out[label] is None:
            raise RuntimeError(f"bybit {fiat} side {side}: no usable ads")
    return out

# ---------- OKX ----------
def okx_book(fiat, side):
    """side 'sell' = advertiser sells USDT (user BUY price); 'buy' = user SELL price."""
    d = get(f"{OKX_URL}?side={side}&baseCurrency=USDT&quoteCurrency={fiat}&userType=all&paymentMethod=all")
    data = d.get("data") or {}
    return data.get("sell" if side == "sell" else "buy") or []

def okx_ads(fiat, side, side_label):
    ads = []
    for it in okx_book(fiat, side):
        rate = it.get("completedRate"); n = it.get("completedOrderQuantity") or 0
        try:
            if rate is not None and float(rate) < MIN_COMPLETION:
                continue
            if int(n) < MIN_ORDERS:
                continue
            ads.append({
                "side": side_label,
                "price": float(it["price"]),
                "available": float(it.get("availableAmount") or 0),
 "id": it.get("id"),
 "url": f"https://www.okx.com/p2p-markets/{fiat.lower()}/{side_label}-usdt",
 "link_type": "market",
                "min": float(it.get("quoteMinAmountPerOrder") or 0),
                "max": float(it.get("quoteMaxAmountPerOrder") or 0),
                "payments": it.get("paymentMethods") or [],
                "merchant": it.get("nickName"),
                "orders": int(n),
                "completion": round(float(rate), 4) if rate is not None else None,
            })
        except (KeyError, TypeError, ValueError):
            continue
    return ads[:TOP_N]

def okx_pair(fiat):
    out = {}
    for side, label in [("sell", "buy"), ("buy", "sell")]:
        ads = okx_ads(fiat, side, label)
        out[label] = median([a["price"] for a in ads])
        out[label + "_ads_used"] = len(ads)
        if out[label] is None:
            raise RuntimeError(f"okx {fiat} side {side}: no usable ads")
    return out

# ---------- plan ----------
# (pair key, fiat, source, price fn, ads platforms)
PLAN = [
    ("USDT_EGP", "EGP", "binance-p2p", binance_pair, ["binance", "okx", "bybit"]),
    ("USDT_SAR", "SAR", "binance-p2p", binance_pair, ["binance", "okx", "bybit"]),
    ("USDT_BRL", "BRL", "bybit-p2p", bybit_pair, ["bybit", "okx"]),
    ("USDT_AED", "AED", "binance-p2p", binance_pair, ["binance"]),
    ("USDT_TRY", "TRY", "binance-p2p", binance_pair, ["binance"]),
    ("USDT_NGN", "NGN", "okx-p2p", okx_pair, ["okx", "bybit"]),
    ("USDT_INR", "INR", "binance-p2p", binance_pair, ["binance"]),
    ("USDT_PKR", "PKR", "binance-p2p", binance_pair, ["binance"]),
    ("USDT_CNY", "CNY", "binance-p2p", binance_pair, ["binance"]),
    ("USDT_IDR", "IDR", "binance-p2p", binance_pair, ["binance"]),
]
ADS_FNS = {"binance": lambda fiat: [binance_ads(fiat, "BUY", "buy"), binance_ads(fiat, "SELL", "sell")],
           "okx": lambda fiat: [okx_ads(fiat, "sell", "buy"), okx_ads(fiat, "buy", "sell")],
           "bybit": lambda fiat: [bybit_ads(fiat, "1", "buy"), bybit_ads(fiat, "0", "sell")]}

def main():
    try:
        with open(OUT, encoding="utf-8") as f:
            prev = json.load(f)
    except Exception:
        prev = {}
    prev_pairs = prev.get("pairs", {})
    try:
        with open(OUT_ADS, encoding="utf-8") as f:
            prev_ads = json.load(f)
    except Exception:
        prev_ads = {}
    prev_ads_pairs = prev_ads.get("pairs", {})

    official = {}
    try:
        fx = get(FX_URL)
        rates = fx.get("rates", {})
        official = {k: rates[k] for k, _, _, _, _ in PLAN if k in rates}
        official_at = fx.get("time_last_update_utc")
    except Exception as e:
        print("FX fetch failed:", e)
        official_at = prev.get("official_at")

    pairs, ok, failed = {}, 0, []
    ads_pairs = {}
    for key, fiat, source, fn, ad_platforms in PLAN:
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

        # raw top ads per platform (best effort; keep previous on failure)
        plat_ads = {}
        for plat in ad_platforms:
            try:
                buy_ads, sell_ads = ADS_FNS[plat](fiat)
                plat_ads[plat] = {"buy": buy_ads, "sell": sell_ads}
            except Exception as e:
                print(f"ads {plat} {fiat} FAILED:", e)
                prev_plat = (prev_ads_pairs.get(key) or {}).get(plat)
                if prev_plat:
                    plat_ads[plat] = prev_plat
        if plat_ads:
            ads_pairs[key] = plat_ads

    if not pairs:
        print("No pairs at all; not writing file")
        sys.exit(1)
    out = {"generated_at": now_iso(), "official_at": official_at,
           "official_source": "open.er-api.com USD reference rate", "pairs": pairs}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("wrote", OUT, "ok:", ok, "failed:", failed)

    if ads_pairs:
        ads_out = {"generated_at": now_iso(),
                   "note": "Top P2P USDT ads after filtering advertisers below 95% completion or 50 monthly orders. side 'buy' = price a user pays to buy USDT.",
                   "pairs": ads_pairs}
        with open(OUT_ADS, "w", encoding="utf-8") as f:
            json.dump(ads_out, f, ensure_ascii=False, indent=2)
            f.write("\n")
        print("wrote", OUT_ADS, "currencies:", len(ads_pairs))

if __name__ == "__main__":
    main()
