"""Self-contained SVG graph rendering — no JS, no external dependencies.

Two renderers:

- ``render_main_graph`` — layered column layout of the whole ontology
  (Person | Customer/Company | Account | Transaction | Address/Device),
  with suspicious accounts and flagged transactions highlighted. Hover
  tooltips come free via SVG ``<title>``.
- ``render_path_svg`` — a horizontal chain for one hidden-link path.
"""

import html

from foundry_ontology.engine.object_store import ObjectStore

from aml.graph_analysis import Step

NODE_W, NODE_H = 150, 40
COL_X = {"Person": 20, "Customer": 250, "Company": 250, "Account": 480, "Transaction": 710, "Address": 940, "Device": 940}
TYPE_STYLE = {
    "Person": ("#e8e8e8", "#666"),
    "Customer": ("#d1ecf1", "#0c5460"),
    "Company": ("#cce5ff", "#004085"),
    "Account": ("#d4edda", "#155724"),
    "Transaction": ("#ffffff", "#666"),
    "Address": ("#f5f5f5", "#666"),
    "Device": ("#f5f5f5", "#666"),
}
SUSPICIOUS_STYLE = ("#fdecea", "#b71c1c")
FLAGGED_TXN_STYLE = ("#fff3cd", "#e0a800")

_LINK_COLORS = [
    "#8884d8", "#82ca9d", "#ffc658", "#ff7f50", "#8dd1e1",
    "#a4de6c", "#d0ed57", "#83a6ed", "#8e4585", "#c0c0c0", "#ffa07a",
]


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _node_label(inst) -> tuple[str, str]:
    """(line1, line2) for a node."""
    p = inst.properties
    t = inst.object_type_id
    if t in ("Person", "Company", "Customer"):
        return inst.instance_id, str(p.get("name", ""))[:14]
    if t == "Transaction":
        return inst.instance_id, f"¥{p.get('amount', 0) / 10000:,.1f}万 {p.get('memo', '')}"
    if t == "Address":
        return inst.instance_id, str(p.get("detail", ""))[:12] + ("…" if len(str(p.get("detail", ""))) > 12 else "")
    if t == "Account":
        return inst.instance_id, "境外" if p.get("is_overseas") else ""
    return inst.instance_id, str(p.get("device_type", ""))


def render_main_graph(
    store: ObjectStore,
    suspicious_ids: set[str] | None = None,
    flagged_txn_ids: set[str] | None = None,
) -> str:
    suspicious_ids = suspicious_ids or set()
    flagged_txn_ids = flagged_txn_ids or set()

    # -- layout: stack instances per column ----------------------------------
    columns: list[tuple[str, ...]] = [("Person",), ("Customer", "Company"), ("Account",), ("Transaction",), ("Address", "Device")]
    pos: dict[str, tuple[float, float]] = {}
    max_y = 0.0
    for col_types in columns:
        x = COL_X[col_types[0]]
        y = 70.0
        for t in col_types:
            for inst in sorted(store.search(t), key=lambda i: i.instance_id):
                pos[inst.instance_id] = (x, y)
                y += NODE_H + 22
            y += 26  # gap between type groups within one column
        max_y = max(max_y, y)
    width = 940 + NODE_W + 20
    height = max_y + 10

    link_types = list(store.ontology.link_types)
    color_of = {lt: _LINK_COLORS[i % len(_LINK_COLORS)] for i, lt in enumerate(link_types)}

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height:.0f}" '
        f'viewBox="0 0 {width} {height:.0f}" font-family="Microsoft YaHei, PingFang SC, sans-serif">'
    ]
    # legend
    legend = [
        ("Account", "账户"), ("_sus", "可疑账户"), ("Transaction", "交易"),
        ("_flag", "被标记交易"), ("Company", "企业"), ("Person", "自然人"),
        ("Address", "地址/设备"),
    ]
    lx = 20
    parts.append('<g font-size="11">')
    for key, label in legend:
        if key == "_sus":
            fill, stroke = SUSPICIOUS_STYLE
        elif key == "_flag":
            fill, stroke = FLAGGED_TXN_STYLE
        elif key == "Address":
            fill, stroke = TYPE_STYLE["Address"]
        else:
            fill, stroke = TYPE_STYLE.get(key, ("#fff", "#999"))
        parts.append(f'<rect x="{lx}" y="12" width="12" height="12" rx="2" fill="{fill}" stroke="{stroke}"/>')
        parts.append(f'<text x="{lx + 16}" y="22">{_e(label)}</text>')
        lx += 16 + len(label) * 12 + 18
    parts.append("</g>")

    # -- edges (under nodes) --------------------------------------------------
    parts.append('<g fill="none" stroke-width="1.2" opacity="0.55">')
    for inst in store.get_all_instances():
        if inst.instance_id not in pos:
            continue
        x1, y1 = pos[inst.instance_id]
        for link_type, targets in inst.links.items():
            for tgt in targets:
                if tgt not in pos:
                    continue
                x2, y2 = pos[tgt]
                color = color_of[link_type]
                c1x, c1y = x1 + NODE_W / 2, y1 + NODE_H / 2
                c2x, c2y = x2 + NODE_W / 2, y2 + NODE_H / 2
                lt = store.ontology.link_types.get(link_type)
                tip = f"{lt.display_name if lt else link_type}: {inst.instance_id} → {tgt}"
                if abs(x1 - x2) < 1:  # same column — bulge left
                    parts.append(
                        f'<path d="M {c1x} {c1y} Q {c1x - 70} {(c1y + c2y) / 2} {c2x} {c2y}" stroke="{color}">'
                        f"<title>{_e(tip)}</title></path>"
                    )
                else:
                    parts.append(
                        f'<line x1="{c1x}" y1="{c1y}" x2="{c2x}" y2="{c2y}" stroke="{color}">'
                        f"<title>{_e(tip)}</title></line>"
                    )
    parts.append("</g>")

    # -- nodes ----------------------------------------------------------------
    for inst in store.get_all_instances():
        if inst.instance_id not in pos:
            continue
        x, y = pos[inst.instance_id]
        t = inst.object_type_id
        if t == "Account" and inst.instance_id in suspicious_ids:
            fill, stroke = SUSPICIOUS_STYLE
        elif t == "Transaction" and inst.instance_id in flagged_txn_ids:
            fill, stroke = FLAGGED_TXN_STYLE
        else:
            fill, stroke = TYPE_STYLE.get(t, ("#ffffff", "#999999"))
        l1, l2 = _node_label(inst)
        parts.append(f'<g><title>{_e(t)}: {l1} {l2}</title>')
        parts.append(
            f'<rect x="{x}" y="{y}" width="{NODE_W}" height="{NODE_H}" rx="8" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>'
        )
        parts.append(f'<text x="{x + 8}" y="{y + 16}" font-size="11" font-weight="bold">{_e(l1)}</text>')
        if l2:
            parts.append(f'<text x="{x + 8}" y="{y + 31}" font-size="10" fill="#555">{_e(l2)}</text>')
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)


