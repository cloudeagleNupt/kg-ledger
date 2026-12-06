"""估值快照（腾讯行情 + 定期报告股东户数）→ valuation.json。

供审核台"股价预期影响"块做估值×方向×筹码的确定性推理：
- PE(TTM)/PB/总市值/换手率：qt.gtimg.cn 实时行情（东财接口本机被封，腾讯通道可达）；
- 股东户数：本地定期报告正文（报告期末普通股股东总数），季度更新，取最近两期算环比。

每日晨跑由 run_morning / run_anchor 末尾调用刷新；渲染层只读 JSON，不在页面请求时联网。
"""

import json
import re
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from icg.model_config import cfg as _mcfg
from icg.seed_data import COMPANIES

_TENCENT_URL = "https://qt.gtimg.cn/q={syms}"
_UA = {"User-Agent": "Mozilla/5.0 (KG-Ledger research)"}

_RE_QUOTE = re.compile(r'v_\w+="([^"]*)"')
_RE_TICKER = re.compile(r"（(\d{6})）")
_RE_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")
# PDF 提取常在字符间插入空格（表格切碎），先压平全部空白再匹配；兼容简/繁体
# （案例：三环集团 A+H 季报为繁体"報告期末普通股股東總數 114,790"，pypdf 乱码需 pdfminer 兜底）
_RE_HOLDER = re.compile(
    r"(?:报告期末普通股股东总数|報告期末普通股股東總數)[（(]?[户戶人名]?[）)]?([0-9,]+)")
_RE_ADJUNCT = re.compile(r"附件[:：]\s*(https?://[^\s]+\.PDF)", re.I)
_REPORT_WORDS = ("季度报告", "半年度报告", "年度报告")


def _find_holder(text: str) -> int | None:
    flat = re.sub(r"\s+", "", text)
    m = _RE_HOLDER.search(flat)
    return int(m.group(1).replace(",", "")) if m else None


def _parse_pdf(url: str, parse_fn, max_pages: int = 25):
    """回源 PDF：pypdf 提取→parse_fn；未命中→pdfminer 兜底→parse_fn（自定义 CID 字体案例）。

    返回 (结果或 None, ok)：ok=False 表示下载/解析失败——调用方不得缓存失败结果，
    否则一次网络抖动会永久阻断该文件的深扫。"""
    try:
        import io

        from pypdf import PdfReader

        req = urllib.request.Request(url, headers=_UA)
        data = urllib.request.urlopen(req, timeout=30).read()
        rd = PdfReader(io.BytesIO(data))
        txt = " ".join(" ".join((p.extract_text() or "").split()) for p in rd.pages[:max_pages])
        r = parse_fn(txt)
        if r is not None:
            return r, True
    except Exception:
        return None, False
    try:
        import io

        from pdfminer.high_level import extract_text

        return parse_fn(extract_text(io.BytesIO(data), maxpages=max_pages)), True
    except Exception:
        return None, True


def _holder_from_pdf(url: str, max_pages: int = 25) -> tuple[int | None, bool]:
    """回源 PDF 深扫股东户数（前 N 页，季报股东信息通常在第 4–6 页）。ok 语义同 _parse_pdf。"""
    return _parse_pdf(url, _find_holder, max_pages)


def parse_tencent_quote(body: str) -> dict:
    """解析腾讯行情 ~ 分隔串（0 基字段：3 现价 / 30 时间 / 38 换手 / 39 PE(TTM) /
    44 流通市值亿 / 45 总市值亿 / 46 PB）。字段缺失给 None，不抛错。"""
    f = body.split("~")

    def num(i):
        try:
            s = f[i].strip()
            return float(s) if s else None
        except (IndexError, ValueError):
            return None

    return {
        "name": f[1] if len(f) > 1 else "",
        "price": num(3),
        "turnover_pct": num(38),
        "pe_ttm": num(39),
        "float_mv_yi": num(44),
        "total_mv_yi": num(45),
        "pb": num(46),
        "quote_time": f[30] if len(f) > 30 else "",
    }


