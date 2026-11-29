# -*- coding: utf-8 -*-
"""practice.py — 固定規則下單練習(BTC，虛擬資金，不碰任何交易所帳戶)。規則見 PRACTICE.md(v1 已鎖定)。
流程：自己看圖判斷 → 送出答案 → 程式照規則核對 → 全對才掛單；第一次的答案(對或錯)都會記下。
指令：
  python practice.py order <long|short> --entry 60100 --sl 59500 --tp 61000 --reason "..."
  python practice.py notrade --reason "..."          # 判斷「現在不能下單」
  python practice.py status
  python practice.py answer                          # 看規則算出的答案(練習時先判斷再看)"""
import os, sys, json, random, argparse
import duel
from duel import MIN, FEE_SIDE, SLIP, now_ms, tw, klines, minute_bars, last_price

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.environ.get("PRACTICE_STATE") or os.path.join(HERE, "practice_state.json")
VERSION = "v1"
SYM = "BTC"
HOUR, M15 = 60 * MIN, 15 * MIN
START_EQ, RISK_PCT = 1000.0, 1.0
EMA_N, EMA_BACK, PIVOT_W, ATR_N, ATR_MULT = 50, 10, 2, 14, 0.1
RR, MIN_DIST, MAX_DIST = 1.5, 0.006, 0.03
TTL_MS = 24 * HOUR
TARGET_N = 40
TOL = 0.0007          # 看圖讀價的容許誤差 0.07%(停利另依你填的進場、停損換算)
SIDE_TW = {"long": "做多", "short": "做空", None: "不下單"}


# ───────── 規則(純函式) ─────────
def closed(bars, size, t):
    return [b for b in bars if b[0] + size <= t]


def ema(values, n):
    out, k = [], 2 / (n + 1)
    e = sum(values[:n]) / n
    for i, v in enumerate(values):
        if i < n - 1:
            out.append(None)
        elif i == n - 1:
            out.append(e)
        else:
            e = v * k + e * (1 - k)
            out.append(e)
    return out


def atr(bars, n=ATR_N):
    tr = [max(b[2] - b[3], abs(b[2] - a[4]), abs(b[3] - a[4])) for a, b in zip(bars, bars[1:])]
    a = sum(tr[:n]) / n
    for v in tr[n:]:
        a = (a * (n - 1) + v) / n
    return a


def direction(h1):
    c = [b[4] for b in h1]
    e = ema(c, EMA_N)
    if c[-1] > e[-1] and e[-1] > e[-1 - EMA_BACK]:
        return "long"
    if c[-1] < e[-1] and e[-1] < e[-1 - EMA_BACK]:
        return "short"
    return None


def pivots(bars, kind):
    """已確認的轉折點(左右各 2 根)，舊到新：[(open_ms, 價)]。"""
    idx = 3 if kind == "low" else 2
    out = []
    for i in range(PIVOT_W, len(bars) - PIVOT_W):
        v = bars[i][idx]
        others = [bars[j][idx] for j in range(i - PIVOT_W, i + PIVOT_W + 1) if j != i]
        if (v < min(others)) if kind == "low" else (v > max(others)):
            out.append((bars[i][0], v))
    return out


def plan(h1, m15, price):
    """回傳規則答案。side=None 代表不下單，why 說明原因。h1/m15 只能放已收盤的 K 棒。"""
    side = direction(h1)
    if side is None:
        return dict(side=None, why="1H 兩項方向條件沒有同時成立")
    kind = "low" if side == "long" else "high"
    below = side == "long"
    cands = [p for p in pivots(m15, kind) if (p[1] < price if below else p[1] > price)]
    if not cands:
        return dict(side=None, why="15M 找不到符合的轉折點")
    et, entry = cands[-1]
    cands = [p for p in pivots(h1, kind) if (p[1] < entry if below else p[1] > entry)]
    if not cands:
        return dict(side=None, why="1H 找不到停損用的轉折點")
    st_, sp = cands[-1]
    a = atr(h1)
    sl = sp - ATR_MULT * a if below else sp + ATR_MULT * a
    dist = abs(entry - sl)
    pct = dist / entry
    if not MIN_DIST <= pct <= MAX_DIST:
        return dict(side=None, why="停損距離 %.2f%% 不在 0.6%%～3%% 之內，跳過" % (pct * 100),
                    skipped_side=side)
    tp = entry + RR * dist if below else entry - RR * dist
    return dict(side=side, entry=entry, entry_pivot_ms=et, sl=sl, stop_pivot=sp, stop_pivot_ms=st_,
                atr=a, tp=tp, dist_pct=pct, why="")


