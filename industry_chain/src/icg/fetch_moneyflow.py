"""资金面数据（新浪资金流向历史）+ 技术面指标（腾讯日K）→ moneyflow.json。

口径参考 Ref/DailyReports 累积日报的三维框架（资金面 / 技术面 / 基本面），
其中资金面优先级最高——本模块提供其数据底座：

资金面：新浪 MoneyFlow.ssl_qsfx_zjlrqs（新浪通道，本机可达）逐日
  主力净流入(r0_net)/全口径净流入(netamount)/换手率/涨跌幅，翻页拉取并与存量合并去重；
  成交额由 netamount/ratioamount 反推（与 iFinD 口径的日报核对：2026-10-30 ≈ 17.65 亿）。
技术面：腾讯 ifzq 前复权日K，计算 MA5/10/20、乖离率、5/20 日均量比、RSI6、
  近 20 日高低点（支撑/压力参考）。
规律发现：flow_indicators 输出连续流向 streak、量价背离、主力流入率、
  "主力净流入日次日上涨"历史统计（样本量随每日积累增长）。

每日晨跑由 run_anchor / run_morning 末尾调用刷新；渲染层（门户 /stock）只读 JSON。
容错（连接器化数据层）：UA 重试（新浪 501 与 UA 指纹相关）+ 东财同日对照校验
  （口径不同不回填，仅符号一致性）+ degraded 显式降级标记（失败不静默）。
"""

import json
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from icg.model_config import cfg as _mcfg

_SINA_FLOW = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
              "MoneyFlow.ssl_qsfx_zjlrqs?page=1&num={num}&sort=opendate&asc=0&daima={sym}")
_TENCENT_KLINE = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                  "?param={sym},day,,,{n},qfq")
_UA = {"User-Agent": "Mozilla/5.0 (KG-Ledger research)"}
_UA_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 东方财富个股资金流（akshare 同端点，裸接口免 pandas 依赖）——仅作同日对照校验，
# 不回填时间序列：EM 为资金重分配口径（主力+中小单恒为 0），与新浪净流入口径不同
_EM_FLOW = ("https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get"
            "?lmt=1&klt=101&secid={secid}&fields1=f1,f2,f3,f7"
            "&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65"
            "&ut=b2884a393a59ad64002292a3e90d46a5")

_FLOW_KEEP = 320  # 资金流历史保留交易日数（300 天深回填 + 边距；估值/规律/状态学习都依赖深历史）


def _get(url: str, timeout: int = 15) -> bytes:
    req = urllib.request.Request(url, headers=_UA)
    return urllib.request.urlopen(req, timeout=timeout).read()


def _get_resilient(url: str, timeout: int = 15) -> bytes:
    """UA 容错重试（连接器多源第一步）：默认 UA 失败换浏览器 UA 再试一次。
    新浪偶发 501 与 UA 指纹相关（2026-12-01 实测复现，换 UA 即恢复）。"""
    try:
        return _get(url, timeout=timeout)
    except Exception:
        req = urllib.request.Request(url, headers={"User-Agent": _UA_BROWSER})
        return urllib.request.urlopen(req, timeout=timeout).read()


def fetch_flow_sina(ticker: str, exch: str, num: int = 40) -> list[dict]:
    """新浪个股资金流向历史（降序返回，本函数转升序）。字段见模块 docstring。"""
    sym = ("sh" if exch == "SH" else "sz") + ticker
    raw = _get_resilient(_SINA_FLOW.format(num=num, sym=sym))
    rows = json.loads(raw.decode("utf-8", errors="replace"))
    out = []
    for r in rows:
        try:
            net = float(r.get("netamount") or 0)          # 全口径净流入（元）
            ratio = float(r.get("ratioamount") or 0)      # 净流入率（净额/成交额）
            amount_yi = round(net / ratio / 1e8, 2) if ratio else None
            out.append({
                "date": r["opendate"],
                "close": float(r.get("trade") or 0),
                "pct": round(float(r.get("changeratio") or 0) * 100, 2),
                "turnover_pct": round(float(r.get("turnover") or 0) / 100, 2),
                "net_wan": round(net / 1e4, 1),                       # 全口径净流入（万）
                "r0_wan": round(float(r.get("r0_net") or 0) / 1e4, 1),  # 主力净流入（万）
                "amount_yi": amount_yi,
            })
        except (KeyError, ValueError, TypeError):
            continue
    out.sort(key=lambda x: x["date"])
    return out


