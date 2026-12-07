"""新闻舆情信号源（东财个股新闻，akshare 通道）→ 影子信号。

纪律：
- 舆情不进事件图谱、不进审计链（非证据内容会污染证据链）；只做统计信号。
- 打分为确定性关键词表（LLM 不决断原则），无自由判断。
- 以 shadow 状态登记进 experience_rules.json，影子验证达标前不影响主投票池。

产出：data/news_sentiment.json 按 ticker 存逐日情绪分；backfill 把 news_score
enrich 进 flows 记录，experience._SIGNAL_FNS['news_sentiment'] 据此投票。
"""

import json
from pathlib import Path

_POS = ("增持", "扩产", "中标", "签约", "突破", "涨价", "回购", "创新高", "预增",
        "超预期", "调研", "利好", "涨停", "投产", "订单", "获批", "增资", "跟投")
_NEG = ("减持", "质押", "诉讼", "处罚", "亏损", "预减", "下跌", "风险提示", "跌停",
        "退市", "问询", "警示", "立案", "违规", "下调", "解禁")


def score_title(title: str) -> int:
    """标题关键词打分：命中正面词 +1、负面词 -1，可叠加。"""
    score = sum(1 for w in _POS if w in title) - sum(1 for w in _NEG if w in title)
    return score


def fetch_news(ticker: str, fn=None) -> list[dict]:
    """东财个股新闻 → [{date, title, score}]（date 升序）。fn 供测试注入。"""
    if fn is None:
        import akshare as ak
        fn = ak.stock_news_em
    df = fn(stock=ticker)
    out = []
    for _, r in df.iterrows():
        title = str(r.get("新闻标题", "") or r.get("关键词", ""))
        dt = str(r.get("发布时间", "") or r.get("日期", ""))[:10]
        if title and dt:
            out.append({"date": dt, "title": title, "score": score_title(title)})
    out.sort(key=lambda x: x["date"])
    return out


def daily_sentiment(news: list[dict]) -> dict:
    """逐日聚合：{date: 当日新闻标题分数合计}。"""
    agg = {}
    for n in news:
        agg[n["date"]] = agg.get(n["date"], 0) + n["score"]
    return agg


def refresh(ticker: str, out_json: str | Path, fn=None) -> dict:
    """抓取并写入 data/news_sentiment.json（{ticker: {date: score}}）。返回该 ticker 的聚合。"""
    path = Path(out_json)
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    agg = daily_sentiment(fetch_news(ticker, fn=fn))
    data[ticker] = agg
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return agg


def enrich_flows(flows: list[dict], sentiment: dict) -> int:
    """把逐日情绪分合并进 flows 记录（news_score 字段）。返回命中天数。"""
    n = 0
    for f in flows:
        s = sentiment.get(f.get("date"))
        if s is not None:
            f["news_score"] = s
            n += 1
    return n


def vote_from_flows(flows: list[dict]) -> int:
    """影子信号：最近一天 news_score 的符号；无数据弃权。"""
    if not flows:
        return 0
    s = flows[-1].get("news_score")
    return (s > 0) - (s < 0) if isinstance(s, (int, float)) else 0
