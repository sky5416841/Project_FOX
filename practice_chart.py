# -*- coding: utf-8 -*-
"""practice_chart.py — practice_auto 的畫圖與 Discord 發圖。
圖上文字一律英文（伺服器沒有中文字型）；中文說明放在 Discord 訊息本文。
只畫價格、進出場線、轉折點與事件點，不顯示累計績效。"""
import io, os, json, uuid, datetime, urllib.request
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import practice as P
from duel import MIN, tw, klines

HOUR, M15 = P.HOUR, P.M15
TZ = datetime.timezone(datetime.timedelta(hours=8))
UP, DN = "#26a37a", "#d9534f"
STAGES = ("placed", "filled", "closed")


def _hm(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, TZ).strftime("%m-%d %H:%M")


def stage_of(o):
    """這張單目前走到哪一步（None＝還不需要發圖）。取消的單用 cancelled。"""
    if o["status"] == "CANCELLED":
        return "cancelled"
    if o["status"] == "CLOSED":
        return "closed"
    if o["status"] == "OPEN":
        return "filled"
    return "placed"


def _fetch(tf, size, a, b):
    out, t = [], a
    while t < b:
        bars = klines(P.SYM, tf, t, 1000)
        if not bars:
            break
        out += bars
        t = bars[-1][0] + size
    return sorted({x[0]: x for x in out if a <= x[0] <= b}.values())


def _candles(ax, bars, size):
    w = size * 0.6
    for t, o, h, l, c in bars:
        col = UP if c >= o else DN
        ax.vlines(t, l, h, color=col, lw=0.8)
        ax.bar(t, abs(c - o) or 1e-9, bottom=min(o, c), width=w, color=col)


