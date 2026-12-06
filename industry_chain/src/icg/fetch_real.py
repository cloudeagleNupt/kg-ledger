"""真实公告拉取：巨潮资讯网（法定信息披露平台）全文检索 API → 事件文件。

数据源：http://www.cninfo.com.cn/new/fulltextSearch/full（公开、免鉴权）。
默认按产业链关键词检索近 N 天公告，命中信号词的存为 data/events/pending/*.md。
"""

import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from icg.seed_data import COMPANIES

SEARCH_URL = "http://www.cninfo.com.cn/new/fulltextSearch/full"


def _strip_tags(text: str) -> str:
    return re.sub(r"<[^>]+>", "", text or "")

# 产业链信号词（每个词一次检索，命中即采）
SIGNAL_KEYWORDS = ["业绩预告", "中标", "招标", "扩产", "减持", "增持", "招股说明书", "重大合同"]
# 只关心这些环节（过滤无关公告）
CHAIN_TERMS = ["光模块", "封装测试", "封测", "晶圆", "服务器", "液冷", "PCB", "印制电路板",
               "存储", "半导体设备", "硅片", "算力", "英伟达", "AI芯片", "数据中心"]
# 公告标题里的噪声（过滤）
NOISE_TERMS = ["摘要", "提示性公告", "更正", "补充", "取消", "延期", "停牌", "复牌", "问询函", "监管函"]

# 业绩类公告正文补抓：业绩预告/快报 PDF 通常 1–3 页，含净利/营收幅度——
# 没有这些数字，R1/R4 的方向判定会降级为中性（案例：浪潮信息 2026-10-14 业绩预告判中性）
# B1：定期报告（季报/年报）页数多，抓前 8 页（"主要会计数据"在首节）
# B3：质押/减持/增持类抓关键表格字段（质权人/用途/比例；教训：多栏表格会被切碎，
#     须压平空白后按关键词定位，案例：示例新材 2026-10-16 质押公告用途字段）
_ENRICH_PROFILES = [
    (["业绩预告", "业绩快报"], 3,
     ("净利润", "营业收入", "增长", "下降", "亏损", "盈利")),
    (["三季度报告", "一季度报告", "年度报告", "半年度报告"], 8,
     ("净利润", "营业收入", "增长", "下降", "亏损", "盈利")),
    (["质押", "减持", "增持"], 3,
     ("质押", "减持", "增持", "质权人", "用途", "占其所持", "占总股本", "数量")),
]


def _enrich_with_pdf(body: str, adjunct_url: str, title: str) -> str:
    """重点类公告：拉 PDF 前几页，摘录含关键数字/字段的句子附到事件正文。失败不阻塞入库。"""
    profile = next((p for p in _ENRICH_PROFILES if any(t in title for t in p[0])), None)
    if not profile or not adjunct_url:
        return body
    _, n_pages, keywords = profile
    url = adjunct_url if adjunct_url.startswith("http") else "http://static.cninfo.com.cn/" + adjunct_url
    try:
        import io

        from pypdf import PdfReader

        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        data = urllib.request.urlopen(req, timeout=30).read()
        rd = PdfReader(io.BytesIO(data))
        txt = " ".join(" ".join((p.extract_text() or "").split()) for p in rd.pages[:n_pages])
        keep = [ln.strip() for ln in re.split(r"[。；;]", txt)
                if any(k in ln for k in keywords)][:10]
        if keep:
            body += "\n【PDF 正文摘录】\n" + "\n".join(keep) + "\n"
    except Exception:
        pass
    return body


def search(keyword: str, days: int = 7, page_size: int = 30) -> list[dict]:
    sdate = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    params = {
        "searchkey": keyword, "sdate": sdate, "edate": "",
        "isfulltext": "false", "sortName": "pubdate", "sortType": "desc", "pageNum": 1,
    }
    url = SEARCH_URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("announcements") or []


def fetch_events(out_dir: str | Path, days: int = 7, chain_only: bool = True,
                 max_per_keyword: int = 10) -> list[Path]:
    """拉取近 N 天含产业链信号的公告，写成事件文件。返回文件路径列表。"""
    out_dir = Path(out_dir) / "pending"
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    seen: set[str] = set()
    for kw in SIGNAL_KEYWORDS:
        try:
            anns = search(kw, days=days)
        except Exception as e:
            print(f"  检索[{kw}]失败: {e}")
            continue
        count = 0
        for a in anns:
            title = _strip_tags(a.get("announcementTitle", ""))
            if any(n in title for n in NOISE_TERMS):
                continue
            text_blob = title + (a.get("secName") or "")
            if chain_only and not any(t in text_blob for t in CHAIN_TERMS):
                continue
            ann_id = str(a.get("announcementId"))
            if ann_id in seen:
                continue
            seen.add(ann_id)
            ts = a.get("announcementTime")  # epoch ms
            date = datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d") if ts else ""
            sec = f"{a.get('secName', '')}（{a.get('secCode', '')}）"
            body = (
                f"# {title}\n\n{date}，{sec}发布《{title}》。\n"
                f"巨潮公告ID: {ann_id}；附件: http://static.cninfo.com.cn/{a.get('adjunctUrl','')}\n"
                f"（信号词：{kw}）\n"
            )
            body = _enrich_with_pdf(body, a.get("adjunctUrl", ""), title)
            fname = f"{date.replace('-', '')}-{ann_id}.md"
            path = out_dir / fname
            done_path = out_dir.parent / "done" / fname
            if path.exists() or done_path.exists():  # 已处理过，跳过（连续运行去重）
                continue
            path.write_text(body, encoding="utf-8")
            written.append(path)
            count += 1
            if count >= max_per_keyword:
                break
        time.sleep(0.4)  # 礼貌限速
    return written


def fetch_by_companies(out_dir: str | Path, days: int = 7, max_per_company: int = 10,
                       companies: list[tuple] | None = None) -> list[Path]:
    """按公司名逐家检索近 N 天全部公告（companies 缺省为 AI 算力链种子库）。"""
    out_dir = Path(out_dir) / "pending"
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    seen: set[str] = set()
    pool = COMPANIES if companies is None else companies
    for cid, name, ticker, exch, sector, listed in pool:
        if not listed or exch not in ("SH", "SZ"):
            continue
        try:
            anns = search(name, days=days)
        except Exception as e:
            print(f"  检索[{name}]失败: {e}")
            continue
        count = 0
        for a in anns:
            title = _strip_tags(a.get("announcementTitle", ""))
            if any(n in title for n in NOISE_TERMS):
                continue
            ann_id = str(a.get("announcementId"))
            if ann_id in seen:
                continue
            seen.add(ann_id)
            ts = a.get("announcementTime")
            date = datetime.fromtimestamp(ts / 1000).strftime("%Y-%m-%d") if ts else ""
            body = (
                f"# {title}\n\n{date}，{name}（{ticker}）发布《{title}》。\n"
                f"巨潮公告ID: {ann_id}；附件: http://static.cninfo.com.cn/{a.get('adjunctUrl','')}\n"
                f"（环节：{sector}）\n"
            )
            body = _enrich_with_pdf(body, a.get("adjunctUrl", ""), title)
            path = out_dir / f"{date.replace('-', '')}-{ann_id}.md"
            done_path = out_dir.parent / "done" / path.name
            if path.exists() or done_path.exists():  # 已处理过，跳过（连续运行去重）
                continue
            path.write_text(body, encoding="utf-8")
            written.append(path)
            count += 1
            if count >= max_per_company:
                break
        time.sleep(0.4)
    return written
