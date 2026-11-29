# -*- coding: utf-8 -*-
"""practice_web.py — 固定規則練習的本機看盤頁。只聽 127.0.0.1，虛擬資金，不碰任何交易所帳戶。
用法: python practice_web.py [--open]   → http://127.0.0.1:8765"""
import os, sys, json, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import duel
import practice as P

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("PRACTICE_PORT") or 8765)
HOSTS = {"127.0.0.1:%d" % PORT, "localhost:%d" % PORT}
LOCK = threading.Lock()


def snapshot(st, price):
    """給頁面看的單況。刻意不回傳隨機對照、總權益與總績效(滿 40 筆前不看)。"""
    orders = []
    for o in st["orders"]:
        d = {k: o.get(k) for k in ("id", "side", "entry", "sl", "tp", "status", "reason", "created_ms",
                                   "fill_ms", "exit_ms", "exit_px", "exit_why", "pnl", "qty")}
        if o["status"] == "OPEN":
            sign = 1 if o["side"] == "long" else -1
            d["float_pnl"] = sign * (price - o["entry"]) * o["qty"] - P.FEE_SIDE * (o["entry"] + price) * o["qty"]
            d["float_r"] = sign * (price - o["entry"]) / abs(o["entry"] - o["sl"])
        if o["status"] == "PENDING":
            d["expires_ms"] = o["created_ms"] + P.TTL_MS
        orders.append(d)
    done = sum(1 for o in st["orders"] if o.get("fill_ms") and o["status"] == "CLOSED")
    return dict(price=price, now_ms=P.now_ms(), orders=orders, done=done, target=P.TARGET_N,
                checks=len(st["attempts"]), correct=sum(not a["wrong"] for a in st["attempts"]))


def describe_answer(a):
    if a["side"] is None:
        return "規則答案：不下單（%s）" % a["why"]
    return "規則答案：%s｜進場 %.1f（15M 轉折 %s）｜停損 %.1f（1H 轉折 %.1f，%s）｜停利 %.1f｜停損距離 %.2f%%" % (
        P.SIDE_TW[a["side"]], a["entry"], P.tw(a["entry_pivot_ms"]), a["sl"], a["stop_pivot"],
        P.tw(a["stop_pivot_ms"]), a["tp"], a["dist_pct"] * 100)


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"          # Windows 開著重用會讓同一個埠被啟動兩次


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") not in HOSTS:
            return self.send(403, dict(error="forbidden"))
        u = urlparse(self.path)
        try:
            if u.path == "/":
                with open(os.path.join(HERE, "practice_web.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if u.path == "/api/klines":
                tf = parse_qs(u.query).get("tf", ["1h"])[0]
                if tf not in ("1h", "15m"):
                    return self.send(400, dict(error="tf"))
                return self.send(200, duel.klines(P.SYM, tf, limit=600))
            if u.path == "/api/status":
                with LOCK:
                    st = P.load(); P.settle(st); P.save(st)
                    return self.send(200, snapshot(st, duel.last_price(P.SYM)))
            self.send(404, dict(error="not found"))
        except Exception as e:
            self.send(500, dict(error="讀取失敗：%s" % e))

    def do_POST(self):
        # 只接受本頁送出的 JSON，避免其他網站偷偷對本機下單
        origin = self.headers.get("Origin")
        if (self.headers.get("Host") not in HOSTS or (origin and urlparse(origin).netloc not in HOSTS)
                or not (self.headers.get("Content-Type") or "").startswith("application/json")):
            return self.send(403, dict(error="forbidden"))
        if self.path != "/api/submit":
            return self.send(404, dict(error="not found"))
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(min(n, 10000)).decode("utf-8"))
            side = req.get("side")
            if side not in ("long", "short", None):
                raise ValueError("方向不正確")
            reason = str(req.get("reason") or "").strip()[:500]
            if not reason:
                raise ValueError("請寫理由")
            vals = (None, None, None)
            if side:
                try:
                    vals = tuple(float(req[k]) for k in ("entry", "sl", "tp"))
                except (KeyError, TypeError, ValueError):
                    raise ValueError("進場、停損、停利都要填數字")
            with LOCK:
                st = P.load(); P.settle(st)
                r = P.submit(st, side, vals, reason)
                P.save(st)
            self.send(200, dict(wrong=r["wrong"], answer=describe_answer(r["answer"]), placed=bool(r["order"])))
        except ValueError as e:
            self.send(400, dict(error=str(e)))
        except Exception as e:
            self.send(500, dict(error="送出失敗：%s" % e))


if __name__ == "__main__":
    url = "http://127.0.0.1:%d" % PORT
    try:
        srv = Server(("127.0.0.1", PORT), Handler)
    except OSError as e:
        if "--open" in sys.argv:                    # 多半是已經開著 → 直接開網頁
            webbrowser.open(url)
        sys.exit("啟動失敗(可能已經開著)：%s" % e)
    print("練習看盤頁：%s（關掉這個視窗就停止）" % url, flush=True)
    if "--open" in sys.argv:
        webbrowser.open(url)
    srv.serve_forever()