def fetch_kline(ticker: str, exch: str, n: int = 60) -> list[list]:
    """腾讯前复权日K：[[date, open, close, high, low, volume(手)], ...] 升序。"""
    sym = ("sh" if exch == "SH" else "sz") + ticker
    raw = _get_resilient(_TENCENT_KLINE.format(sym=sym, n=n))
    data = json.loads(raw.decode("utf-8", errors="replace"))["data"][sym]
    rows = data.get("qfqday") or data.get("day") or []
    return rows


def fetch_flow_em_check(ticker: str, exch: str) -> dict | None:
    """东财主力净流入对照（同日校验用）：{date, em_main_wan, close, pct}；失败返回 None。

    注意口径差异：EM 为资金重分配口径（主力+中+小单恒为 0），数值与新浪净流入口径
    不可互换——仅比较同日两源主力流向的符号一致性，不回填时间序列。"""
    try:
        secid = ("1" if exch == "SH" else "0") + "." + ticker
        raw = _get_resilient(_EM_FLOW.format(secid=secid))
        kl = json.loads(raw.decode("utf-8", errors="replace")).get("data", {}).get("klines") or []
        if not kl:
            return None
        f = kl[-1].split(",")
        return {"date": f[0], "em_main_wan": round(float(f[1]) / 1e4, 1),
                "close": float(f[11]), "pct": float(f[12])}
    except Exception:
        return None


def _rsi(closes: list[float], period: int = 6) -> float | None:
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(-period, 0):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag, al = sum(gains) / period, sum(losses) / period
    if al == 0:
        return 100.0
    return round(100 - 100 / (1 + ag / al), 1)


def compute_technicals(klines: list[list]) -> dict:
    """日K → 技术面指标（对齐 Ref 日报口径：均线/乖离/均量比/RSI6/近20日高低点）。"""
    closes = [float(k[2]) for k in klines]
    vols = [float(k[5]) / 100 for k in klines]  # 手 → 万股
    if not closes:
        return {}
    def ma(n):
        return round(sum(closes[-n:]) / n, 2) if len(closes) >= n else None
    ma5, ma10, ma20 = ma(5), ma(10), ma(20)
    vol_ma5 = sum(vols[-5:]) / 5 if len(vols) >= 5 else None
    vol_ma20 = sum(vols[-20:]) / 20 if len(vols) >= 20 else None
    last20 = klines[-20:]
    return {
        "asof": klines[-1][0],
        "close": closes[-1],
        "ma5": ma5, "ma10": ma10, "ma20": ma20,
        "bias5_pct": round((closes[-1] - ma5) / ma5 * 100, 1) if ma5 else None,
        "vol_ma5_wan": round(vol_ma5, 0) if vol_ma5 else None,
        "vol_ma20_wan": round(vol_ma20, 0) if vol_ma20 else None,
        "vol_ratio": round(vol_ma5 / vol_ma20, 2) if vol_ma5 and vol_ma20 else None,
        "rsi6": _rsi(closes),
        "low20": min(float(k[4]) for k in last20),
        "high20": max(float(k[3]) for k in last20),
    }