def fetch_quotes(companies: list[tuple] | None = None, batch: int = 20, sleep: float = 0.3) -> dict:
    """批量拉取上市标的腾讯行情快照，返回 {ticker: 指标dict}。失败标的跳过。"""
    pool = COMPANIES if companies is None else companies
    symbols = []  # (ticker, 腾讯symbol)
    for cid, name, ticker, exch, sector, listed in pool:
        if listed and ticker and exch in ("SH", "SZ"):
            symbols.append((ticker, ("sh" if exch == "SH" else "sz") + ticker))
    out = {}
    for i in range(0, len(symbols), batch):
        chunk = symbols[i:i + batch]
        url = _TENCENT_URL.format(syms=",".join(s for _, s in chunk))
        try:
            req = urllib.request.Request(url, headers=_UA)
            raw = urllib.request.urlopen(req, timeout=10).read()
            text = raw.decode("gbk", errors="replace")
            for m in _RE_QUOTE.finditer(text):
                q = parse_tencent_quote(m.group(1))
                # 解析结果与股票对齐：名称或代码必有一个能对上；按代码字段更稳
                code = m.group(1).split("~")[2] if len(m.group(1).split("~")) > 2 else ""
                if code:
                    out[code] = q
        except Exception as e:
            print(f"  估值快照批次失败（{chunk[0][0]} 起 {len(chunk)} 只）: {e}")
        time.sleep(sleep)
    return out


