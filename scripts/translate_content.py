#!/usr/bin/env python3
"""Translate P2PUSDT site content via OpenRouter (OpenAI-compatible API).

Contract: content/en.json is a flat dict {"<key>": "<english text>"} plus an
optional "_meta" object (skipped). For each target language we write
content/<lang>.json with the same keys translated. Per-key source hashes in
_meta.hashes mean unchanged strings are never re-translated (cost control).

Needs env: OPENROUTER_API_KEY. Optional: OPENROUTER_MODEL.
Stdlib only. Run manually via the translate.yml workflow.
"""
import hashlib, json, os, sys, time, urllib.request

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTENT = os.path.join(BASE, "content")
API_URL = "https://openrouter.ai/api/v1/chat/completions"
MODELS = ([os.environ["OPENROUTER_MODEL"]] if os.environ.get("OPENROUTER_MODEL") else []) + [
    "anthropic/claude-haiku-5.5",
    "openai/gpt-4o-mini",
    "anthropic/claude-haiku-4.5",
]
MODEL = MODELS[0]  # active model, switched on 404
KEY = os.environ.get("OPENROUTER_API_KEY", "")
LANGS = {
    "es": "Spanish", "fr": "French", "de": "German", "zh": "Simplified Chinese",
    "ru": "Russian", "tr": "Turkish", "hi": "Hindi",
}
KEEP = ("USDT", "P2P", "P2PUSDT", "Binance", "OKX", "Bybit",
        "EGP", "SAR", "BRL", "AED", "TRY", "NGN", "INR", "PKR", "CNY", "IDR")
ONLY = os.environ.get("OPENROUTER_LANGS", "")
if ONLY:
    _keep = {x.strip() for x in ONLY.split(",") if x.strip()}
    LANGS = {k: v for k, v in LANGS.items() if k in _keep}
BATCH = 40
HDRS = {"Content-Type": "application/json", "User-Agent": "p2pusdt-translate/1.0"}


def log(*a):
    print(*a, flush=True)


def h(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def call_api(messages, tries=2):
    global MODEL
    start = MODELS.index(MODEL) if MODEL in MODELS else 0
    for mi in range(start, len(MODELS)):
        model = MODELS[mi]
        body = json.dumps({
            "model": model,
            "messages": messages,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }).encode("utf-8")
        for attempt in range(tries):
            try:
                req = urllib.request.Request(API_URL, data=body, headers={
                    **HDRS, "Authorization": "Bearer " + KEY})
                with urllib.request.urlopen(req, timeout=120) as r:
                    data = json.loads(r.read().decode("utf-8"))
                if model != MODEL:
                    log("switched model: %s -> %s" % (MODEL, model))
                    MODEL = model
                return data["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as e:
                try:
                    ebody = e.read().decode("utf-8", "replace")[:300]
                except Exception:
                    ebody = ""
                log("api error %s (model %s, attempt %d): %s" % (e.code, model, attempt + 1, ebody))
                if e.code in (401, 402, 403):
                    log("fatal auth/billing error, aborting")
                    sys.exit(1)
                if e.code == 404:
                    break  # next model
                time.sleep(4 * (attempt + 1))
            except Exception as e:
                log("api error (model %s, attempt %d): %s" % (model, attempt + 1, e))
                time.sleep(4 * (attempt + 1))
    return None


def parse_json_object(text):
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[-1].rsplit("```", 1)[0]
    return json.loads(t)


def translate_batch(items, lang_name):
    """items: list of (key, english). Returns {key: translation} or partial."""
    sys_prompt = (
        "You are a professional translator for a website about live USDT P2P "
        "market prices and safe trading education. Translate each value into "
        "%s. Rules: keep these tokens exactly as-is: %s; keep URLs, numbers, "
        "and {placeholders} unchanged; do not add explanations; use neutral "
        "standard %s (no slang); preserve meaning precisely, especially "
        "risk warnings and disclaimers. Reply with a strict JSON object "
        "mapping each input key to its translation." % (lang_name, ", ".join(KEEP), lang_name))
    user = json.dumps({k: v for k, v in items}, ensure_ascii=False)
    out = call_api([{"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user}])
    if not out:
        return {}
    try:
        return parse_json_object(out)
    except Exception as e:
        log("parse error:", e)
        return {}


def placeholders_ok(src, dst):
    import re
    p = lambda s: sorted(re.findall(r"\{[^{}]+\}|https?://[^\s)\]]+", s))
    return p(src) == p(dst)


def main():
    if not KEY:
        log("OPENROUTER_API_KEY not set; nothing to do.")
        sys.exit(1)
    src_all = json.load(open(os.path.join(CONTENT, "en.json"), encoding="utf-8"))
    src = {k: v for k, v in src_all.items() if k != "_meta" and isinstance(v, str)}
    log("source keys:", len(src), "model:", MODEL)
    for lang, name in LANGS.items():
        path = os.path.join(CONTENT, lang + ".json")
        existing = {}
        if os.path.exists(path):
            existing = json.load(open(path, encoding="utf-8"))
        old_hashes = (existing.get("_meta") or {}).get("hashes") or {}
        prev = {k: v for k, v in existing.items() if k != "_meta"}
        todo = [(k, v) for k, v in src.items()
                if old_hashes.get(k) != h(v)
                or not str(prev.get(k) or "").strip()]
        log("%s: %d keys to translate (%d kept)" % (lang, len(todo), len(src) - len(todo)))
        out = dict(existing)
        out.pop("_meta", None)
        failed = []
        for i in range(0, len(todo), BATCH):
            chunk = todo[i:i + BATCH]
            res = translate_batch(chunk, name)
            for k, v in chunk:
                t = res.get(k)
                if isinstance(t, str) and t.strip() and placeholders_ok(v, t):
                    out[k] = t
                else:
                    failed.append(k)
            time.sleep(1)
        # one retry pass, singly, for failures
        for k in list(failed):
            res = translate_batch([(k, src[k])], name)
            t = res.get(k)
            if isinstance(t, str) and t.strip() and placeholders_ok(src[k], t):
                out[k] = t
                failed.remove(k)
        # point internal locale links at this locale instead of /en/
        for k, v in list(out.items()):
            if isinstance(v, str) and "/en/" in v:
                out[k] = v.replace("](/en/", "](/%s/" % lang).replace('"/en/', '"/%s/' % lang)
        out["_meta"] = {"lang": lang, "model": MODEL,
                        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "hashes": {k: h(v) for k, v in src.items()},
                        "failed": failed}
        json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        log("%s: written, %d failed" % (lang, len(failed)))
    log("done")


if __name__ == "__main__":
    main()