def grade(ans, side, entry=None, sl=None, tp=None):
    """逐步核對，回傳不符合的步驟(空 list = 全對)。"""
    if side != ans["side"]:
        return ["方向/是否下單"]
    if side is None:
        return []
    bad = []
    if abs(entry - ans["entry"]) > ans["entry"] * TOL:
        bad.append("進場(15M 轉折點)")
    if abs(sl - ans["sl"]) > ans["sl"] * TOL:
        bad.append("停損(1H 轉折點 + 0.1×ATR)")
    sign = 1 if side == "long" else -1
    want = entry + sign * RR * abs(entry - sl)
    if abs(tp - want) > want * TOL:
        bad.append("停利(1.5R)")
    return bad


# ───────── 成交與結算 ─────────
def sizing(equity, entry, sl):
    per_unit = abs(entry - sl) + FEE_SIDE * (entry + sl) + SLIP * sl
    return equity * RISK_PCT / 100 / per_unit


def close_leg(st, who, leg, ms, px, why):
    sign = 1 if leg["side"] == "long" else -1
    pnl = sign * (px - leg["entry"]) * leg["qty"] - FEE_SIDE * (leg["entry"] + px) * leg["qty"]
    leg.update(status="CLOSED", exit_ms=ms, exit_px=round(px, 2), exit_why=why, pnl=round(pnl, 4))
    st["equity"][who] = round(st["equity"][who] + pnl, 4)


def check_exit(st, who, leg, bar, fill_bar=False):
    ms, op, h, l, _ = bar
    long = leg["side"] == "long"
    slipped = leg["sl"] * ((1 - SLIP) if long else (1 + SLIP))
    if (l <= leg["sl"]) if long else (h >= leg["sl"]):             # 同一根都碰到以停損計
        gap = not fill_bar and ((op < leg["sl"]) if long else (op > leg["sl"]))
        close_leg(st, who, leg, ms, op if gap else slipped, "停損")
    elif not fill_bar and ((h >= leg["tp"]) if long else (l <= leg["tp"])):
        close_leg(st, who, leg, ms, leg["tp"], "停利")


def open_control(st, o, ms, coin):
    """隨機對照：同時間、同價位成交，停損/停利距離相同，方向丟硬幣。"""
    d, t = abs(o["entry"] - o["sl"]), abs(o["tp"] - o["entry"])
    sign = 1 if coin == "long" else -1
    sl, tp = o["entry"] - sign * d, o["entry"] + sign * t
    o["control"] = dict(side=coin, entry=o["entry"], sl=sl, tp=tp, status="OPEN",
                        qty=sizing(st["equity"]["control"], o["entry"], sl), last_ms=ms)


def advance(st, o, bar, h1, coin=None):
    ms, _, h, l, _ = bar
    long = o["side"] == "long"
    if o["status"] == "PENDING":
        if ms - o["created_ms"] >= TTL_MS:
            o.update(status="CANCELLED", exit_ms=ms, exit_why="24 小時未成交")
        elif ms % HOUR == 0 and direction(closed(h1, HOUR, ms)) != o["side"]:
            o.update(status="CANCELLED", exit_ms=ms, exit_why="1H 條件不再成立")
        elif (l <= o["entry"]) if long else (h >= o["entry"]):
            o.update(status="OPEN", fill_ms=ms, qty=sizing(st["equity"]["user"], o["entry"], o["sl"]))
            open_control(st, o, ms, coin or random.SystemRandom().choice(["long", "short"]))
            check_exit(st, "user", o, bar, fill_bar=True)
            check_exit(st, "control", o["control"], bar, fill_bar=True)
        o["last_ms"] = ms
        return
    if o["status"] == "OPEN":
        check_exit(st, "user", o, bar)
        o["last_ms"] = ms


def settle(st):
    until = now_ms()
    for o in st["orders"]:
        ctl = o.get("control")
        user_live = o["status"] in ("PENDING", "OPEN")
        if not user_live and not (ctl and ctl["status"] == "OPEN"):
            continue
        start = o["last_ms"] if user_live else ctl["last_ms"]
        if user_live and ctl and ctl["status"] == "OPEN":
            start = min(o["last_ms"], ctl["last_ms"])
        h1 = klines(SYM, "1h", o["created_ms"] - 600 * HOUR, 1500)
        for bar in minute_bars(SYM, start + MIN, until):
            if o["status"] in ("PENDING", "OPEN") and bar[0] > o["last_ms"]:
                was_pending = o["status"] == "PENDING"
                advance(st, o, bar, h1)
                if was_pending and o.get("control"):
                    o["control"]["last_ms"] = bar[0]
                    continue
            c = o.get("control")
            if c and c["status"] == "OPEN" and bar[0] > c["last_ms"]:
                check_exit(st, "control", c, bar)
                c["last_ms"] = bar[0]


