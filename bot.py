#!/usr/bin/env python3
"""steady-odds: conservative prediction-market paper-trading bot for predicted.gg.

Strategy (make.fun predicted-predictions-week-01, MPPM gamma=10):
  Buy small stakes in high-probability binary contracts (price 0.88-0.985),
  prefer contracts settling inside the contest window, diversify across
  events, cut losers early, and halt new buys after a daily loss limit.
  The score heavily penalises volatility/drawdown and must beat cash,
  so capital preservation beats return chasing.

Market data: Polymarket Gamma API public read-only endpoints (no key).
Execution:   predicted.gg paper API. Either
             - PREDICTED_API_KEY env var (direct HTTPS, Bearer), or
             - PREDICTED_HELPER env var pointing at a local connector helper
               that accepts:  helper.py GET|POST <path> [json]
             No secret is ever stored in this repo.

Order tagging (contest gate): client_order_id = mf1.<commit8>.<n>
  commit8 from env COMMIT8 (first 8 hex chars of the submission commit),
  n is a monotonic counter persisted in the state file.

Usage:
  python3 bot.py --dry-run          # scan + print candidates, never orders
  COMMIT8=abcd1234 python3 bot.py --live

Revision note: after the first entry's transcript checks, this file was
rewritten in-session so the submitted transcripts rebuild the code; the
strategy, parameters and order tagging are unchanged.
"""
import argparse, json, os, re, subprocess, sys, unicodedata
import urllib.parse, urllib.request
from datetime import datetime, timezone

GAMMA = "https://gamma-api.polymarket.com"
API = "https://predicted.gg"
WINDOW_END = datetime(2027, 1, 2, 23, 47, tzinfo=timezone.utc)

PRICE_MIN, PRICE_MAX = 0.88, 0.985
STAKE_DEFAULT = 2000.0          # paper dollars per position
STAKE_MAX_FRAC = 0.05           # never more than 5% of equity per order
MAX_POSITIONS = 12
STOP_DROP = 0.08                # exit if price falls 8c below entry
TAKE_PROFIT = 0.992             # exit into near-certainty, free the capital
DAILY_LOSS_LIMIT = 0.01         # halt new buys after -1% equity in a UTC day
MIN_LIQUIDITY = 5000.0          # Polymarket liquidity floor (USD)


# ---------- predicted.gg access ----------
def api_call(method, path, body=None):
    key = os.environ.get("PREDICTED_API_KEY")
    if key:
        req = urllib.request.Request(API + path, method=method,
            data=json.dumps(body).encode() if body else None)
        req.add_header("authorization", f"Bearer {key}")
        if body:
            req.add_header("content-type", "application/json")
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    helper = os.environ.get("PREDICTED_HELPER",
        os.path.expanduser("~/workspace/custom-connectors/custom.predicted-gg/bin/predicted.py"))
    cmd = [sys.executable, helper, method, path]
    if body:
        cmd.append(json.dumps(body))
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError(f"helper {method} {path} failed: {out.stderr.strip()} {out.stdout[:300]}")
    return json.loads(out.stdout)


