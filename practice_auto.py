# -*- coding: utf-8 -*-
"""practice_auto.py — 規則 v1 的「全自動」版本（BTC，虛擬資金）。
用途：不需要人盯盤，每小時照 PRACTICE.md 的 v1 規則算一次、符合就掛單，累積 40 筆前瞻樣本，驗證「規則本身」好不好。
跟手動練習（practice.py / practice_web.py）完全分開：狀態檔是 practice_auto_state.json，兩邊不互相影響。
規則與成交/成本假設直接沿用 practice.py（v1 鎖定，不得改；要改就開 v2 重算）。
用法：python practice_auto.py          每小時由排程呼叫一次（可手動跑，重複跑不會重複掛單）
      python practice_auto.py status   看進度（滿 40 筆前不顯示績效）
      python practice_auto.py v2 [status]   v2 平行版：多一條「停損距離 < 1×ATR14(1H) 不下單」，帳本分開（PRACTICE.md）"""
import os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
VER = "v2" if "v2" in sys.argv[1:] else "v1"
SUFFIX = "" if VER == "v1" else "_" + VER
os.environ["PRACTICE_STATE"] = os.path.join(HERE, "practice_auto%s_state.json" % SUFFIX)   # 必須在 import practice 之前
sys.path.insert(0, HERE)
import practice as P
from duel import MIN, now_ms, tw

LOCK = os.path.join(HERE, "practice_auto%s.lock" % SUFFIX)
REASON = "自動：規則 %s 算出的價位" % VER
V2_MIN_ATR = 1.0      # v2 唯一差異：停損距離至少 1×ATR14(1H)；2026/12/23 登記，不得改


def take_lock():
    """簡單的單一執行鎖：鎖檔 10 分鐘內建立過就視為另一個程序還在跑。"""
    if os.path.exists(LOCK) and time.time() - os.path.getmtime(LOCK) < 600:
        return False
    open(LOCK, "w").write(str(os.getpid()))
    return True


def make_order(st, t, a):
    o = dict(id=st["next_id"], version=VER, side=a["side"], entry=round(a["entry"], 2),
             sl=round(a["sl"], 2), tp=round(a["tp"], 2), reason=REASON, status="PENDING",
             created_ms=t, last_ms=(t // MIN) * MIN, fill_ms=None, qty=None, control=None,
             exit_ms=None, exit_px=None, exit_why=None, pnl=None, auto=True,
             entry_pivot_ms=a.get("entry_pivot_ms"), stop_pivot=a.get("stop_pivot"),
             stop_pivot_ms=a.get("stop_pivot_ms"), atr=a.get("atr"), posted=[])
    st["next_id"] += 1
    st["orders"].append(o)
    return o


def run():
    st = P.load()
    P.settle(st)
    st.setdefault("auto_ticks", {})
    live = any(o["status"] in ("PENDING", "OPEN") for o in st["orders"])
    if live:
        st["auto_ticks"]["有單在身上，不掛新單"] = st["auto_ticks"].get("有單在身上，不掛新單", 0) + 1
        msg = "已有掛單或持倉，不掛新單"
    else:
        t, a = P.live_answer()
        if VER == "v2" and a["side"] and abs(a["entry"] - a["sl"]) < V2_MIN_ATR * a["atr"]:
            a = dict(side=None, why="v2：停損距離小於 1×ATR，跳過")
        if a["side"] is None:
            key = "停損距離不在 0.6%～3%" if a["why"].startswith("停損距離") else a["why"]
            st["auto_ticks"][key] = st["auto_ticks"].get(key, 0) + 1
            msg = "規則答案：不下單（%s）" % a["why"]
        else:
            o = make_order(st, t, a)
            st["auto_ticks"]["掛單"] = st["auto_ticks"].get("掛單", 0) + 1
            msg = "掛單 #%d %s 進場 %.1f 停損 %.1f 停利 %.1f（停損距離 %.2f%%）" % (
                o["id"], P.SIDE_TW[o["side"]], o["entry"], o["sl"], o["tp"], a["dist_pct"] * 100)
    st["version"] = VER
    P.save(st)
    print("%s [%s] %s" % (tw(now_ms()), VER, msg))
    announce(st)


def announce(st):
    """把還沒發過的事件（掛單／成交／結束或取消）畫成圖發到 Discord。發圖失敗不影響交易紀錄，下個小時會再試。"""
    here = os.path.dirname(os.path.abspath(__file__))
    todo = []
    for o in st["orders"]:
        posted = o.setdefault("posted", [])
        need = ["placed"] + (["filled"] if o.get("fill_ms") else []) + \
               (["closed"] if o["status"] == "CLOSED" else ["cancelled"] if o["status"] == "CANCELLED" else [])
        todo += [(o, s) for s in need if s not in posted]
    if not todo:
        return
    import practice_chart as C
    url = C.webhook_url(here)
    if not url:
        print("沒有 discord_webhook.txt，略過發圖")
        return
    for o, s in todo:
        try:
            C.post_image(url, C.caption(o, s), C.render(o, s, now_ms()), "auto%s%d_%s.png" % (SUFFIX, o["id"], s))
            o["posted"].append(s)
            P.save(st)
            print("已發圖 #%d %s" % (o["id"], s))
        except Exception as e:
            print("發圖失敗 #%d %s：%r" % (o["id"], s, e)[:300])
            break


def main():
    if "status" in sys.argv[1:]:
        st = P.load()
        P.settle(st)
        P.save(st)
        P.show(st)
        print("每小時檢查結果次數（只是計數，不含績效）：", st.get("auto_ticks", {}))
        return
    if not take_lock():
        print("另一個程序正在執行，略過")
        return
    try:
        run()
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
