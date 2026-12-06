"""深交所互动易问答拉取（akshare）→ 事件文件（C1）。

数据源：ak.stock_irm_cninfo(symbol=股票代码)（irm.cninfo.com.cn 公开问答）。
互动易问答不是法定披露：事件标题加"互动易问答"前缀，判断权重由规则层自行把握；
与公告同事件时按判重键（标题+公司+日期窗口）自然去重。
"""

import time
from pathlib import Path


def fetch_irm(out_dir: str | Path, companies: list[tuple], days: int = 7,
              max_per_company: int = 10) -> list[Path]:
    """拉取监控池公司近 N 天互动易问答，写成事件文件。返回文件路径列表。"""
    try:
        import akshare as ak
        import pandas as pd
    except ImportError:
        print("akshare/pandas 未安装，跳过互动易拉取")
        return []
    out_dir = Path(out_dir) / "pending"
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    cutoff = pd.Timestamp.now() - pd.Timedelta(days=days)
    for cid, name, ticker, exch, sector, listed in companies:
        if not listed or exch != "SZ":
            continue  # 互动易仅覆盖深市；沪市公司走上证 e 互动（不同接口，后续可加）
        try:
            df = ak.stock_irm_cninfo(symbol=ticker)
        except Exception as e:
            print(f"  互动易[{name}]失败: {e}")
            continue
        if df is None or df.empty:
            continue
        df["更新时间"] = pd.to_datetime(df["更新时间"], errors="coerce")
        df = df[df["更新时间"] >= cutoff].sort_values("更新时间", ascending=False)
        count = 0
        for _, r in df.iterrows():
            ans = str(r.get("回答内容") or "").strip()
            if not ans or ans == "None":
                continue  # 未回答的提问不构成事件
            qid = str(r.get("问题编号") or r.get("问题")[:20])
            date = r["更新时间"].strftime("%Y-%m-%d")
            q = " ".join(str(r.get("问题", "")).split())[:200]
            a = " ".join(ans.split())[:500]
            body = (
                f"# {name}：互动易问答（{date}）\n\n"
                f"{date}，{name}（{ticker}）在深交所互动易回复投资者提问。\n"
                f"问：{q}\n答：{a}\n"
                f"（来源：深交所互动易，非法定披露，口径以公告为准）\n"
            )
            fname = f"{date.replace('-', '')}-irm-{qid}.md"
            path = out_dir / fname
            done_path = out_dir.parent / "done" / fname
            if path.exists() or done_path.exists():
                continue
            path.write_text(body, encoding="utf-8")
            written.append(path)
            count += 1
            if count >= max_per_company:
                break
        time.sleep(0.4)
    return written
