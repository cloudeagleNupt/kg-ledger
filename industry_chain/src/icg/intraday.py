"""盘中实时层：腾讯行情（qt.gtimg.cn）+ 分时（ifzq.gtimg.cn），TTL 文件缓存。

背景：门户各页主体读每日晨跑快照（日频、渲染不联网）；用户要求更实时——
本层是唯一允许"页面请求时联网"的例外，纪律：
- TTL（默认 60 秒）内命中直接读 data/intraday.json，过期才批量拉取；
- 拉取失败回退旧缓存并标注 stale，页面永不因实时层挂掉；
- 主力资金流为日频数据（新浪 MoneyFlow 晚间更新），本层**不提供**盘中主力拆分，
  页面对此如实标注，不用分时量价编造"主力"口径。

    from icg.intraday import get_intraday
"""

import json
import re
import time
import urllib.request
from datetime import datetime
from pathlib import Path

_QUOTE_URL = "https://qt.gtimg.cn/q={syms}"
_MINUTE_URL = ("https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={sym}")
_UA = {"User-Agent": "Mozilla/5.0 (KG-Ledger research)"}
_RE_QUOTE = re.compile(r'v_\w+="([^"]*)"')
_TTL = 60  # 秒：实时层缓存寿命（盘中页面刷新不会打爆接口）


def parse_rt_quote(body: str) -> dict:
    """解析腾讯行情 ~ 分隔串为盘中快照：{code: {...}}（0 基字段：3 现价 / 4 昨收 /
    5 今开 / 30 时间 / 31 涨跌 / 32 涨跌% / 33 最高 / 34 最低 / 36 成交量手 /
    37 成交额万 / 38 换手 / 43 振幅）。缺失给 None，不抛错。"""
    out = {}
    for m in _RE_QUOTE.finditer(body):
        f = m.group(1).split("~")

        def num(i):
            try:
                s = f[i].strip()
                return float(s) if s else None
            except (IndexError, ValueError):
                return None

        code = f[2] if len(f) > 2 else ""
        if not code:
            continue
        out[code] = {
            "name": f[1] if len(f) > 1 else "",
            "price": num(3), "prev_close": num(4), "open": num(5),
            "chg": num(31), "pct": num(32), "high": num(33), "low": num(34),
            "vol_hand": num(36), "amount_wan": num(37), "turnover_pct": num(38),
            "amplitude_pct": num(43),
            "time": f[30] if len(f) > 30 else "",
        }
    return out


def parse_minute(text: str, code: str) -> dict:
    """解析腾讯分时 JSON：{date, points: [(hhmm, price, vol手, 累计成交额元)]}。
    结构宽容：字段缺失返回空 points，不抛错。"""
    try:
        data = json.loads(text)["data"][code]["data"]
        pts = []
        for row in data.get("data", []):
            p = row.split()
            if len(p) >= 4:
                pts.append((p[0], float(p[1]), int(float(p[2])), float(p[3])))
        return {"date": data.get("date", ""), "points": pts}
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return {"date": "", "points": []}


def _get(url: str, timeout: int = 6) -> bytes:
    req = urllib.request.Request(url, headers=_UA)
    return urllib.request.urlopen(req, timeout=timeout).read()


def fetch_intraday(codes: list[tuple[str, str]], minute_for: str | None = None) -> dict:
    """批量拉取实时层：codes=[(ticker, 腾讯symbol)] → {ticker: {quote, minute}}。
    行情一次批量调用；分时只拉 minute_for 指定标的（页面当前展示的那只，
    避免缓存过期时对全部标的逐一分时请求）。单标的失败跳过。"""
    out = {}
    try:
        body = _get(_QUOTE_URL.format(syms=",".join(s for _, s in codes))).decode("gbk", errors="replace")
        quotes = parse_rt_quote(body)
    except Exception:
        quotes = {}
    for tk, q in quotes.items():
        out[tk] = {"quote": q, "minute": {"date": "", "points": []}}
    sym_of = {t: s for t, s in codes}
    if minute_for and minute_for in out:
        try:
            txt = _get(_MINUTE_URL.format(sym=sym_of[minute_for])).decode("utf-8", errors="replace")
            out[minute_for]["minute"] = parse_minute(txt, sym_of[minute_for])
        except Exception:
            pass
    return out


def get_intraday(root: Path, codes: list[tuple[str, str]], minute_for: str | None = None,
                 ttl: int = _TTL) -> dict:
    """TTL 缓存读取：{ticker: {quote, minute, fetched_at, stale}}。
    缓存新鲜直接用；过期则联网刷新并写回；刷新失败回退旧缓存（stale=True）。"""
    path = Path(root) / "data" / "intraday.json"
    cache = {}
    if path.is_file():
        try:
            cache = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cache = {}
    now = time.time()
    fresh = {t: c for t, c in ((tk, cache.get(tk)) for tk, _ in codes)
             if c and now - c.get("_ts", 0) < ttl}
    if len(fresh) == len(codes) and not (
            minute_for and now - fresh.get(minute_for, {}).get("_m_ts", 0) >= ttl):
        for c in fresh.values():
            c["stale"] = False
        return fresh
    fetched = fetch_intraday(codes, minute_for=minute_for)
    changed = False
    out = {}
    for tk, _ in codes:
        if tk in fetched:
            entry = dict(fetched[tk])
            entry["_ts"] = now
            if tk == minute_for:
                entry["_m_ts"] = now  # 分时抓取（成败均记时，避免失败时每次渲染都重试）
            else:
                entry.pop("minute", None)  # 本轮未拉分时：保留缓存中的旧分时
                if tk in cache:
                    entry["_m_ts"] = cache[tk].get("_m_ts", 0)
            entry["fetched_at"] = datetime.now().isoformat(timespec="seconds")
            entry["stale"] = False
            cache[tk] = {**cache.get(tk, {}), **entry}
            changed = True
        else:  # 拉取失败：回退旧缓存并标注
            old = cache.get(tk)
            if old:
                old = dict(old)
                old["stale"] = True
            out[tk] = old or {"quote": None, "minute": {"date": "", "points": []},
                              "stale": True}
            continue
        out[tk] = cache[tk]
    if changed:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return out
