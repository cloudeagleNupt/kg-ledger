"""分时放量尖峰告警（③ 盘中异动检测）：交易时段每 5 分钟由看门狗调用。

判定（可复算，无臆造）：
- 量能尖峰：最近 5 分钟成交额增量 ≥ 当日累计成交额的 20%（且当日成交 ≥ 2 亿）；
- 急动：最近 30 分钟涨跌幅 ≥ 2.5%。
每标的每日最多告警 1 次（data/spike_state.json 判重）。
"""

import json
import sys
from datetime import datetime
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_ROOT / "src"))

from icg.anchor_data import ANCHOR_COMPANIES
from icg.alerts import emit_alert
from icg.intraday import get_intraday

STATE = PKG_ROOT / "data" / "spike_state.json"


def _load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    codes = [(t, ("sh" if e == "SH" else "sz") + t)
             for _, _, t, e, _, listed in ANCHOR_COMPANIES if listed and t]
    state = _load_state()
    today = datetime.now().strftime("%Y-%m-%d")
    changed = False
    hits = []
    for ticker, sym in codes:
        if state.get(ticker) == today:
            continue
        rt = get_intraday(PKG_ROOT, codes, minute_for=ticker).get(ticker, {})
        pts = (rt.get("minute") or {}).get("points") or []
        if len(pts) < 35:
            continue
        day_amt = pts[-1][3]            # 累计成交额（元）
        block5 = pts[-1][3] - pts[-6][3]  # 近 5 分钟增量
        spike_amt = day_amt >= 2e8 and block5 >= day_amt * 0.2
        p_now, p_30 = pts[-1][1], pts[-31][1]
        spike_move = p_30 and abs(p_now / p_30 - 1) >= 0.025
        if spike_amt or spike_move:
            name = dict((c[2], c[1]) for c in ANCHOR_COMPANIES).get(ticker, ticker)
            reason = ("量能尖峰（近5分钟占比 {:.0%}）".format(block5 / day_amt)
                      if spike_amt else f"急动（30 分钟 {p_now / p_30 - 1:+.1%}）")
            hits.append((ticker, name, reason, p_now))
            state[ticker] = today
            changed = True
    for ticker, name, reason, price in hits:
        emit_alert("intraday_spike",
                   f"{name}（{ticker}）盘中异动：{reason}",
                   f"现价 {price} · {datetime.now():%H:%M} · 判据可复算（分时点序列）")
    if changed:
        STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    print(f"尖峰检测：命中 {len(hits)} 只")


if __name__ == "__main__":
    main()