def _ticks(ax, bars, step):
    idx = list(range(0, len(bars), max(1, len(bars) // step)))
    ax.set_xticks([bars[i][0] for i in idx])
    ax.set_xticklabels([_hm(bars[i][0])[3:] if _hm(bars[i][0])[3:] != "00:00" else _hm(bars[i][0]) for i in idx], fontsize=7)


def render(o, stage, end_ms):
    """回傳 PNG bytes。end_ms＝這個事件發生的時間（圖畫到這裡，不看未來）。"""
    ev = {"placed": o["created_ms"], "filled": o.get("fill_ms"), "closed": o.get("exit_ms"), "cancelled": o.get("exit_ms")}[stage] or end_ms
    left = max(o["created_ms"] - 14 * HOUR, ev - 70 * HOUR)
    m15 = _fetch("15m", M15, left, ev)
    h1w = _fetch("1h", HOUR, left - 40 * HOUR, ev)
    h1_hist = _fetch("1h", HOUR, ev - 330 * HOUR, ev)
    h1_closed = [b for b in h1_hist if b[0] + HOUR <= ev]
    ema = P.ema([b[4] for b in h1_closed], P.EMA_N)
    ema_pts = [(b[0] + HOUR / 2, v) for b, v in zip(h1_closed, ema) if b[0] >= h1w[0][0]]
    long = o["side"] == "long"
    lines = (("TP", o["tp"], "#35c28c"), ("Entry", o["entry"], "#4f8cff"), ("SL", o["sl"], "#ef6b6b"))
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(10, 8.2), facecolor="#0f1218", gridspec_kw={"height_ratios": [1, 1.3]})
    for ax, bars, size, title in ((a1, h1w, HOUR, "1H  (yellow = EMA50)"), (a2, m15, M15, "15M")):
        ax.set_facecolor("#0f1218")
        _candles(ax, bars, size)
        for name, v, col in lines:
            ax.axhline(v, color=col, ls="--", lw=1.2)
            ax.text(bars[-1][0] + size * 1.2, v, f"{name} {v:,.1f}", color=col, fontsize=8, va="center")
        ys = [x[1] for x in lines] + [b_[2] for b_ in bars] + [b_[3] for b_ in bars]
        if ax is a1:
            ys += [pt[1] for pt in ema_pts]
        lo, hi = min(ys), max(ys)
        pad = (hi - lo) * 0.06
        ax.set_ylim(lo - pad, hi + pad)
        ax.set_xlim(bars[0][0] - size, bars[-1][0] + size * 9)
        ax.set_title(title, color="#9fb4e8", fontsize=10, loc="left")
        ax.tick_params(colors="#8b95a7", labelsize=7)
        for s in ax.spines.values():
            s.set_color("#2b3240")
        ax.grid(alpha=0.12)
        _ticks(ax, bars, 8)
    a1.plot([p[0] for p in ema_pts], [p[1] for p in ema_pts], color="#ffd54a", lw=1.6)
    # 轉折點（只有新單才有記錄）
    if o.get("entry_pivot_ms") and m15:
        a2.scatter([o["entry_pivot_ms"] + M15 / 2], [o["entry"]], s=90, facecolors="none", edgecolors="#ffd54a", lw=2, zorder=5)
        a2.annotate("entry pivot (15M)", (o["entry_pivot_ms"] + M15 / 2, o["entry"]), xytext=(0, -22), textcoords="offset points", color="#ffd54a", fontsize=8, ha="center")
    if o.get("stop_pivot_ms") and h1w:
        a1.scatter([o["stop_pivot_ms"] + HOUR / 2], [o["stop_pivot"]], s=90, facecolors="none", edgecolors="#ffd54a", lw=2, zorder=5)
        a1.annotate("stop pivot (1H)", (o["stop_pivot_ms"] + HOUR / 2, o["stop_pivot"]), xytext=(0, -22 if long else 14), textcoords="offset points", color="#ffd54a", fontsize=8, ha="center")
    # 事件點
    for ax, size in ((a1, HOUR), (a2, M15)):
        if o.get("fill_ms") and o["fill_ms"] <= ev:
            ax.scatter([o["fill_ms"]], [o["entry"]], marker="^" if long else "v", s=110, color="#4f8cff", zorder=6)
        if stage == "closed" and o.get("exit_ms"):
            ax.scatter([o["exit_ms"]], [o["exit_px"]], marker="X", s=130, color="#ffffff", edgecolors="#000", zorder=7)
    head = {"placed": "ORDER PLACED (limit, waiting for fill)", "filled": "FILLED", "cancelled": "CANCELLED: " + (o.get("exit_why_en") or "not filled / condition gone"),
            "closed": "CLOSED: " + ("TAKE PROFIT" if o.get("exit_why") == "停利" else "STOP LOSS")}[stage]
    dist = abs(o["entry"] - o["sl"]) / o["entry"] * 100
    fig.suptitle(f"BTCUSDT perp | rule {o.get('version', 'v1')} AUTO #{o['id']} {'LONG' if long else 'SHORT'} | {head}\n"
                 f"event {_hm(ev)} (Taipei) | stop distance {dist:.2f}% | 1.5R target | virtual money",
                 color="#eef1f6", fontsize=11, x=0.02, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def caption(o, stage):
    side = P.SIDE_TW[o["side"]]
    dist = abs(o["entry"] - o["sl"]) / o["entry"] * 100
    ver = o.get("version", "v1")
    base = f"[{ver}] #{o['id']} {side}｜進場 {o['entry']:,.1f}｜停損 {o['sl']:,.1f}｜停利 {o['tp']:,.1f}｜停損距離 {dist:.2f}%"
    if stage == "placed":
        return f"📌 **自動版掛單** {base}\n時間 {tw(o['created_ms'])}（限價單，24 小時內碰到才成交）"
    if stage == "filled":
        return f"✅ **自動版成交** {base}\n成交 {tw(o['fill_ms'])}"
    if stage == "closed":
        icon = "🎯" if o.get("exit_why") == "停利" else "🛑"
        return f"{icon} **自動版結束（{o['exit_why']}）** {base}\n出場 {tw(o['exit_ms'])}，出場價 {o['exit_px']:,.1f}"
    return f"⏹ **自動版取消** {base}\n原因：{o.get('exit_why')}（{tw(o['exit_ms'])}）"


def post_image(url, text, png, filename="chart.png"):
    """用 webhook 上傳圖片（multipart）。"""
    b = uuid.uuid4().hex
    part = lambda name, extra, data: (f"--{b}\r\nContent-Disposition: form-data; name=\"{name}\"{extra}\r\n\r\n").encode() + data + b"\r\n"
    body = (part("payload_json", "", json.dumps({"content": text[:1900]}, ensure_ascii=False).encode("utf-8"))
            + (f"--{b}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{filename}\"\r\nContent-Type: image/png\r\n\r\n").encode()
            + png + b"\r\n" + f"--{b}--\r\n".encode())
    req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={b}", "User-Agent": "practice-auto"})
    return urllib.request.urlopen(req, timeout=40).status


def webhook_url(here):
    p = os.path.join(here, "discord_webhook.txt")
    return open(p, encoding="utf-8").read().strip() if os.path.exists(p) else None
