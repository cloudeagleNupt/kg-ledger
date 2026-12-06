"""方法一·静态逻辑与冗余检测（非 TLA）：报告输出到 formal/static_report.txt。"""
import ast, json, re, hashlib, sys
from pathlib import Path

report = []

# --- 1. 未使用 import 扫描（AST） ---
seen = set()
for root, glob in (("src/aml", "rglob"), ("industry_chain/src", "rglob"), ("industry_chain", "glob")):
    files = (Path(root).rglob("*.py") if glob == "rglob" else Path(root).glob("*.py"))
    for p in files:
        if p in seen:
            continue
        seen.add(p)
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError as e:
            report.append(f"[语法错误] {p}: {e}")
            continue
        imported = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported += [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported += [a.name for a in node.names]
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        unused = sorted({i for i in imported if i not in used and i != "*"})
        if unused:
            report.append(f"[未使用import] {p}: {', '.join(unused)}")

# --- 2. 重复代码块扫描（8 行哈希） ---
dup = {}
srcs = list(Path("industry_chain/src/icg").rglob("*.py")) + list(Path("industry_chain").glob("serve_*.py"))
for p in srcs:
    lines = [l.rstrip() for l in p.read_text(encoding="utf-8").splitlines()]
    lines = [l for l in lines if l.strip() and not l.strip().startswith("#")]
    for i in range(len(lines) - 8):
        block = "\n".join(lines[i:i + 8])
        if len(block) < 120:
            continue
        h = hashlib.md5(block.encode()).hexdigest()
        dup.setdefault(h, []).append((str(p), i + 1))
dups = {h: v for h, v in dup.items() if len(v) > 1}
report.append(f"[重复代码块] {len(dups)} 组（≥8 行完全重复）")
for h, v in list(dups.items())[:10]:
    locs = ", ".join(f"{Path(x[0]).name}:{x[1]}" for x in v[:3])
    report.append(f"    {locs}{' …' if len(v) > 3 else ''}")

# --- 3. 状态机静态检查（真实 _TRANSITIONS） ---
sys.path.insert(0, "industry_chain/src")
from icg.research import MAIN_FLOW, EXCEPTIONS, _TRANSITIONS
all_states = set(MAIN_FLOW) | set(EXCEPTIONS)
bad = [(s, t) for s, ts in _TRANSITIONS.items() for t in ts if t not in all_states]
report.append(f"[状态机] 非法目标状态: {bad or '无'}")
reach, frontier = {"RECEIVED"}, ["RECEIVED"]
while frontier:
    cur = frontier.pop()
    for t in _TRANSITIONS.get(cur, ()):
        if t not in reach:
            reach.add(t)
            frontier.append(t)
dead = sorted(all_states - reach)
report.append(f"[状态机] 不可达状态（冗余/死代码）: {dead or '无'}")
terminal = [s for s in sorted(all_states) if not _TRANSITIONS.get(s)]
report.append(f"[状态机] 终态: {terminal}")
revisit = [s for s in sorted(all_states) if s in _TRANSITIONS.get(s, ())]
report.append(f"[状态机] 自迁移: {revisit or '无'}")

# --- 4. 配置键一致性（_mcfg 使用 vs DEFAULTS 注册表） ---
from icg.model_config import DEFAULTS
declared = {f"{g}.{k}" for g, grp in DEFAULTS.items() for k in grp}
used_keys = set()
for p in srcs + list(Path("industry_chain").glob("*.py")) + list(Path("src/aml").rglob("*.py")):
    txt = p.read_text(encoding="utf-8")
    used_keys |= set(re.findall(r'_mcfg\("([a-z0-9_.]+)"', txt))
    used_keys |= set(re.findall(r'cfg\("([a-z0-9_.]+)"', txt))
undeclared = sorted(used_keys - declared)
unused_decl = sorted(declared - used_keys)
report.append(f"[配置] 使用但未声明默认值的键（回退硬编码缺省）: {undeclared or '无'}")
report.append(f"[配置] 声明但未被引用的键（潜在冗余配置）: {unused_decl or '无'}")

# --- 5. 台账完整性（无重复结算日期、无重复 ID） ---
ff = json.loads(Path("industry_chain/data/flow_forecast.json").read_text(encoding="utf-8"))
issues = []
for tk, ent in (ff.items() if isinstance(ff, dict) else []):
    hist = (ent or {}).get("history") or []
    dates = [h.get("target_date") for h in hist]
    dups_td = sorted({d for d in dates if dates.count(d) > 1})
    if dups_td:
        issues.append(f"{tk}: 重复 target_date {dups_td}")
report.append(f"[台账] 重复结算日期: {issues or '无'}（共 {sum(len((e or {}).get('history') or []) for e in ff.values())} 条历史）")

# --- 6. 规律库完整性 ---
rules = json.loads(Path("industry_chain/data/patterns.json").read_text(encoding="utf-8"))
ids = [r["id"] for r in rules]
cats = {r["category"] for r in rules}
report.append(f"[规律库] {len(rules)} 条，ID 重复: {sorted({i for i in ids if ids.count(i) > 1}) or '无'}，"
              f"类别合法: {cats <= {'validated', 'structure', 'shadow', 'disproven'}}")

# --- 7. 改名残留检查（应全部为 0） ---
leftover = []
for p in list(Path("industry_chain").rglob("*.py")) + list(Path("src").rglob("*.py")) + \
            [Path("README.md"), Path("index.html")]:
    if p.is_file() and "KG-Palantir" in p.read_text(encoding="utf-8", errors="ignore"):
        leftover.append(str(p))
report.append(f"[改名残留] KG-Palantir: {leftover or '无'}")

Path("industry_chain/formal/static_report.txt").write_text("\n".join(report), encoding="utf-8")
print("\n".join(report))
