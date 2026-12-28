"""Score controlled fixtures or two separate API requests on the same notes."""

import argparse
import json
from pathlib import Path

from .extraction import (
    BASELINE_PROMPT, STRUCTURED_PROMPT, ChatModel, ModelError, evidence_is_valid,
    merge_graphs, normalized, relation_key,
)
from .sample import PAGES, reference_output


def fixture_outputs(reference):
    """Illustrative, intentionally constructed inputs for exercising the evaluator."""
    selected = {"虚拟内存", "分页", "页表", "地址转换", "TLB", "缺页异常", "按需分页", "页置换"}
    baseline_nodes = [
        {**node, "evidence": list(node["evidence"])}
        for node in reference["nodes"] if node["title"] in selected
    ]
    baseline_nodes[4]["evidence"] = [{"page": 1, "quote": baseline_nodes[4]["evidence"][0]["quote"]}]
    baseline_nodes[6]["evidence"] = []
    baseline_nodes.append({"title": "主存命中率", "summary": "对物理内存命中的度量。", "evidence": []})
    baseline_edges = [
        edge for edge in reference["edges"]
        if edge["source"] in selected and edge["target"] in selected
    ]
    baseline_edges += [
        {"source": "TLB", "target": "缺页异常", "kind": "前置", "note": "把未命中与缺页混为一谈。"},
        {"source": "页表", "target": "不存在的概念", "kind": "应用", "note": "悬空端点。"},
    ]
    structured_nodes = [node for node in reference["nodes"] if node["title"] != "工作集"]
    structured_edges = [
        edge for edge in reference["edges"]
        if "工作集" not in {edge["source"], edge["target"]}
    ]
    return {
        "baseline": {"nodes": baseline_nodes, "edges": baseline_edges},
        "structured": {"nodes": structured_nodes, "edges": structured_edges},
    }


def relationship(edge):
    fields = tuple(edge.get(key) for key in ("source", "target", "kind"))
    if not all(isinstance(value, str) and value for value in fields):
        return None
    return relation_key(normalized(fields[0]), normalized(fields[1]), fields[2])


def score(raw, reference):
    required = {normalized(node["title"]) for node in reference["nodes"]}
    accepted_edges = {relationship(edge) for edge in reference["edges"]}
    pages = {page["page"]: page["text"] for page in PAGES}
    raw_nodes = raw.get("nodes", [])
    raw_edges = raw.get("edges", [])
    if not isinstance(raw_nodes, list) or not isinstance(raw_edges, list):
        raise ModelError("结果缺少可评分的 nodes 或 edges 数组。")
    titles = set()
    resolved = set()
    cited_nodes = set()
    quotes = []
    for node in raw_nodes:
        if not isinstance(node, dict) or not isinstance(node.get("title"), str):
            continue
        title = normalized(node["title"])
        if not title:
            continue
        titles.add(title)
        refs = node.get("evidence")
        if not isinstance(refs, list):
            continue
        for item in refs:
            quote_valid = bool(
                isinstance(item, dict) and type(item.get("page")) is int
                and isinstance(item.get("quote"), str)
                and evidence_is_valid(item["page"], item["quote"], pages)
            )
            quotes.append(quote_valid)
            if quote_valid:
                cited_nodes.add(title)
    for edge in raw_edges:
        if isinstance(edge, dict):
            key = relationship(edge)
            if key is not None:
                resolved.add(key)
    return {
        "concept_coverage": [len(required & titles), len(required)],
        "reference_relation_matches": [len(accepted_edges & resolved), len(resolved)],
        "reference_relation_coverage": [len(accepted_edges & resolved), len(accepted_edges)],
        "verifiable_quotes": [sum(quotes), len(quotes)],
        "nodes_with_valid_evidence": [len(cited_nodes), len(titles)],
        "review_needed_edges": [list(item) for item in sorted(resolved - accepted_edges)],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="use the configured model for both requests")
    parser.add_argument("--output", default=".evidence/comparison.json")
    args = parser.parse_args()

    reference = reference_output()
    model = ChatModel() if args.live else None
    fixture = fixture_outputs(reference)
    output = {
        "mode": "live" if model else "constructed-fixture",
        "model": model.model if model else None,
        "pages": PAGES,
        "reference": reference,
        "groups": {},
    }
    error_count = 0
    for label, prompt in {"baseline": BASELINE_PROMPT, "structured": STRUCTURED_PROMPT}.items():
        record = {"prompt": prompt}
        output["groups"][label] = record
        try:
            raw = model.generate(PAGES, prompt) if model else fixture[label]
            record["raw"] = raw
            record["metrics"] = score(raw, reference)
            graph = merge_graphs([raw], [PAGES])
            record["validated"] = {
                "nodes": len(graph["nodes"]), "edges": len(graph["edges"]), "warnings": graph["warnings"],
            }
        except ModelError as error:
            record["error"] = str(error)
            error_count += 1
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for label, record in output["groups"].items():
        print(label, json.dumps(record.get("metrics", record.get("error")), ensure_ascii=False))
    return 1 if error_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