def render_path_svg(store: ObjectStore, path: list[Step]) -> str:
    """Horizontal chain visualization of one hidden-link path."""
    if not path:
        return ""
    node_ids = [path[0][0]] + [step[2] for step in path]
    n = len(node_ids)
    gap = 190
    width = 20 + n * gap
    height = 90
    cy = 46
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Microsoft YaHei, PingFang SC, sans-serif">',
        '<defs><marker id="ah" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">'
        '<path d="M0,0 L7,3 L0,6 z" fill="#888"/></marker></defs>',
    ]
    xs = [20 + i * gap for i in range(n)]
    # edges
    for i, (prev, link_type, node) in enumerate(path):
        x1, x2 = xs[i] + NODE_W, xs[i + 1]
        lt = store.ontology.link_types.get(link_type)
        label = lt.display_name if lt else link_type
        src_obj = store.get(prev)
        forward = src_obj is not None and node in src_obj.links.get(link_type, [])
        if forward:
            parts.append(
                f'<line x1="{x1}" y1="{cy}" x2="{x2}" y2="{cy}" stroke="#888" stroke-width="1.5" marker-end="url(#ah)"/>'
            )
        else:
            parts.append(
                f'<line x1="{x2}" y1="{cy}" x2="{x1}" y2="{cy}" stroke="#888" stroke-width="1.5" marker-end="url(#ah)"/>'
            )
        parts.append(
            f'<text x="{(x1 + x2) / 2}" y="{cy - 8}" font-size="10" fill="#666" text-anchor="middle">{_e(label)}</text>'
        )
    # nodes
    for i, nid in enumerate(node_ids):
        inst = store.get(nid)
        t = inst.object_type_id if inst else ""
        fill, stroke = TYPE_STYLE.get(t, ("#fff", "#999"))
        l1, l2 = _node_label(inst) if inst else (nid, "")
        parts.append(
            f'<g><title>{_e(t)}: {l1} {l2}</title>'
            f'<rect x="{xs[i]}" y="{cy - NODE_H / 2}" width="{NODE_W}" height="{NODE_H}" rx="8" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.5"/>'
            f'<text x="{xs[i] + 8}" y="{cy - 4}" font-size="11" font-weight="bold">{_e(l1)}</text>'
        )
        if l2:
            parts.append(f'<text x="{xs[i] + 8}" y="{cy + 11}" font-size="10" fill="#555">{_e(l2)}</text>')
        parts.append("</g>")
    parts.append("</svg>")
    return "".join(parts)