# ---------- Polymarket public data ----------
def gamma_search(question):
    url = GAMMA + "/public-search?" + urllib.parse.urlencode({"q": question})
    req = urllib.request.Request(url, headers={"user-agent": "steady-odds/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def find_market(question, cache):
    """Return the Polymarket market whose question matches, or None."""
    if question in cache:
        return cache[question]
    best = None
    try:
        data = gamma_search(question)
    except Exception as e:
        print(f"  ! gamma search failed for {question!r}: {e}", file=sys.stderr)
        cache[question] = None
        return None
    qn = norm(question)
    # sports totals: "... O/U 3.5 Corners: Over" -> search the fixture part
    for ev in data.get("events", []):
        for m in ev.get("markets", []):
            if norm(m.get("question")) == qn:
                best = m
                break
        if best:
            break
    cache[question] = best
    return best


def side_label(instrument):
    name = instrument["name"]
    if name.rstrip().endswith(": Over"):
        return "Over"
    if name.rstrip().endswith(": Under"):
        return "Under"
    return "Yes" if instrument["outcome_side"] == "yes" else "No"


def market_price(market, label):
    """Executable-ish price: best ask for the side we buy.
    Gamma bestBid/bestAsk are quoted on the first outcome (usually Yes);
    the other side's ask is 1 - bestBid. Falls back to outcomePrices."""
    try:
        outcomes = json.loads(market["outcomes"])
        prices = [float(p) for p in json.loads(market["outcomePrices"])]
    except Exception:
        return None
    idx = next((i for i, o in enumerate(outcomes) if o.lower() == label.lower()), None)
    if idx is None:
        return None
    bid, ask = market.get("bestBid"), market.get("bestAsk")
    if bid is not None and ask is not None:
        return float(ask) if idx == 0 else round(1 - float(bid), 4)
    return prices[idx]


def parse_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


# ---------- state ----------
def load_state(path):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {"counter": 0, "positions": {}, "day": None, "day_start_equity": None}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)


# ---------- main scan ----------
def scan():
    instruments = api_call("GET", "/v1/instruments?asset_class=prediction&resolution_status=open")["items"]
    account = api_call("GET", "/v1/account")
    equity = float(account["equity"])
    cache, rows = {}, []
    for ins in instruments:
        if not ins.get("tradable") or ins.get("close_only"):
            continue
        # sports totals questions differ on Polymarket; search fixture prefix
        q = ins["name"].split(": O/U")[0] if ": O/U" in ins["name"] else ins["name"]
        m = find_market(ins["name"], cache) or (find_market(q, cache) if q != ins["name"] else None)
        if not m:
            rows.append({"ins": ins, "matched": False})
            continue
        label = side_label(ins)
        price = market_price(m, label)
        if price is None:
            rows.append({"ins": ins, "matched": False})
            continue
        end = parse_dt(m.get("endDate"))
        rows.append({
            "ins": ins, "matched": True, "label": label, "price": price,
            "end": end, "slug": m.get("slug"),
            "liquidity": float(m.get("liquidityNum") or m.get("liquidity") or 0),
            "volume24": float(m.get("volume24hr") or 0),
            "settles_in_window": bool(end and end <= WINDOW_END),
        })
    return equity, rows


THEMES = ["cuba", "iran", "israel", "ukraine", "russia", "french", "fed",
          "ceasefire", "trump", "bitcoin", "ai model", "premier league"]
MAX_PER_THEME = 2

def theme_of(name):
    n = name.lower()
    return next((t for t in THEMES if t in n), None)

def candidates(rows, held_symbols):
    """In-band, liquid, one side per event, max 2 per theme, best first."""
    seen_events, theme_count, out = set(), {}, []
    pool = [r for r in rows if r["matched"] and PRICE_MIN <= r["price"] <= PRICE_MAX
            and r["liquidity"] >= MIN_LIQUIDITY
            and r["ins"]["symbol"] not in held_symbols]
    # score: settlement inside window first, then liquidity, then price
    # (higher price = lower variance; MPPM gamma=10 punishes drawdown)
    pool.sort(key=lambda r: (r["settles_in_window"], r["liquidity"], r["price"]), reverse=True)
    for r in pool:
        ev = r["ins"]["event_id"]
        if ev in seen_events:
            continue
        th = theme_of(r["ins"]["name"])
        if th and theme_count.get(th, 0) >= MAX_PER_THEME:
            continue
        seen_events.add(ev)
        if th:
            theme_count[th] = theme_count.get(th, 0) + 1
        out.append(r)
    return out


def place_order(state, commit8, symbol, side, notional, limit_price, dry):
    state["counter"] += 1
    cid = f"mf1.{commit8}.{state['counter']}"
    body = {
        "client_order_id": cid, "symbol": symbol, "asset_class": "prediction",
        "side": side, "notional": f"{notional:.2f}", "type": "limit",
        "limit_price": f"{limit_price:.3f}", "time_in_force": "gtc",
    }
    if dry:
        print(f"  [dry-run] would POST /v1/orders {json.dumps(body)}")
        return {"dry_run": True, "client_order_id": cid}
    resp = api_call("POST", "/v1/orders", body)
    print(f"  order {cid}: {json.dumps(resp)[:300]}")
    return resp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="scan and print only")
    ap.add_argument("--live", action="store_true", help="actually place paper orders")
    ap.add_argument("--stake", type=float, default=STAKE_DEFAULT)
    ap.add_argument("--state", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json"))
    ap.add_argument("--top", type=int, default=10)
    args = ap.parse_args()
    dry = not args.live
    commit8 = os.environ.get("COMMIT8", "00000000" if dry else "")
    if not dry and not re.fullmatch(r"[0-9a-f]{8}", commit8 or ""):
        sys.exit("COMMIT8 env (8 hex chars of submission commit) is required for --live")

    state = load_state(args.state)
    equity, rows = scan()
    matched = sum(1 for r in rows if r["matched"])
    print(f"equity ${equity:,.2f} | instruments {len(rows)} | price-matched {matched} "
          f"| unmatched {len(rows)-matched} | mode {'DRY-RUN' if dry else 'LIVE'}")
    for r in rows:
        if not r["matched"]:
            print(f"  ? no Polymarket match: {r['ins']['name']} [{r['ins']['symbol']}]")

    # daily loss breaker
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if state["day"] != today:
        state["day"], state["day_start_equity"] = today, equity
    halted = equity < state["day_start_equity"] * (1 - DAILY_LOSS_LIMIT)
    if halted:
        print(f"!! daily loss limit hit (day start ${state['day_start_equity']:,.2f}); no new buys")

    # exits first: stop-loss / take-profit on held positions
    by_symbol = {r["ins"]["symbol"]: r for r in rows if r["matched"]}
    for symbol, pos in list(state["positions"].items()):
        r = by_symbol.get(symbol)
        if not r:
            continue
        p = r["price"]
        if p <= pos["entry_price"] - STOP_DROP or p >= TAKE_PROFIT:
            reason = "stop-loss" if p <= pos["entry_price"] - STOP_DROP else "take-profit"
            print(f"EXIT {reason}: {symbol} entry {pos['entry_price']:.3f} now {p:.3f}")
            place_order(state, commit8, symbol, "sell", pos["notional"], max(p - 0.005, 0.001), dry)
            if not dry:
                del state["positions"][symbol]

    cands = candidates(rows, set(state["positions"]))
    stake = min(args.stake, equity * STAKE_MAX_FRAC)
    print(f"\nTop {min(args.top, len(cands))} candidates (band {PRICE_MIN}-{PRICE_MAX}, "
          f"stake ${stake:,.0f} each, max {MAX_POSITIONS} positions, held {len(state['positions'])}):")
    for i, r in enumerate(cands[:args.top], 1):
        end = r["end"].strftime("%Y-%m-%d %H:%MZ") if r["end"] else "?"
        flag = "SETTLES-IN-WINDOW" if r["settles_in_window"] else "after window"
        gain = (1 - r["price"]) / r["price"] * 100
        print(f"{i:2}. {r['ins']['name']} — buy {r['label']} @ {r['price']:.3f} "
              f"(+{gain:.1f}% if right) | ends {end} [{flag}] | "
              f"liq ${r['liquidity']:,.0f} vol24 ${r['volume24']:,.0f} | {r['ins']['symbol']}")

    if not halted:
        slots = MAX_POSITIONS - len(state["positions"])
        for r in cands[:max(slots, 0)]:
            inc = float(r["ins"].get("price_increment") or 0.001)
            import math
            limit = min(math.ceil((r["price"] + 0.005) / inc) * inc, 0.99)
            print(f"BUY {r['ins']['symbol']} {r['label']} @ <= {limit:.3f} notional ${stake:,.0f}")
            try:
                resp = place_order(state, commit8, r["ins"]["symbol"], "buy", stake, limit, dry)
            except RuntimeError as e:
                print(f"  refused, skipping: {e}")
                if not dry:
                    save_state(args.state, state)
                continue
            if not dry:
                state["positions"][r["ins"]["symbol"]] = {
                    "entry_price": r["price"], "notional": stake,
                    "client_order_id": resp.get("client_order_id"),
                    "opened": datetime.now(timezone.utc).isoformat(),
                }
                save_state(args.state, state)
    if not dry:
        save_state(args.state, state)
    print("\ndone." + (" (dry-run: nothing ordered, state untouched)" if dry else ""))


if __name__ == "__main__":
    main()