def extract_holder_nums(events_dirs: list[Path], deep: bool = False,
                        cache_json: Path | None = None, deep_max: int = 3) -> dict:
    """从本地定期报告正文提取股东户数：{ticker: [(date, 户数), ...] 按日期升序}。

    deep=True 时，对本地摘录不含股东信息的定期报告回源 PDF 深扫前 12 页；
    结果按文件缓存在 cache_json（含失败记录），每文件只扫一次，避免每日重复下载；
    deep_max 限制单次运行的回源下载数。
    """
    cache: dict = {}
    if cache_json and Path(cache_json).is_file():
        try:
            cache = json.loads(Path(cache_json).read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cache = {}
    found: dict[tuple[str, str], int] = {}
    downloads, changed = 0, False
    for d in events_dirs:
        for md in list(Path(d).glob("*.md")) + list((Path(d) / "done").glob("*.md")):
            key = str(md)
            if key in cache:
                rec = cache[key]
                if rec.get("num"):
                    found[(rec["ticker"], rec["date"])] = rec["num"]
                continue
            try:
                text = md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            head = text[:400]
            if not any(w in head.splitlines()[0] for w in _REPORT_WORDS):
                continue
            tm = _RE_TICKER.search(head)
            dm = _RE_DATE.search(head)
            if not (tm and dm):
                continue
            num = _find_holder(text)
            deep_failed = False
            if num is None and deep and downloads < deep_max:
                am = _RE_ADJUNCT.search(head) or _RE_ADJUNCT.search(text[:1500])
                if am:
                    num, ok = _holder_from_pdf(am.group(1))
                    downloads += 1
                    deep_failed = not ok
            if not deep_failed:
                # 预算耗尽未尝试/下载失败的不入缓存（留待下次重试）；
                # 真正深扫过但没找到的才缓存 None（该文件确实无此字段）
                cache[key] = {"ticker": tm.group(1), "date": dm.group(1), "num": num}
                changed = True
            if num:
                found[(tm.group(1), dm.group(1))] = num
    if changed and cache_json:
        try:
            Path(cache_json).write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    by_ticker: dict[str, list[tuple[str, int]]] = {}
    for (ticker, date), num in found.items():
        by_ticker.setdefault(ticker, []).append((date, num))
    return {t: sorted(v) for t, v in by_ticker.items()}


def fetch_valuation(out_json: str | Path, companies: list[tuple] | None = None,
                    events_dirs: list[Path] | None = None) -> dict:
    """行情快照 + 股东户数 + 控股股东/北向持股，合并写 valuation.json（两条流水线互不覆盖）。"""
    quotes = fetch_quotes(companies)
    holders = (extract_holder_nums(events_dirs, deep=True, deep_max=6,
                                   cache_json=Path(out_json).parent / "holder_cache.json")
               if events_dirs else {})
    tops = (extract_top_holders(events_dirs, deep=True, deep_max=10,
                                cache_json=Path(out_json).parent / "top_holder_cache.json")
            if events_dirs else {})
    out_json = Path(out_json)
    data = {"_fetched_at": "", "tickers": {}}
    if out_json.is_file():
        try:
            data = json.loads(out_json.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    tickers = data.setdefault("tickers", {})
    today = datetime.now().strftime("%Y-%m-%d")
    for code, q in quotes.items():
        entry = tickers.get(code, {})
        entry.update(q)
        # PE 每日快照：攒历史分位用（约 120 个交易日报送窗口，先进先出）
        if isinstance(q.get("pe_ttm"), (int, float)):
            hist = entry.setdefault("pe_history", {})
            hist[today] = round(q["pe_ttm"], 2)
            if len(hist) > 120:
                for old in sorted(hist)[:-120]:
                    del hist[old]
        hs = holders.get(code, [])
        tp = tops.get(code)
        if tp:
            entry["top_holder_date"] = tp["date"]
            entry["top_name"] = tp.get("top_name")
            entry["top_pct"] = tp.get("top_pct")
            if tp.get("pledge_pct") is not None:
                entry["top_pledge_pct"] = tp["pledge_pct"]
            if tp.get("hkcc_pct") is not None:
                entry["hkcc_pct"] = tp["hkcc_pct"]
        if hs:
            entry["holder_date"], entry["holder_num"] = hs[-1]
            if len(hs) >= 2:
                entry["holder_prev_date"], entry["holder_prev_num"] = hs[-2]
            else:
                entry.pop("holder_prev_date", None)
                entry.pop("holder_prev_num", None)
        tickers[code] = entry
    # 行情没拉到但本地有户数数据的标的也补户数
    for code, hs in holders.items():
        if code not in tickers and hs:
            tickers[code] = {"holder_date": hs[-1][0], "holder_num": hs[-1][1],
                             "holder_prev_date": hs[-2][0] if len(hs) >= 2 else None,
                             "holder_prev_num": hs[-2][1] if len(hs) >= 2 else None}
    data["_fetched_at"] = datetime.now().isoformat(timespec="seconds")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return quotes


def load_valuation(path: str | Path) -> dict:
    """渲染层读取：{ticker: 指标dict}；文件缺失/损坏返回 {}。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("tickers", {})
    except (OSError, json.JSONDecodeError):
        return {}


def valuation_reasoning(direction: str, v: dict) -> list[str]:
    """估值×方向×筹码的确定性推理（模板化、可审计；不给目标价）。

    PE 分带模型（模型配置中心 valuation.model，多选混搭）：
    - 列表首项为主模型，出完整结论行；其余为对照模型，附精简对照行，
      判带分叉时出具"多模型分叉提示"（分叉本身即信息）；
    - threshold（默认）：固定阈值法，PE ≥ 高位线 / ≥ 中高线判带；
    - percentile：历史分位法，按个股自身 PE 历史快照分位判带（≥80% 高位 / ≥50% 中高），
      样本不足（< flow.pe_hist_min_points）自动回落阈值法；
    - zscore：Z 分数均值回归法，PE 偏离自身历史均值 ≥2σ 高位 / ≥0.5σ 中高，
      附 AR(1) 均值回归半衰期估计；样本不足或零方差自动回落阈值法。
    其余维度：市值规模带（<100 亿小市值弹性 / >500 亿大市值需强催化）；
    流通盘比例（<60% 解禁压力 / ≥95% 近全流通）；
    换手率（>10% 分歧大 / <2% 关注滞后）；
    户均持股市值（≥50 万机构化集中 / <10 万散户化分散）；
    股东户数环比（±5% 判筹码集中/分散）。
    """
    lines = []
    pe, pb = v.get("pe_ttm"), v.get("pb")
    pe_hi, pe_mid = _mcfg("valuation.pe_high"), _mcfg("valuation.pe_mid")
    min_pts = _mcfg("flow.pe_hist_min_points")
    # 1 PE 分带 × 方向（模型配置中心 valuation.model，多选混搭）：
    # 列表首项为主模型（出完整结论行），其余为对照模型（附精简对照行，分叉如实标注）；
    # 任一模型样本不足/不适用时该模型回落跳过，主模型不适用回落阈值法。
    models = _mcfg("valuation.model") or ["threshold"]
    if isinstance(models, str):
        models = [models]
    _BAND_CN = {"high": "高位", "mid": "中高", "low": "低位带"}
    _MODEL_CN = {"threshold": "阈值法", "percentile": "分位法", "zscore": "Z 分数法"}

    def _calc(name):
        """单模型判带 → {"band","detail","aux",...}；样本不足/缺失/零方差返回 None。"""
        if not (isinstance(pe, (int, float)) and pe > 0):
            return None
        if name == "percentile":
            pts = sorted(x for x in (v.get("pe_history") or {}).values()
                         if isinstance(x, (int, float)) and x > 0)
            if len(pts) < min_pts:
                return None
            r = sum(1 for x in pts if x <= pe) / len(pts) * 100
            return {"band": "high" if r >= 80 else ("mid" if r >= 50 else "low"),
                    "rank": r, "detail": f"处自身历史 {r:.0f}% 分位", "aux": []}
        if name == "zscore":
            hist0 = v.get("pe_history") or {}
            pts = [hist0[d] for d in sorted(hist0)
                   if isinstance(hist0[d], (int, float)) and hist0[d] > 0]
            if len(pts) < min_pts:
                return None
            mu = sum(pts) / len(pts)
            sd = (sum((x - mu) ** 2 for x in pts) / len(pts)) ** 0.5
            if sd <= 1e-9:  # 零方差无法定义偏离倍数，回落阈值法
                return None
            z = (pe - mu) / sd
            # AR(1) 均值回归估计：dev_t = φ·dev_{t-1} + ε（对历史偏离序列回归）
            devs = [x - mu for x in pts]
            den = sum(d * d for d in devs[:-1])
            phi = (sum(a * b for a, b in zip(devs, devs[1:])) / den) if den > 1e-12 else None
            halflife = None
            if phi is not None and 0 < phi < 1:
                import math
                halflife = math.log(2) / (-math.log(phi))
            aux = []
            if halflife is not None:
                aux.append(f"均值回归特征：AR(1) φ={phi:.2f}，偏离半衰期约 {halflife:.0f} 天"
                           f"（历史 {len(hist0)} 个快照估计，Z 分数法）")
            elif phi is not None and phi <= 0:
                aux.append(f"AR(1) φ={phi:.2f}≤0：偏离隔日反转，回归速度快于 1 个交易日（Z 分数法）")
            elif phi is not None:  # φ ≥ 1
                aux.append(f"AR(1) φ={phi:.2f}≥1：偏离无自发收敛特征（趋势延续型），"
                           f"Z 分数仅作位置参考，不据此押注回归（Z 分数法）")
            return {"band": "high" if z >= 2 else ("mid" if z >= 0.5 else "low"),
                    "z": z, "detail": f"偏离自身均值 {z:+.1f}σ", "aux": aux}
        # threshold：永远适用（兜底模型）
        return {"band": "high" if pe >= pe_hi else ("mid" if pe >= pe_mid else "low"),
                "detail": "", "aux": []}

    def _pe_line(name, band, data):
        """主模型完整结论行（模板与单模型时代一字不差）。"""
        d = direction if direction in ("利好", "利空") else "中性"
        if name == "zscore":
            ph = f"偏离自身均值 {data['z']:+.1f}σ"
            sfx = "（Z 分数法）"
        elif name == "percentile":
            ph = f"处自身历史 {data['rank']:.0f}% 分位"
            sfx = "（历史分位法）"
        else:
            ph, sfx = "", ""
        if name == "threshold":
            tbl = {
                ("high", "利好"): f"利好方向，但 PE(TTM) {pe:.0f} 已处高位：兑现需业绩持续超预期，证伪时回撤弹性大",
                ("high", "利空"): f"利空叠加 PE(TTM) {pe:.0f} 高位，警惕业绩与估值双杀",
                ("high", "中性"): f"方向中性，PE(TTM) {pe:.0f} 高位下波动主要由情绪与资金面驱动",
                ("mid", "利好"): f"利好方向，PE(TTM) {pe:.0f} 中高：估值不算便宜，兑现度依赖业绩持续性",
                ("mid", "利空"): f"利空方向，PE(TTM) {pe:.0f} 中高：估值有一定压缩空间",
                ("mid", "中性"): f"方向中性，PE(TTM) {pe:.0f} 中高位，等待基本面催化",
                ("low", "利好"): f"利好方向且 PE(TTM) {pe:.0f} 不高：若兑现，存在估值修复空间",
                ("low", "利空"): f"利空方向但 PE(TTM) {pe:.0f} 已低：利空或已部分计价，下行空间相对有限",
                ("low", "中性"): f"方向中性，PE(TTM) {pe:.0f} 处于低位带，安全边际相对足",
            }
        else:
            tbl = {
                ("high", "利好"): f"利好方向，但 PE(TTM) {pe:.0f} {ph}（高位）：兑现需业绩持续超预期，证伪时回撤弹性大{sfx}",
                ("high", "利空"): f"利空叠加 PE(TTM) {pe:.0f} {ph}（高位），警惕业绩与估值双杀{sfx}",
                ("high", "中性"): f"方向中性，PE(TTM) {pe:.0f} {ph}（高位），波动主要由情绪与资金面驱动{sfx}",
                ("mid", "利好"): f"利好方向，PE(TTM) {pe:.0f} {ph}（中高）：估值不算便宜，兑现度依赖业绩持续性{sfx}",
                ("mid", "利空"): f"利空方向，PE(TTM) {pe:.0f} {ph}（中高）：估值有一定压缩空间{sfx}",
                ("mid", "中性"): f"方向中性，PE(TTM) {pe:.0f} {ph}（中高），等待基本面催化{sfx}",
                ("low", "利好"): f"利好方向且 PE(TTM) {pe:.0f} 仅{ph}（低位带）：若兑现，存在估值修复空间{sfx}",
                ("low", "利空"): f"利空方向但 PE(TTM) {pe:.0f} 仅{ph}（低位带）：利空或已部分计价，下行空间相对有限{sfx}",
                ("low", "中性"): f"方向中性，PE(TTM) {pe:.0f} {ph}（低位带），安全边际相对足{sfx}",
            }
        return tbl[(band, d)]

    calcs = {}
    if pe is None:
        lines.append("PE(TTM) 缺失，估值维度暂缺")
    elif pe <= 0:
        lines.append(f"TTM 净利为负，PE 失真；以 PB {pb} 与营收趋势观察")
    else:
        calcs = {m: _calc(m) for m in models}
        main_name = models[0]
        main = calcs.get(main_name)
        if main is None:  # 主模型样本不足/不适用 → 回落阈值法（与单模型时代一致）
            main_name, main = "threshold", _calc("threshold")
        lines.append(_pe_line(main_name, main["band"], main))
        lines.extend(main["aux"])
        band_of = {main_name: main["band"]}
        forked = False
        for m in models[1:]:  # 对照模型：精简对照行 + 分叉标注
            c = calcs.get(m)
            if not c:
                continue
            band_of[m] = c["band"]
            agree = "一致" if c["band"] == main["band"] else "分叉"
            forked = forked or c["band"] != main["band"]
            lines.append(f"对照·{_MODEL_CN.get(m, m)}：{c['detail']}（{_BAND_CN[c['band']]}），"
                         f"与主模型{agree}")
            lines.extend(c["aux"])
        if forked:
            combo = " / ".join(f"{_MODEL_CN.get(m, m)}={_BAND_CN[b]}" for m, b in band_of.items())
            lines.append(f"多模型分叉提示：估值定性不一致（{combo}），以资金面对照验证为准")
    # 2 PE 历史分位（快照积累，≥pe_hist_min_points 个出具；分位法/Z 分数法判带已含分布信息，不重复）
    hist = v.get("pe_history") or {}
    if not any(calcs.get(m) for m in ("percentile", "zscore")) \
            and isinstance(pe, (int, float)) and pe > 0:
        pts = sorted(x for x in hist.values() if isinstance(x, (int, float)) and x > 0)
        if len(pts) >= min_pts:
            r2 = sum(1 for x in pts if x <= pe) / len(pts) * 100
            lines.append(f"PE 处于近 {len(pts)} 个快照日的 {r2:.0f}% 分位")
        elif pts:
            lines.append(f"PE 历史分位积累中（{len(pts)}/{min_pts} 个快照日）")
    # 3 市值规模 + 流通盘比例
    mv, fmv = v.get("total_mv_yi"), v.get("float_mv_yi")
    if mv:
        if mv < _mcfg("valuation.mcap_small_yi"):
            lines.append(f"总市值 {mv:.0f} 亿属小市值：弹性大，但波动与流动性风险同样放大")
        elif mv > _mcfg("valuation.mcap_large_yi"):
            lines.append(f"总市值 {mv:.0f} 亿大市值：趋势性行情需要更强的业绩催化")
    if mv and fmv:
        ratio = fmv / mv
        if ratio < _mcfg("valuation.float_ratio_pressure"):
            lines.append(f"流通盘仅 {ratio:.0%}，大量限售未解禁，注意后续解禁节奏")
        elif ratio >= _mcfg("valuation.float_ratio_full"):
            lines.append("接近全流通，无大额解禁压力")
    # 4 换手率
    to = v.get("turnover_pct")
    if to is not None:
        if to >= _mcfg("valuation.turnover_divergent_pct"):
            lines.append(f"换手率 {to}% 偏高，筹码分歧大，短线波动加剧")
        elif to <= _mcfg("valuation.turnover_low_pct"):
            lines.append(f"换手率 {to}% 偏低，关注度不足，信号兑现可能滞后")
    # 5 股东户数 + 户均持股市值
    hn, hp = v.get("holder_num"), v.get("holder_prev_num")
    if hn and fmv:
        per = fmv * 1e8 / hn / 1e4  # 万元/户
        if per >= _mcfg("valuation.per_capita_inst_wan"):
            lines.append(f"户均持股市值约 {per:.0f} 万元，筹码集中度高（机构化特征）")
        elif per < _mcfg("valuation.per_capita_retail_wan"):
            lines.append(f"户均持股市值约 {per:.0f} 万元，散户化、筹码分散")
    if hn and hp:
        band = _mcfg("valuation.holder_qoq_band_pct")
        chg = (hn - hp) / hp * 100
        period = v.get("holder_date", "")
        if chg <= -band:
            lines.append(f"股东户数 {hp/10000:.1f}万→{hn/10000:.1f}万（{chg:.0f}%，{period}），筹码趋于集中，偏多佐证")
        elif chg >= band:
            lines.append(f"股东户数 {hp/10000:.1f}万→{hn/10000:.1f}万（+{chg:.0f}%，{period}），筹码分散，偏空佐证")
        else:
            lines.append(f"股东户数 {hn/10000:.1f}万，较上期基本持平（{chg:+.0f}%，{period}）")
    elif hn:
        lines.append(f"股东户数 {hn/10000:.1f}万（{v.get('holder_date','')}，仅单期，无环比）")
    return lines


# ---------------------------------------------------------------------------
# 大股东资金动向：持股结构提取（前十大股东表）+ 行为分类分析（图谱事件）
# ---------------------------------------------------------------------------

_RE_TOP_ANCHOR = re.compile(r"前10名股[东東]持股情[况況]")
_NATURE = (r"境内自然人|国有法人|境外法人|境内非国有法人|其他|"
           r"境內自然人|國有法人|境內非國有法人")
_RE_NATURE = re.compile(_NATURE)
# 持股数量要求含千分位逗号（控股股东持股量级必然有），否则列式提取里
# "4.02%3.72%"这类"百分比接百分比"会被误当"比例+数量"（三环集团案例）
_RE_ROW_HEAD = re.compile(
    r"([一-龥A-Za-z（）()·—-]{2,40}?)(" + _NATURE + r")([0-9.]+)%([0-9]{1,3}(?:,[0-9]{3})+)")
# 变体列序：持股数量在持股比例之前且比例不带 %（表头"持股比例(%)"，永冠新材案例），
# 比例按两位小数截断，紧随其后的限售数不受影响
_RE_ROW_HEAD_B = re.compile(
    r"([一-龥A-Za-z（）()·—-]{2,40}?)(" + _NATURE + r")([0-9]{1,3}(?:,[0-9]{3})+)([0-9]+\.[0-9]{2})")
_RE_HKCC = re.compile(r"香港中央[结結]算有限公司境外法人([0-9.]+)%")
_HEADER_NOISE = ("股东", "持股", "比例", "数量", "状态", "情况", "名称", "性质", "限售", "冻结",
                 "股東", "數量", "狀態", "情況", "名稱", "性質", "凍結")
_NOISE_SPLIT = re.compile(
    r"股[东東]名[称稱]|股[东東]性[质質]|持股比例|持股[数數]量|股份[状狀][态態]|[质質]押|"
    r"[凍冻][结結]情[况況]|不[适適]用|有限售[条條]件|" + _NATURE)


def _clean_name(raw: str) -> str:
    """清洗股东名候选：按表头/性质词切分，取最长的干净段（列式 PDF 提取时
    首行名称常与前序表头文字粘连，如"股東名稱潮州市三江投資有限公司股東性質…"）。"""
    parts = [p for p in _NOISE_SPLIT.split(raw) if len(p) >= 2]
    return max(parts, key=len) if parts else ""


def _parse_top_holder(text: str) -> dict | None:
    """压平的定期报告文本 → 控股股东/北向持股（前十大股东表首行）。

    表结构：股东名称-性质-比例-数量-限售数-(质押 N | 不适用 0)；PDF 提取的空格已压平。
    兼容：①简/繁体；②列式提取（列内容抱团、行结构打散）——名称做噪声切分清洗、
    持股数强制千分位，否则跳过（拿不到宁可缺，不存错数据）。
    """
    flat = re.sub(r"\s+", "", text)
    am = _RE_TOP_ANCHOR.search(flat)
    if not am:
        return None
    seg = flat[am.start():am.start() + 1500]
    sm = re.search(r"股份[状狀][态態][数數]量", seg)
    rows_seg = seg[sm.end():] if sm else seg
    cands = [(m.start(), "A", m) for m in _RE_ROW_HEAD.finditer(rows_seg)]
    cands += [(m.start(), "B", m) for m in _RE_ROW_HEAD_B.finditer(rows_seg)]
    for _, kind, m in sorted(cands):
        name = _clean_name(m.group(1))
        if not name or any(w in name for w in _HEADER_NOISE):
            continue
        if kind == "A":  # 比例%在前、持股数在后（示例新材/浪潮等主流版式）
            pct, shares = float(m.group(3)), int(m.group(4).replace(",", ""))
        else:  # 持股数在前、比例（两位小数）在后（永冠新材版式）
            shares, pct = int(m.group(3).replace(",", "")), float(m.group(4))
        out = {"top_name": name, "top_pct": pct, "top_shares": shares}
        nxt = _RE_NATURE.search(rows_seg, m.end())
        row = rows_seg[m.end():nxt.start() if nxt else m.end() + 80]
        pm = re.search(r"[质質]押([0-9,]+)", row)
        if pm and out["top_shares"]:
            pledged = int(pm.group(1).replace(",", ""))
            out["top_pledged"] = pledged
            out["pledge_pct"] = round(pledged / out["top_shares"] * 100, 1)
        hm = _RE_HKCC.search(seg)
        if hm:
            out["hkcc_pct"] = float(hm.group(1))
        return out
    return None


def extract_top_holders(events_dirs: list[Path], deep: bool = False,
                        cache_json: Path | None = None, deep_max: int = 3) -> dict:
    """各标的最新一期定期报告的控股股东/北向持股：{ticker: {date, ...}}（仅最新期）。

    与 extract_holder_nums 同策略：本地正文优先，缺失回源 PDF 深扫（缓存防重复下载）。
    """
    cache: dict = {}
    if cache_json and Path(cache_json).is_file():
        try:
            cache = json.loads(Path(cache_json).read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            cache = {}
    best: dict[str, dict] = {}
    downloads, changed = 0, False
    for d in events_dirs:
        for md in list(Path(d).glob("*.md")) + list((Path(d) / "done").glob("*.md")):
            key = str(md)
            if key in cache:
                rec = cache[key]
            else:
                try:
                    text = md.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                head = text[:400]
                if not any(w in head.splitlines()[0] for w in _REPORT_WORDS):
                    continue
                tm = _RE_TICKER.search(head)
                dm = _RE_DATE.search(head)
                if not (tm and dm):
                    continue
                info = _parse_top_holder(text)
                deep_failed = False
                if info is None and deep and downloads < deep_max:
                    am = _RE_ADJUNCT.search(head) or _RE_ADJUNCT.search(text[:1500])
                    if am:
                        info, ok = _parse_pdf(am.group(1), _parse_top_holder)
                        downloads += 1
                        deep_failed = not ok
                if deep_failed:
                    continue  # 下载失败不入缓存，留待下次重试
                rec = {"ticker": tm.group(1), "date": dm.group(1), "info": info}
                cache[key] = rec
                changed = True
            if rec.get("info"):
                cur = best.get(rec["ticker"])
                if not cur or rec["date"] > cur["date"]:
                    best[rec["ticker"]] = {"date": rec["date"], **rec["info"]}
    if changed and cache_json:
        try:
            Path(cache_json).write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    return best


_HOLDER_ACTION_RULES = [
    ("解除质押", "解押", "偏多"),
    ("回购股份注销", "回购注销", "偏多"),
    ("质押", "质押", "偏空"),
    ("增持", "增持", "偏多"),
    ("减持", "减持", "偏空"),
    ("回购", "回购", "偏多"),
    ("解禁", "解禁", "偏空"),
    ("限售股", "解禁", "偏空"),
    ("上市流通", "解禁", "偏空"),
    ("激励", "股权激励", "中性"),
]


def classify_holder_action(title: str) -> tuple[str, str] | None:
    """公告标题 → (大股东行为类型, 方向)。规则按特异性排序（解除质押先于质押等）。"""
    for kw, cat, direction in _HOLDER_ACTION_RULES:
        if kw in title:
            return cat, direction
    return None


def holder_flow_summary(actions: list[tuple[str, str, str]],
                        r0_ratio5: float | None = None) -> list[str]:
    """大股东资金动向分析：actions=[(date, 类型, 方向)]（近 90 天图谱真实事件）。

    方向统计 → 综合判断（偏紧/偏暖/对冲）→ 与主力资金（5 日流入率）联动。
    """
    if not actions:
        return ["近 90 天图谱无大股东增减持/质押/回购记录"]
    neg = [a for a in actions if a[2] == "偏空"]
    pos = [a for a in actions if a[2] == "偏多"]

    def cnt_of(items) -> str:
        c: dict[str, int] = {}
        for _, cat, _ in items:
            c[cat] = c.get(cat, 0) + 1
        return "、".join(f"{k}×{v}" for k, v in sorted(c.items(), key=lambda x: -x[1])) or "无"

    neg_txt, pos_txt = cnt_of(neg), cnt_of(pos)
    neu = len(actions) - len(neg) - len(pos)
    neu_note = f"（另有中性动作 {neu} 条）" if neu else ""
    if len(neg) > len(pos):
        verdict = (f"综合判断：偏紧——偏空（{neg_txt}）＞ 偏多（{pos_txt}）{neu_note}，"
                   f"大股东资金需求与筹码供给压力上升")
    elif len(pos) > len(neg):
        verdict = (f"综合判断：偏暖——偏多（{pos_txt}）＞ 偏空（{neg_txt}）{neu_note}，"
                   f"产业资本用行动投票")
    else:
        verdict = f"综合判断：多空对冲——偏空（{neg_txt}）与偏多（{pos_txt}）相当{neu_note}"
    lines = [verdict]
    if r0_ratio5 is not None:
        if len(neg) > len(pos) and r0_ratio5 < 0:
            lines.append(f"联动：大股东偏紧 + 主力资金 5 日流入率 {r0_ratio5}%（流出带），双重压力共振")
        elif len(pos) > len(neg) and r0_ratio5 > 2:
            lines.append(f"联动：大股东偏暖 + 主力资金 5 日流入率 {r0_ratio5}%（强势流入），信号同向强化")
        else:
            lines.append(f"联动：大股东行为与主力资金方向（5 日流入率 {r0_ratio5}%）背离，"
                         f"以每日流向跟踪为准")
    return lines