def flow_indicators(flows: list[dict]) -> dict:
    """资金面规律发现（全部从真实流向历史计算，可复算）。

    streak：主力净流入同号连续天数（+ 流入 / - 流出）；
    divergence：当日价涨但主力流出（派发警报）/ 价跌但主力流入（吸筹迹象）；
    r0_ratio5：近 5 日主力净流入占成交额比例（>2% 强势流入，<-2% 持续派发）；
    nextday：历史上"主力净流入>0 → 次日上涨"的兑现统计（样本随积累增长）。
    """
    ind: dict = {"n_days": len(flows)}
    if not flows:
        return ind
    r0 = [f["r0_wan"] for f in flows]
    ind["today"] = flows[-1]
    ind["sum3_wan"] = round(sum(r0[-3:]), 1) if len(r0) >= 3 else None
    ind["sum5_wan"] = round(sum(r0[-5:]), 1) if len(r0) >= 5 else None
    streak = 0
    if r0:
        sign = 1 if r0[-1] > 0 else (-1 if r0[-1] < 0 else 0)
        for x in reversed(r0):
            if (x > 0) == (sign > 0) and x != 0:
                streak += 1
            else:
                break
        ind["streak"] = streak * (1 if sign >= 0 else -1)
    t = flows[-1]
    if t["pct"] > 0 and t["r0_wan"] < 0:
        ind["divergence"] = "价涨资出：上涨日主力净流出，警惕借反弹派发"
    elif t["pct"] < 0 and t["r0_wan"] > 0:
        ind["divergence"] = "价跌资入：下跌日主力净流入，存在吸筹迹象"
    else:
        ind["divergence"] = ""
    last5 = [f for f in flows[-5:] if f.get("amount_yi")]
    if last5:
        amt5 = sum(f["amount_yi"] for f in last5)
        r0_5 = sum(f["r0_wan"] for f in last5) / 1e4  # 万 → 亿
        ind["r0_ratio5_pct"] = round(r0_5 / amt5 * 100, 2) if amt5 else None
    pairs = [(flows[i]["r0_wan"] > 0, flows[i + 1]["pct"] > 0) for i in range(len(flows) - 1)]
    pos = [(a, b) for a, b in pairs if a]
    ind["nextday"] = {"n": len(pairs), "pos": len(pos), "hit": sum(1 for _, b in pos if b)}
    return ind