# ───────── 介面 ─────────
def load():
    if os.path.exists(STATE):
        return json.load(open(STATE, encoding="utf-8"))
    return dict(version=VERSION, next_id=1, equity=dict(user=START_EQ, control=START_EQ), orders=[], attempts=[])


def save(st):
    json.dump(st, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def live_answer():
    t = now_ms()
    h1 = closed(klines(SYM, "1h", limit=600), HOUR, t)
    m15 = closed(klines(SYM, "15m", limit=600), M15, t)
    return t, plan(h1, m15, last_price(SYM))


def show_answer(a):
    if a["side"] is None:
        print("規則答案：不下單（%s）" % a["why"])
        return
    print("規則答案：%s｜進場 %.1f（15M 轉折 %s）｜停損 %.1f（1H 轉折 %.1f @%s，ATR %.1f）｜停利 %.1f｜停損距離 %.2f%%" % (
        SIDE_TW[a["side"]], a["entry"], tw(a["entry_pivot_ms"]), a["sl"], a["stop_pivot"],
        tw(a["stop_pivot_ms"]), a["atr"], a["tp"], a["dist_pct"] * 100))


def submit(st, side, vals, reason):
    """核對一次判斷；全對且要下單就掛單。呼叫前要先 settle，呼叫後要 save。"""
    if any(x["status"] in ("PENDING", "OPEN") for x in st["orders"]):
        raise ValueError("已有一張掛單或持倉（同時只能一張）。")
    t, a = live_answer()
    wrong = grade(a, side, *vals)
    st["attempts"].append(dict(ms=t, side=side, entry=vals[0], sl=vals[1], tp=vals[2], reason=reason,
                               wrong=wrong, answer=a))
    order = None
    if side and not wrong:
        order = dict(id=st["next_id"], version=VERSION, side=side, entry=round(a["entry"], 2),
                     sl=round(a["sl"], 2), tp=round(a["tp"], 2), reason=reason, status="PENDING",
                     created_ms=t, last_ms=(t // MIN) * MIN, fill_ms=None, qty=None, control=None,
                     exit_ms=None, exit_px=None, exit_why=None, pnl=None)
        st["next_id"] += 1
        st["orders"].append(order)
    return dict(wrong=wrong, answer=a, order=order)


def show(st):
    filled = [o for o in st["orders"] if o.get("fill_ms")]
    done = [o for o in filled if o["status"] == "CLOSED"]
    first = st["attempts"]
    print("規則 %s｜成交且結束 %d / %d 筆｜判斷核對 %d 次、全對 %d 次" % (
        st["version"], len(done), TARGET_N, len(first), sum(not a["wrong"] for a in first)))
    for o in st["orders"]:
        s = "#%d %s %s｜進場 %.1f｜停損 %.1f｜停利 %.1f｜%s" % (
            o["id"], tw(o["created_ms"]), SIDE_TW[o["side"]], o["entry"], o["sl"], o["tp"],
            {"PENDING": "掛單中", "OPEN": "持倉中", "CLOSED": "已平倉", "CANCELLED": "已取消"}[o["status"]])
        if o["status"] == "CLOSED":
            s += "（%s，%+.2f）" % (o["exit_why"], o["pnl"])
        if o["status"] == "CANCELLED":
            s += "（%s）" % o["exit_why"]
        print("  " + s)
        print("      理由：" + o["reason"])
    if len(done) >= TARGET_N and all(o["control"]["status"] == "CLOSED" for o in done):
        print("滿 %d 筆：你 %.2f｜隨機對照 %.2f" % (TARGET_N, st["equity"]["user"], st["equity"]["control"]))
    else:
        print("（滿 %d 筆前不看總績效與對照結果）" % TARGET_N)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("order")
    o.add_argument("side", choices=["long", "short"])
    for k in ("entry", "sl", "tp"):
        o.add_argument("--" + k, type=float, required=True)
    o.add_argument("--reason", required=True)
    n = sub.add_parser("notrade"); n.add_argument("--reason", required=True)
    sub.add_parser("status"); sub.add_parser("answer")
    args = ap.parse_args()
    if args.cmd == "answer":
        show_answer(live_answer()[1]); return
    st = load(); settle(st); save(st)
    if args.cmd == "status":
        show(st); return
    side = args.side if args.cmd == "order" else None
    vals = (args.entry, args.sl, args.tp) if side else (None, None, None)
    try:
        r = submit(st, side, vals, args.reason)
    except ValueError as e:
        sys.exit("拒絕：%s" % e)
    save(st)
    if r["wrong"]:
        print("不符合的步驟：" + "、".join(r["wrong"]))
    else:
        print("判斷符合規則。")
    show_answer(r["answer"])
    if r["order"]:
        print("已掛單（照規則算出的價位記錄）。")


if __name__ == "__main__":
    main()
