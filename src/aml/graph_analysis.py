"""Hidden link discovery — all-shortest-paths over the ontology graph.

Inspired by AEGIS (jmfloreszazo/palantir-ghotam-like), whose killer feature is
``allShortestPaths`` between two entities in Neo4j. Here we implement the same
idea directly on the ObjectStore:

- links are traversed **undirected** (a control chain works both ways);
- paths passing through ``Transaction`` objects are excluded — direct money
  flows are already explicit evidence, the *hidden* value is in shared
  infrastructure (address/device) and control chains (person → company);
- the discovery is registered on the ontology as an ``OntologyFunction``,
  Palantir-style, so agents can call it as a first-class capability.
"""

from dataclasses import dataclass, field

from foundry_ontology.core.function import OntologyFunction
from foundry_ontology.core.ontology import Ontology
from foundry_ontology.engine.object_store import ObjectStore

# A traversal step: (from_id, link_type_id, to_id)
Step = tuple[str, str, str]


@dataclass
class HiddenLink:
    """Non-obvious connection between two entities."""

    source: str
    target: str
    paths: list[list[Step]] = field(default_factory=list)
    rendered: list[str] = field(default_factory=list)


def _build_adjacency(store: ObjectStore, exclude_types: tuple[str, ...] = ()) -> dict[str, list[tuple[str, str]]]:
    """Undirected adjacency: node -> [(neighbor, link_type_id)].

    Neighbors whose object type is in ``exclude_types`` are skipped.
    """
    instances = store.get_all_instances()
    type_of = {i.instance_id: i.object_type_id for i in instances}
    adj: dict[str, list[tuple[str, str]]] = {i.instance_id: [] for i in instances}
    for inst in instances:
        for link_type, targets in inst.links.items():
            for tgt in targets:
                if type_of.get(tgt) in exclude_types:
                    continue
                adj[inst.instance_id].append((tgt, link_type))
                adj[tgt].append((inst.instance_id, link_type))
    return adj


def all_shortest_paths(
    store: ObjectStore,
    source_id: str,
    target_id: str,
    max_depth: int = 6,
    exclude_types: tuple[str, ...] = (),
) -> list[list[Step]]:
    """BFS all-shortest-paths (undirected). Returns paths as step lists."""
    if source_id == target_id:
        return []
    adj = _build_adjacency(store, exclude_types)
    if source_id not in adj or target_id not in adj:
        return []

    depth_of = {source_id: 0}
    parents: dict[str, list[tuple[str, str]]] = {}
    frontier = [source_id]
    target_depth: int | None = None
    depth = 0
    while frontier and target_depth is None and depth < max_depth:
        depth += 1
        next_frontier: list[str] = []
        for node in frontier:
            for nbr, link_type in adj.get(node, []):
                nd = depth_of.get(nbr)
                if nd is not None and nd < depth:
                    continue
                if nd is None:
                    depth_of[nbr] = depth
                    next_frontier.append(nbr)
                parents.setdefault(nbr, []).append((node, link_type))
                if nbr == target_id:
                    target_depth = depth
        frontier = [] if target_depth is not None else next_frontier

    if target_depth is None:
        return []

    paths: list[list[Step]] = []

    def backtrack(node: str, acc: list[Step]) -> None:
        if node == source_id:
            paths.append(list(reversed(acc)))
            return
        for prev, lt in parents.get(node, []):
            acc.append((prev, lt, node))
            backtrack(prev, acc)
            acc.pop()

    backtrack(target_id, [])
    return paths


def _node_label(store: ObjectStore, instance_id: str) -> str:
    inst = store.get(instance_id)
    if inst is None:
        return instance_id
    name = inst.properties.get("name")
    return f"{name}({instance_id})" if name else instance_id


def render_path(store: ObjectStore, path: list[Step]) -> str:
    """Human-readable chain, e.g.
    ``A1001 ←持有- 恒信(CO1) ←实控- 王某(P1) -是客户→ CU9 -持有→ A8888``."""
    if not path:
        return ""
    ontology = store.ontology
    parts = [_node_label(store, path[0][0])]
    for prev, link_type, node in path:
        lt = ontology.link_types.get(link_type)
        label = lt.display_name if lt else link_type
        # forward if the stored link direction matches traversal direction
        src_obj = store.get(prev)
        forward = src_obj is not None and node in src_obj.links.get(link_type, [])
        arrow = f"-{label}→" if forward else f"←{label}-"
        parts.append(f"{arrow} {_node_label(store, node)}")
    return " ".join(parts)


def discover_hidden_links(
    store: ObjectStore,
    entity_ids: list[str],
    max_depth: int = 6,
    max_paths_per_pair: int = 2,
) -> list[HiddenLink]:
    """Find non-obvious connections between every pair of entities.

    Transaction nodes are excluded from traversal: pairs connected *only* by
    direct money flow produce no hidden link (that relationship is explicit).
    """
    links: list[HiddenLink] = []
    ids = sorted(set(entity_ids))
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            paths = all_shortest_paths(
                store, a, b, max_depth=max_depth, exclude_types=("Transaction",)
            )
            if not paths:
                continue
            paths.sort(key=len)
            chosen = paths[:max_paths_per_pair]
            links.append(HiddenLink(
                source=a,
                target=b,
                paths=chosen,
                rendered=[render_path(store, p) for p in chosen],
            ))
    return links


def register_functions(ontology: Ontology, store: ObjectStore) -> None:
    """Expose graph analysis as first-class OntologyFunctions (Palantir-style)."""

    def find_hidden_links(source_id: str, target_id: str, max_depth: int = 6) -> list[str]:
        paths = all_shortest_paths(
            store, source_id, target_id,
            max_depth=max_depth, exclude_types=("Transaction",),
        )
        return [render_path(store, p) for p in paths]

    ontology.register_function(OntologyFunction(
        function_id="find_hidden_links",
        display_name="隐藏链接发现",
        description=(
            "在两个实体之间搜索不经过交易对象的短路径，揭示共用基础设施"
            "（地址/设备）与实控链条等非显性关联"
        ),
        output_type="list[string]",
        implementation=find_hidden_links,
    ))