def flow_patterns(flows: list[dict]) -> dict:
    """历史资金数据规律性分析（统计口径，样本 = flows 全部历史，随每日积累增长）。

    - profile：主力净流入均值/中位数、净流入日占比、大额日（|主力|≥2000 万）计数
    - today_pctile：今日主力净流入在历史中的分位（≥80% 罕见放量流入 / ≤20% 罕见流出）
    - max_in / max_out：历史最长连续流入/流出天数
    - delta5_wan：近 5 日主力日均净流入较前 5 日的边际变化（改善/恶化）
    - key_indicators：各候选指标（主力/全口径/换手/成交额）与次日涨跌的分组命中率，
      按信息差（顺势组上涨率 - 逆势组上涨率）排序——"哪个指标真有规律"的直接证据
    """
    p: dict = {"n": len(flows)}
    if len(flows) < 5:
        return p
    r0 = [f["r0_wan"] for f in flows]
    n = len(r0)
    srt = sorted(r0)
    p["mean_wan"] = round(sum(r0) / n, 1)
    p["median_wan"] = round(srt[n // 2] if n % 2 else (srt[n // 2 - 1] + srt[n // 2]) / 2, 1)
    p["inflow_day_pct"] = round(sum(1 for x in r0 if x > 0) / n * 100, 1)
    p["big_days"] = sum(1 for x in r0 if abs(x) >= _mcfg("flow.big_day_wan"))
    p["today_pctile"] = round(sum(1 for x in r0 if x <= r0[-1]) / n * 100, 0)

    def max_streak(positive: bool) -> int:
        best = cur = 0
        for x in r0:
            if (x > 0) == positive and x != 0:
                cur += 1
                best = max(best, cur)
            else:
                cur = 0
        return best

    p["max_in"] = max_streak(True)
    p["max_out"] = max_streak(False)
    if n >= 10:
        p["delta5_wan"] = round(sum(r0[-5:]) / 5 - sum(r0[-10:-5]) / 5, 1)

    # 关键指标评估模型（模型配置中心 flow.model，多选混搭）：
    # 列表首项为主模型（结果入 key_indicators/regression），其余为对照（入 extra_models）
    models = _mcfg("flow.model") or ["lift"]
    if isinstance(models, str):
        models = [models]
    min_pairs = _mcfg("flow.min_pairs")
    results = {}
    for m in models:
        if m == "spearman":
            results[m] = _spearman_indicators(flows, min_pairs)
        elif m == "ols":
            results[m] = _ols_nextday(flows, min_pairs)
        else:
            results[m] = _lift_indicators(flows, min_pairs)
    primary = models[0]
    p["key_indicators_model"] = primary
    if primary == "ols":
        p["key_indicators"] = []
        p["regression"] = results[primary]
    else:
        p["key_indicators"] = results[primary]
    extras = {m: r for m, r in results.items() if m != primary}
    if extras:
        p["extra_models"] = extras
    return p


def _lift_indicators(flows: list[dict], min_pairs: int) -> list[dict]:
    """信息差法（默认模型）：各候选指标与次日涨跌的分组命中率，按 |信息差| 排序。

    净流入类按正负分顺势/逆势组；换手率/成交额无正负，按中位数分高低组。
    信息差 = 顺势组上涨率 - 逆势组上涨率，差值越大说明该指标越有规律可循。
    """

    def nextday_hit(key: str, median_split: bool) -> dict | None:
        pairs = []
        for i in range(len(flows) - 1):
            x = flows[i].get(key)
            if x is None:
                continue
            pairs.append((x, flows[i + 1]["pct"] > 0))
        if len(pairs) < min_pairs:
            return None
        if median_split:  # 换手率/成交额无正负：按中位数分高低组
            xs = sorted(x for x, _ in pairs)
            med = xs[len(xs) // 2]
            pos = [b for x, b in pairs if x >= med]
            neg = [b for x, b in pairs if x < med]
        else:  # 净流入类：正值组（顺势）vs 非正值组（逆势）
            pos = [b for x, b in pairs if x > 0]
            neg = [b for x, b in pairs if x <= 0]
        if not pos or not neg:
            return None
        hp, hn = sum(pos) / len(pos) * 100, sum(neg) / len(neg) * 100
        return {"n": len(pairs), "pos_n": len(pos), "hit_pos": round(hp, 0),
                "hit_neg": round(hn, 0), "lift": round(hp - hn, 1)}

    cands = []
    for key, label, mode in (("r0_wan", "主力净流入（为正）", False),
                             ("net_wan", "全口径净流入（为正）", False),
                             ("turnover_pct", "换手率（高于中位）", True),
                             ("amount_yi", "成交额（高于中位）", True)):
        r = nextday_hit(key, mode)
        if r:
            r["label"] = label
            cands.append(r)
    cands.sort(key=lambda x: -abs(x["lift"]))
    return cands


def _spearman_indicators(flows: list[dict], min_pairs: int) -> list[dict]:
    """秩相关法关键指标：各候选指标值 与 次日涨跌幅 的 Spearman 等级相关系数 ρ。

    与信息差法的差异：信息差把指标二分组（正/负、高/低）只看命中率差，
    秩相关保留数值排序信息——"流入越多次日涨越多"这类单调关系也能识别。
    ρ ∈ [-1, 1]，按 |ρ| 降序；样本 < min_pairs 的指标不出具。
    纯 Python 实现（并列取平均秩），无第三方依赖。
    """

    def ranks(xs: list[float]) -> list[float]:
        order = sorted(range(len(xs)), key=lambda i: xs[i])
        r = [0.0] * len(xs)
        i = 0
        while i < len(xs):
            j = i
            while j + 1 < len(xs) and xs[order[j + 1]] == xs[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0  # 并列组平均秩（1 基）
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    def pearson(a: list[float], b: list[float]) -> float:
        n = len(a)
        ma, mb = sum(a) / n, sum(b) / n
        num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
        da = sum((x - ma) ** 2 for x in a) ** 0.5
        db = sum((y - mb) ** 2 for y in b) ** 0.5
        return num / (da * db) if da and db else 0.0

    out = []
    for key, label in (("r0_wan", "主力净流入"), ("net_wan", "全口径净流入"),
                       ("turnover_pct", "换手率"), ("amount_yi", "成交额")):
        pairs = [(flows[i][key], flows[i + 1]["pct"])
                 for i in range(len(flows) - 1)
                 if flows[i].get(key) is not None and flows[i + 1].get("pct") is not None]
        if len(pairs) < min_pairs:
            continue
        rho = pearson(ranks([x for x, _ in pairs]), ranks([y for _, y in pairs]))
        out.append({"label": label, "rho": round(rho, 2), "n": len(pairs)})
    out.sort(key=lambda x: -abs(x["rho"]))
    return out


# --- OLS 线性回归（纯 Python：正规方程 + Gauss-Jordan 消元，k≤6 无第三方依赖） ----

def _gj_solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """解 A·x = b（Gauss-Jordan，部分主元）。奇异（主元≈0）返回 None。"""
    n = len(a)
    m = [a[i][:] + [b[i]] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-10:
            return None
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r == col:
                continue
            f = m[r][col] / m[col][col]
            for c in range(col, n + 1):
                m[r][c] -= f * m[col][c]
    return [m[i][n] / m[i][i] for i in range(n)]


def _gj_invert(a: list[list[float]]) -> list[list[float]] | None:
    """Gauss-Jordan 求逆（供 OLS 标准误）；奇异返回 None。"""
    n = len(a)
    m = [a[i][:] + [1.0 if j == i else 0.0 for j in range(n)] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-10:
            return None
        m[col], m[piv] = m[piv], m[col]
        pv = m[col][col]
        m[col] = [x / pv for x in m[col]]
        for r in range(n):
            if r == col:
                continue
            f = m[r][col]
            m[r] = [x - f * y for x, y in zip(m[r], m[col])]
    return [row[n:] for row in m]


def _ols_fit(x: list[list[float]], y: list[float]):
    """最小二乘：x 行含截距 1.0。返回 (β, R², t值列表)；奇异返回 None。"""
    k = len(x[0])
    xtx = [[sum(r[i] * r[j] for r in x) for j in range(k)] for i in range(k)]
    xty = [sum(r[i] * yy for r, yy in zip(x, y)) for i in range(k)]
    beta = _gj_solve([r[:] for r in xtx], xty[:])
    if beta is None:
        return None
    n = len(y)
    mean_y = sum(y) / n
    resid = [yy - sum(b * v for b, v in zip(beta, r)) for r, yy in zip(x, y)]
    sse = sum(e * e for e in resid)
    sst = sum((yy - mean_y) ** 2 for yy in y)
    r2 = 1.0 - sse / sst if sst > 0 else 0.0
    sigma2 = sse / max(n - k, 1)
    inv = _gj_invert(xtx)
    tvals = []
    for j in range(k):
        se = (sigma2 * inv[j][j]) ** 0.5 if inv and inv[j][j] > 0 else None
        tvals.append(round(beta[j] / se, 2) if se else None)
    return beta, r2, tvals


def _ols_nextday(flows: list[dict], min_pairs: int) -> dict | None:
    """次日涨跌幅 ~ 主力净流入(亿)+全口径(亿)+换手率(%)+成交额(亿) 的 OLS 回归。

    数学模型口径（与信息差/秩相关的根本差异：输出可复算的方程，而非分组现象）：
    - 系数 β：每单位自变量对次日涨跌幅（pp）的边际贡献；
    - 标准化 β* = β·σx/σy：剔除量纲后比较各因子相对重要性，按 |β*| 排序；
    - t 检验：|t|≥2 记为显著（大样本近似）；
    - 样本外 R²：时间序列不许洗牌——前 2/3 段训练、后 1/3 段验证，
      OOS R² ≤ 0 表示方程无样本外解释力（如实出具，不粉饰）。
    零方差特征（常数列）先剔除；样本 < max(min_pairs, 15) 不出具。
    """
    feats = [("r0_yi", "主力净流入（亿）",
              lambda f: f["r0_wan"] / 10000.0 if f.get("r0_wan") is not None else None),
             ("net_yi", "全口径净流入（亿）",
              lambda f: f["net_wan"] / 10000.0 if f.get("net_wan") is not None else None),
             ("turnover_pct", "换手率（%）", lambda f: f.get("turnover_pct")),
             ("amount_yi", "成交额（亿）", lambda f: f.get("amount_yi"))]
    rows = []
    for i in range(len(flows) - 1):
        y = flows[i + 1].get("pct")
        xs = [fn(flows[i]) for _, _, fn in feats]
        if y is None or any(v is None for v in xs):
            continue
        rows.append((xs, y))
    if len(rows) < max(min_pairs, 15):
        return None
    keep = [j for j in range(len(feats))
            if max(r[0][j] for r in rows) - min(r[0][j] for r in rows) > 1e-12]
    if not keep:
        return None
    labels = [feats[j][1] for j in keep]
    x_all = [[1.0] + [r[0][j] for j in keep] for r in rows]
    y_all = [r[1] for r in rows]
    n = len(y_all)
    cut = max(n * 2 // 3, len(keep) + 3)  # 训练段至少装得下参数
    x_tr, y_tr = x_all[:cut], y_all[:cut]
    fit = _ols_fit(x_tr, y_tr)
    if fit is None:
        return None
    beta, r2, tvals = fit
    # 标准化系数（训练段）
    sd_y = (sum((v - sum(y_tr) / len(y_tr)) ** 2 for v in y_tr) / len(y_tr)) ** 0.5
    beta_star = []
    for j in range(len(keep)):
        col = [r[j + 1] for r in x_tr]
        sd_x = (sum((v - sum(col) / len(col)) ** 2 for v in col) / len(col)) ** 0.5
        beta_star.append(round(beta[j + 1] * sd_x / sd_y, 2) if sd_y > 0 else 0.0)
    # 样本外 R²（后 1/3 段，均值基准用测试段自身均值）
    oos_r2 = None
    if n - cut >= 5:
        x_te, y_te = x_all[cut:], y_all[cut:]
        mean_te = sum(y_te) / len(y_te)
        sse_te = sum((yy - sum(b * v for b, v in zip(beta, r))) ** 2 for r, yy in zip(x_te, y_te))
        sst_te = sum((yy - mean_te) ** 2 for yy in y_te)
        oos_r2 = round(1.0 - sse_te / sst_te, 2) if sst_te > 0 else None
    features = [{"label": labels[j], "beta": round(beta[j + 1], 3),
                 "beta_star": beta_star[j], "t": tvals[j + 1]} for j in range(len(keep))]
    features.sort(key=lambda x: -abs(x["beta_star"]))
    return {"n": n, "n_train": len(y_tr), "n_test": n - len(y_tr),
            "intercept": round(beta[0], 3), "r2": round(r2, 2), "oos_r2": oos_r2,
            "features": features}


def flow_regime_change(flows: list[dict]) -> dict:
    """前后半段对比：资金规律是否漂移（频率/强度/量能/流向预测力的分段对照）。

    输出 first/second 各含：净流入日占比、日均主力净流入、日均成交额、
    流入/流出日的次日上涨率（含样本数）——用于"规律稳定性"的诚实判读。
    """
    n = len(flows)
    if n < 10:
        return {"n": n}

    def half(fs: list[dict]) -> dict:
        r0 = [f["r0_wan"] for f in fs]
        pos_days = sum(1 for x in r0 if x > 0)
        amts = [f["amount_yi"] for f in fs if f.get("amount_yi")]
        pairs = [(fs[i]["r0_wan"] > 0, fs[i + 1]["pct"] > 0) for i in range(len(fs) - 1)]
        pos_hits = [b for a, b in pairs if a]
        neg_hits = [b for a, b in pairs if not a]
        return {
            "days": len(fs),
            "inflow_pct": round(pos_days / len(fs) * 100, 0),
            "mean_wan": round(sum(r0) / len(r0), 1),
            "mean_amount_yi": round(sum(amts) / len(amts), 1) if amts else None,
            "hit_pos": round(sum(pos_hits) / len(pos_hits) * 100, 0) if pos_hits else None,
            "hit_neg": round(sum(neg_hits) / len(neg_hits) * 100, 0) if neg_hits else None,
            "n_pos": len(pos_hits), "n_neg": len(neg_hits),
        }

    mid = n // 2
    return {"n": n, "first": half(flows[:mid]), "second": half(flows[mid:])}


def regime_verdicts(rc: dict) -> list[str]:
    """前后半段对比 → 规律漂移判读（可复算）。

    识别三类变化：净流入频率迁移、量能收缩/放大、流向预测力翻转
    （前后段"流入日 vs 流出日次日上涨率"的大小关系反转 = 该规律不可依赖）。
    """
    if "first" not in rc:
        return []
    f, s = rc["first"], rc["second"]
    shift = _mcfg("flow.inflow_shift_pp")
    out = [f"净流入日占比 {f['inflow_pct']:.0f}% → {s['inflow_pct']:.0f}%"
           + ("（资金关注度系统性抬升）" if s["inflow_pct"] - f["inflow_pct"] >= shift else
              ("（关注度明显下降）" if f["inflow_pct"] - s["inflow_pct"] >= shift else "（基本持平）"))]
    if f.get("mean_amount_yi") and s.get("mean_amount_yi"):
        band = _mcfg("flow.amount_shift_pct")
        chg = (s["mean_amount_yi"] - f["mean_amount_yi"]) / f["mean_amount_yi"] * 100
        note = "，量能显著收缩" if chg <= -band else ("，量能显著放大" if chg >= band else "")
        out.append(f"日均成交额 {f['mean_amount_yi']} 亿 → {s['mean_amount_yi']} 亿（{chg:+.0f}%）{note}")
    if all(x is not None for x in (f.get("hit_pos"), f.get("hit_neg"), s.get("hit_pos"), s.get("hit_neg"))):
        flip = (f["hit_pos"] < f["hit_neg"]) != (s["hit_pos"] < s["hit_neg"])
        if flip:
            out.append(f"流向预测力翻转：前半段流入日次日涨 {f['hit_pos']:.0f}% vs 流出日 {f['hit_neg']:.0f}%；"
                       f"后半段 {s['hit_pos']:.0f}% vs {s['hit_neg']:.0f}%——符号方向不稳定，"
                       f"『跟流向买』在本标的无统计基础")
        else:
            out.append(f"流向预测力前后段方向一致（流入日次日涨 {f['hit_pos']:.0f}% → {s['hit_pos']:.0f}%），"
                       f"样本继续积累后再确认")
    return out


def update_moneyflow(json_path: str | Path, companies: list[tuple]) -> int:
    """拉取公司池的资金流历史与技术面指标，合并写 moneyflow.json。返回成功标的数。"""
    json_path = Path(json_path)
    data = {"_fetched_at": "", "tickers": {}}
    if json_path.is_file():
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    tickers = data.setdefault("tickers", {})
    ok = 0
    for cid, name, ticker, exch, sector, listed in companies:
        if not listed or not ticker or exch not in ("SH", "SZ"):
            continue
        try:
            flows = fetch_flow_sina(ticker, exch)
            if flows:
                old = {f["date"]: f for f in tickers.get(ticker, {}).get("flow", [])}
                for f in flows:
                    old[f["date"]] = f
                merged = [old[d] for d in sorted(old)][-_FLOW_KEEP:]
                entry = tickers.setdefault(ticker, {})
                entry["name"] = name
                entry["flow"] = merged
                entry.pop("degraded", None)  # 成功拉取清除降级标记
                # 双源同日对照（口径不同仅校验符号，不回填序列）
                emc = fetch_flow_em_check(ticker, exch)
                if emc:
                    chk = dict(emc)
                    last = merged[-1]
                    if emc["date"] == last["date"]:
                        chk["sina_r0_wan"] = last["r0_wan"]
                        chk["diverge"] = (emc["em_main_wan"] > 0) != (last["r0_wan"] > 0)
                    entry["em_check"] = chk
            time.sleep(0.3)
            klines = fetch_kline(ticker, exch, n=60)
            if klines:
                tickers.setdefault(ticker, {})["tech"] = compute_technicals(klines)
                tickers[ticker].setdefault("name", name)
            ok += 1
        except Exception as e:
            # 失败显式化：保留旧数据 + 降级标记（渲染层可提示"数据源不可用"而非静默陈旧）
            ent = tickers.setdefault(ticker, {})
            ent.setdefault("name", name)
            ent["degraded"] = {"at": datetime.now().isoformat(timespec="seconds"),
                               "reason": str(e)[:120]}
            print(f"  {name}({ticker}) 资金面/技术面拉取失败: {e}")
        time.sleep(0.3)
    data["_fetched_at"] = datetime.now().isoformat(timespec="seconds")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return ok


def load_moneyflow(path: str | Path) -> dict:
    """渲染层读取：{ticker: {...}}；文件缺失/损坏返回 {}。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("tickers", {})
    except (OSError, json.JSONDecodeError):
        return {}
