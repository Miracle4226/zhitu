"""Deterministic regression cases for the per-batch endpoint contract."""

from contextlib import nullcontext
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from reviewer.extraction import merge_graphs


VIRTUAL = ("虚拟内存", "每个进程看到自己的虚拟地址空间。", "虚拟内存为进程提供独立的地址空间")
TABLE = ("页表", "记录虚拟页到物理页框的映射。", "页表记录虚拟页到物理页框的映射")
TLB = ("TLB", "缓存最近使用的页表项。", "TLB缓存最近使用的页表项")
TLB_ALIAS = ("ｔ ｌ ｂ", "快速查找虚拟地址映射。", "地址转换可先查询TLB缓存")
FAULT = ("缺页中断", "访问未驻留的合法页面时触发。", "访问未驻留的页面会触发缺页中断")
INVALID_EDGE = "已略过端点缺失、自环或类型无效的关系。"
INVALID_NODE = "已略过标题或解释为空的条目。"
NODE_LIMIT = "已达到知识点数量上限，请拆分资料。"


def edge(source, target, kind="前置", note="课程概念关联"):
    return {"source": source, "target": target, "kind": kind, "note": note}


def batch(page, node_specs, relations=()):
    nodes = [
        {"title": title, "summary": summary, "evidence": [{"page": page, "quote": quote}]}
        for title, summary, quote in node_specs
    ]
    text = "。".join(quote for _, _, quote in node_specs) + "。"
    return {"nodes": nodes, "edges": list(relations)}, [{"page": page, "text": text}]


def expected_node(spec, page, extra_evidence=()):
    title, summary, quote = spec
    return {
        "title": title, "summary": summary,
        "evidence": [{"page": page, "quote": quote}, *extra_evidence],
    }


def extra_quote(spec, page):
    return {"page": page, "quote": spec[2]}


class BatchEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = []

    @classmethod
    def tearDownClass(cls):
        if target := os.getenv("KG_GAP01_REPORT"):
            Path(target).write_text(
                json.dumps(cls.results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )

    def check_scenario(self, name, batches, expected_nodes, expected_edges=(), warnings=(), node_limit=None):
        results, chunks = zip(*batches, strict=True)
        cap = patch("reviewer.extraction.MAX_NODES", node_limit) if node_limit is not None else nullcontext()
        with cap:
            graph = merge_graphs(results, chunks)

        titles = {node["id"]: node["title"] for node in graph["nodes"]}
        edge_key = lambda item: (item["source"], item["target"], item["kind"], item["note"])
        actual = {
            "nodes": sorted(
                [{key: node[key] for key in ("title", "summary", "evidence")} for node in graph["nodes"]],
                key=lambda node: node["title"],
            ),
            "edges": sorted([
                {**item, "source": titles[item["source"]], "target": titles[item["target"]]}
                for item in graph["edges"]
            ], key=edge_key),
            "warnings": sorted(graph["warnings"]),
        }
        expected = {
            "nodes": sorted(expected_nodes, key=lambda node: node["title"]),
            "edges": sorted(expected_edges, key=edge_key),
            "warnings": sorted(warnings),
        }
        checks = {key: actual[key] == expected[key] for key in expected}
        self.results.append({
            "id": name,
            "test_function": self._testMethodName,
            "input": {"batches": results, "chunks": chunks, "node_limit_override": node_limit},
            "expected": expected,
            "actual": actual,
            "checks": checks,
            "passed": all(checks.values()),
        })
        for key, target in expected.items():
            with self.subTest(scenario=name, field=key):
                self.assertEqual(actual[key], target)

    def test_t01_valid_edge_with_two_local_nodes(self):
        relation = edge(VIRTUAL[0], TABLE[0])
        self.check_scenario(
            "T01", [batch(1, [VIRTUAL, TABLE], [relation])],
            [expected_node(VIRTUAL, 1), expected_node(TABLE, 1)], [relation],
        )

    def test_t02_endpoint_occurs_only_in_later_batch(self):
        relation = edge(VIRTUAL[0], TABLE[0])
        self.check_scenario(
            "T02", [batch(1, [VIRTUAL], [relation]), batch(2, [TABLE])],
            [expected_node(VIRTUAL, 1), expected_node(TABLE, 2)], warnings=[INVALID_EDGE],
        )

    def test_t03_endpoint_occurs_only_in_earlier_batch(self):
        relation = edge(VIRTUAL[0], TABLE[0])
        self.check_scenario(
            "T03", [batch(1, [TABLE]), batch(2, [VIRTUAL], [relation])],
            [expected_node(TABLE, 1), expected_node(VIRTUAL, 2)], warnings=[INVALID_EDGE],
        )

    def test_t04_reverse_same_batches_rejects_invalid_edge_in_both_orders(self):
        relation = edge(TLB[0], TABLE[0], "应用")
        batches = [batch(11, [TLB], [relation]), batch(12, [TABLE])]
        nodes = [expected_node(TLB, 11), expected_node(TABLE, 12)]
        self.check_scenario("T04-A", batches, nodes, warnings=[INVALID_EDGE])
        self.check_scenario("T04-B", batches[::-1], nodes, warnings=[INVALID_EDGE])

    def test_t05_existing_node_legally_reappears_in_current_batch(self):
        relation = edge(TLB[0], TABLE[0], "应用")
        self.check_scenario(
            "T05", [batch(1, [TLB]), batch(2, [TLB_ALIAS, TABLE], [relation])],
            [expected_node(TLB, 1, [extra_quote(TLB_ALIAS, 2)]), expected_node(TABLE, 2)],
            [relation],
        )

    def test_t06_invalid_local_node_cannot_borrow_global_membership(self):
        relation = edge(VIRTUAL[0], TABLE[0])
        nodes = [expected_node(TABLE, 1), expected_node(VIRTUAL, 2)]
        for suffix, invalid in (
            ("A", (TABLE[0], " ", TABLE[2])),
            ("B", (" ", TABLE[1], TABLE[2])),
        ):
            self.check_scenario(
                "T06-" + suffix,
                [batch(1, [TABLE]), batch(2, [VIRTUAL, invalid], [relation])],
                nodes, warnings=[INVALID_EDGE, INVALID_NODE],
            )

    def test_t07_self_dangling_and_duplicate_edges(self):
        first = edge(TLB[0], TABLE[0], "相关", "缓存页表项")
        relations = [
            first,
            edge(TLB[0], TABLE[0], "相关", "同向重复"),
            edge(TABLE[0], TLB[0], "相关", "反向重复"),
            edge(TLB[0], TLB[0]),
            edge(TLB[0], FAULT[0]),
        ]
        self.check_scenario(
            "T07", [batch(1, [TLB, TABLE], relations)],
            [expected_node(TLB, 1), expected_node(TABLE, 1)], [first], [INVALID_EDGE],
        )

    def test_t08_normalized_names_merge_across_batches(self):
        self.check_scenario(
            "T08", [batch(1, [TLB]), batch(2, [TLB_ALIAS])],
            [expected_node(TLB, 1, [extra_quote(TLB_ALIAS, 2)])],
        )

    def test_t09_capacity_rejects_new_node_but_keeps_valid_existing_pair(self):
        kept = edge(TABLE[0], VIRTUAL[0], "相关")
        self.check_scenario(
            "T09",
            [
                batch(1, [VIRTUAL, TABLE]),
                batch(2, [FAULT, VIRTUAL], [edge(VIRTUAL[0], FAULT[0])]),
                batch(3, [TABLE, VIRTUAL], [kept]),
            ],
            [
                expected_node(VIRTUAL, 1, [extra_quote(VIRTUAL, 2), extra_quote(VIRTUAL, 3)]),
                expected_node(TABLE, 1, [extra_quote(TABLE, 3)]),
            ],
            [kept], [INVALID_EDGE, NODE_LIMIT], node_limit=2,
        )


if __name__ == "__main__":
    unittest.main()
