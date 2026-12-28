import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from sqlalchemy import select

from reviewer import create_account, create_app
from reviewer.extraction import (
    ChatModel, ModelError, STRUCTURED_PROMPT, merge_graphs, read_source, split_pages, validate_draft,
)
from reviewer.sample import PAGES, demo_graph, reference_output
from reviewer.storage import books, metadata
from reviewer.worker import run_one


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        database = os.getenv("KG_TEST_DB_URL", "sqlite:///" + str(Path(self.temp.name) / "qa.sqlite"))
        if database.startswith("mysql+") and "/knowledge_graph_test" not in database:
            raise RuntimeError("KG_TEST_DB_URL 只能指向单独的 knowledge_graph_test 测试库。")
        self.app = create_app({"TESTING": True, "DATABASE_URL": database, "SECRET_KEY": "unit-tests"})
        self.engine = self.app.extensions["db"]
        self.addCleanup(self.engine.dispose)
        metadata.create_all(self.engine)
        self.addCleanup(metadata.drop_all, self.engine)
        with self.app.app_context():
            create_account("operator", "admin-testing-password", "admin")
        self.operator = self.app.test_client()
        self.reader = self.app.test_client()
        self.visitor = self.app.test_client()
        self.sign_in(self.operator)
        response = self.reader.post("/register", data={
            "_csrf": self.csrf(self.reader, "/register"), "username": "reader",
            "password": "reader-testing-password", "confirm": "reader-testing-password",
        })
        self.assertEqual(response.status_code, 302)

    def csrf(self, client, path="/"):
        response = client.get(path)
        self.assertEqual(response.status_code, 200)
        return re.search(r'name="csrf-token" content="([^"]+)"', response.get_data(as_text=True)).group(1)

    def sign_in(self, client):
        response = client.post("/login", data={
            "_csrf": self.csrf(client, "/login"), "username": "operator",
            "password": "admin-testing-password",
        })
        self.assertEqual(response.status_code, 302)

    def put_json(self, client, route, body, method="POST"):
        return client.open(route, method=method, json=body, headers={
            "X-CSRF-Token": self.csrf(client),
        })

    def import_book(self, data=None):
        if data is None:
            data = "\f".join(page["text"] for page in PAGES).encode()
        response = self.operator.post("/admin", data={
            "_csrf": self.csrf(self.operator, "/admin"), "title": "系统实验样本",
            "source": (io.BytesIO(data), "notes.txt"), "consent": "yes",
        })
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        return int(response.location.rsplit("/", 1)[-1])

    def draft(self, book_id):
        response = self.operator.get(f"/api/admin/books/{book_id}/draft")
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def publish(self, book_id, draft, action="publish"):
        return self.put_json(self.operator, f"/api/admin/books/{book_id}/publication", {
            "revision": draft["revision"], "action": action,
        })

    def seed(self):
        response = self.app.test_cli_runner().invoke(args=["seed-demo"])
        self.assertEqual(response.exit_code, 0, response.output)
        with self.engine.connect() as connection:
            return connection.execute(select(books.c.id)).scalar_one()

    def test_guest_reader_and_admin_permissions(self):
        book_id = self.seed()
        self.assertEqual(self.visitor.get(f"/books/{book_id}").status_code, 200)
        self.assertEqual(self.reader.get("/admin").status_code, 403)
        self.assertEqual(self.visitor.get("/admin").status_code, 302)
        self.assertEqual(self.reader.get(f"/api/admin/books/{book_id}/pages/1").status_code, 403)
        source = self.operator.get(f"/api/admin/books/{book_id}/pages/1").get_json()
        self.assertEqual(source, PAGES[0])
        self.assertNotIn("pages", self.visitor.get(f"/api/books/{book_id}/graph").get_json())

    def test_login_accepts_valid_credentials_and_rejects_invalid_credentials(self):
        for username, password in (
            ("operator", "wrong-testing-password"),
            ("nonexistent", "admin-testing-password"),
        ):
            with self.subTest(username=username):
                response = self.visitor.post("/login", data={
                    "_csrf": self.csrf(self.visitor, "/login"),
                    "username": username, "password": password,
                })
                self.assertEqual(response.status_code, 200)
                self.assertIn("用户名或密码有误", response.get_data(as_text=True))
                private = self.visitor.get("/review")
                self.assertEqual(private.status_code, 302)
                self.assertTrue(private.location.endswith("/login"))
        self.sign_in(self.visitor)
        self.assertEqual(self.visitor.get("/review").status_code, 200)
        self.assertEqual(self.visitor.get("/admin").status_code, 200)

    def test_registration_rejects_invalid_input_and_keeps_existing_account(self):
        scenarios = (
            ("newreader", "reader-testing-password", "different-testing-password", "两次输入的密码不一致"),
            ("ab", "reader-testing-password", "reader-testing-password", "用户名需为"),
            ("newreader", "short", "short", "密码长度需为"),
            ("reader", "replacement-test-password", "replacement-test-password", "该用户名已被使用"),
        )
        for username, password, confirmation, error in scenarios:
            with self.subTest(error=error):
                response = self.visitor.post("/register", data={
                    "_csrf": self.csrf(self.visitor, "/register"), "username": username,
                    "password": password, "confirm": confirmation,
                })
                self.assertEqual(response.status_code, 200)
                self.assertIn(error, response.get_data(as_text=True))
                self.assertEqual(self.visitor.get("/review").status_code, 302)
        response = self.visitor.post("/login", data={
            "_csrf": self.csrf(self.visitor, "/login"), "username": "reader",
            "password": "reader-testing-password",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.visitor.get("/review").status_code, 200)
        self.assertEqual(self.visitor.get("/admin").status_code, 403)

    def test_logout_clears_session_and_restores_guest_access(self):
        book_id = self.seed()
        self.assertEqual(self.reader.get("/review").status_code, 200)
        response = self.reader.post("/logout", data={"_csrf": self.csrf(self.reader)})
        self.assertEqual(response.status_code, 302)
        protected = self.reader.get("/review")
        self.assertEqual(protected.status_code, 302)
        self.assertTrue(protected.location.endswith("/login"))
        self.assertEqual(self.reader.get(f"/books/{book_id}").status_code, 200)
        self.assertFalse(self.reader.get(f"/api/books/{book_id}/graph").get_json()["signed_in"])

    def test_guest_catalog_and_graph_exclude_unpublished_drafts(self):
        published_id = self.seed()
        draft_id = self.import_book()
        worker = type("FixedModel", (), {"generate": lambda self, _: reference_output()})
        self.assertEqual(run_one(self.engine, worker), (draft_id, "ready"))
        catalog = self.visitor.get("/").get_data(as_text=True)
        self.assertIn("操作系统 · 虚拟内存", catalog)
        self.assertNotIn("系统实验样本", catalog)
        self.assertEqual(self.visitor.get(f"/books/{draft_id}").status_code, 404)
        self.assertEqual(self.visitor.get(f"/api/books/{draft_id}/graph").status_code, 404)
        graph = self.visitor.get(f"/api/books/{published_id}/graph").get_json()
        self.assertEqual(len(graph["nodes"]), 13)
        self.assertEqual(len(graph["edges"]), 13)
        self.assertFalse(graph["signed_in"])
        response = self.visitor.get(f"/api/admin/books/{published_id}/pages/1")
        self.assertEqual(response.status_code, 401)

    def test_reader_cannot_edit_or_publish_administrator_draft(self):
        book_id = self.import_book()
        worker = type("FixedModel", (), {"generate": lambda self, _: reference_output()})
        self.assertEqual(run_one(self.engine, worker), (book_id, "ready"))
        draft = self.draft(book_id)
        edit = self.put_json(self.reader, f"/api/admin/books/{book_id}/draft", draft, "PUT")
        publish = self.put_json(self.reader, f"/api/admin/books/{book_id}/publication", {
            "action": "publish", "revision": draft["revision"],
        })
        self.assertEqual(edit.status_code, 403)
        self.assertEqual(publish.status_code, 403)
        self.assertEqual(self.draft(book_id), draft)
        self.assertEqual(self.visitor.get(f"/books/{book_id}").status_code, 404)

    def test_import_generate_edit_publish_and_withdraw(self):
        book_id = self.import_book()
        self.assertEqual(self.visitor.get(f"/books/{book_id}").status_code, 404)
        worker = type("FixedModel", (), {"generate": lambda self, _: reference_output()})
        self.assertEqual(run_one(self.engine, worker), (book_id, "ready"))
        draft = self.draft(book_id)
        self.assertEqual(len(draft["graph"]["nodes"]), 13)
        self.assertEqual(self.publish(book_id, draft).status_code, 200)
        first_public = self.visitor.get(f"/api/books/{book_id}/graph").get_json()
        self.assertEqual(len(first_public["edges"]), 13)
        current = self.draft(book_id)
        current["graph"]["nodes"][0]["summary"] = "管理员修订解释"
        route = f"/api/admin/books/{book_id}/draft"
        saved = self.put_json(self.operator, route, current, "PUT")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(self.put_json(self.operator, route, current, "PUT").status_code, 409)
        self.assertEqual(self.visitor.get(f"/api/books/{book_id}/graph").get_json(), first_public)
        self.assertEqual(self.publish(book_id, saved.get_json()).status_code, 200)
        public = self.visitor.get(f"/api/books/{book_id}/graph").get_json()
        self.assertEqual(public["nodes"][0]["summary"], "管理员修订解释")
        self.assertEqual(self.publish(book_id, self.draft(book_id), "withdraw").status_code, 200)
        self.assertEqual(self.visitor.get(f"/api/books/{book_id}/graph").status_code, 404)
        self.assertEqual(self.draft(book_id)["graph"]["nodes"][0]["summary"], "管理员修订解释")

    def test_review_is_private_and_readding_does_not_overwrite_rating(self):
        book_id = self.seed()
        identifier = demo_graph()["nodes"][0]["id"]
        route = f"/api/books/{book_id}/nodes/{identifier}/review"
        self.assertEqual(self.put_json(self.visitor, route, {"level": "new"}).status_code, 401)
        self.assertEqual(self.reader.post(route, json={"level": "new"}).status_code, 400)
        added = self.put_json(self.reader, route, {"level": "new"}).get_json()
        self.assertEqual(added["level"], "new")
        rated = self.put_json(self.reader, route, {"level": "known"}).get_json()
        self.assertEqual(rated["level"], "known")
        self.assertAlmostEqual(rated["due_at"] - added["due_at"], 7 * 86400, delta=5)
        self.assertEqual(self.put_json(self.reader, route, {"level": "new"}).get_json(), rated)
        self.assertEqual(self.visitor.get(f"/api/books/{book_id}/graph").get_json()["progress"], {})
        self.assertIn("虚拟内存", self.reader.get("/review").get_data(as_text=True))
        self.assertNotIn("虚拟内存", self.operator.get("/review").get_data(as_text=True))

    def test_invalid_citations_and_relations_cannot_be_published(self):
        book_id = self.seed()
        route = f"/api/admin/books/{book_id}/draft"
        draft = self.draft(book_id)
        first = draft["graph"]["nodes"][0]
        original = first["evidence"]
        first["evidence"] = [{"page": 900, "quote": original[0]["quote"]}]
        self.assertEqual(self.put_json(self.operator, route, draft, "PUT").status_code, 400)
        first["evidence"] = []
        saved = self.put_json(self.operator, route, draft, "PUT")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(self.publish(book_id, saved.get_json()).status_code, 400)
        draft = self.draft(book_id)
        draft["graph"]["edges"][0]["target"] = "missing"
        self.assertEqual(self.put_json(self.operator, route, draft, "PUT").status_code, 400)
        self.assertEqual(self.visitor.get(f"/books/{book_id}").status_code, 200)

    def test_failed_task_resumes_without_reprocessing_completed_chunk(self):
        sentence = "虚拟内存让进程使用逻辑上连续的地址空间。"
        data = ((sentence * 150) + "\f" + (sentence * 152)).encode()
        book_id = self.import_book(data)
        times = []

        class FlakyModel:
            def generate(self, chunk):
                times.append(chunk)
                if len(times) == 2:
                    raise ModelError("模拟模型暂不可用。")
                return {
                    "nodes": [{"title": "虚拟内存", "summary": "虚拟地址空间", "evidence": [
                        {"page": chunk[0]["page"], "quote": sentence},
                    ]}],
                    "edges": [],
                }

        self.assertEqual(run_one(self.engine, FlakyModel), (book_id, "failed"))
        status_route = f"/api/admin/books/{book_id}/status"
        status = self.operator.get(status_route).get_json()
        self.assertEqual(status["completed_chunks"], 1)
        response = self.operator.post(f"/admin/books/{book_id}/retry", data={"_csrf": self.csrf(self.operator)})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(run_one(self.engine, FlakyModel), (book_id, "ready"))
        self.assertEqual(times[1], times[2])
        self.assertEqual(len(times), status["total_chunks"] + 1)
        self.assertEqual(run_one(self.engine, FlakyModel), None)

    def test_evidence_correction_unblocks_first_publication(self):
        book_id = self.import_book()
        original = reference_output()["nodes"][0]
        quote = original["evidence"][0]["quote"]

        class IncorrectCitationModel:
            def generate(self, _chunk):
                return {
                    "nodes": [{**original, "evidence": [{"page": 2, "quote": quote}]}],
                    "edges": [],
                }

        self.assertEqual(run_one(self.engine, IncorrectCitationModel), (book_id, "ready"))
        draft = self.draft(book_id)
        self.assertEqual(draft["graph"]["nodes"][0]["evidence"], [])
        self.assertEqual(self.publish(book_id, draft).status_code, 400)

        draft["graph"]["nodes"][0]["evidence"] = [{"page": 2, "quote": quote}]
        route = f"/api/admin/books/{book_id}/draft"
        self.assertEqual(self.put_json(self.operator, route, draft, "PUT").status_code, 400)

        draft["graph"]["nodes"][0]["evidence"] = [{"page": 1, "quote": quote}]
        saved = self.put_json(self.operator, route, draft, "PUT")
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(self.visitor.get(f"/books/{book_id}").status_code, 404)
        self.assertEqual(self.publish(book_id, saved.get_json()).status_code, 200)
        public = self.visitor.get(f"/api/books/{book_id}/graph").get_json()
        self.assertEqual(public["nodes"][0]["evidence"], [{"page": 1, "quote": quote}])

    def test_each_review_rating_uses_its_documented_interval(self):
        book_id = self.seed()
        node_id = demo_graph()["nodes"][0]["id"]
        route = f"/api/books/{book_id}/nodes/{node_id}/review"
        for level, days in (("forgot", 1), ("unclear", 3), ("known", 7)):
            with self.subTest(level=level):
                start = int(time.time())
                response = self.put_json(self.reader, route, {"level": level})
                stop = int(time.time())
                self.assertEqual(response.status_code, 200)
                payload = response.get_json()
                self.assertEqual(payload["level"], level)
                self.assertGreaterEqual(payload["due_at"], start + days * 86400)
                self.assertLessEqual(payload["due_at"], stop + days * 86400)


class ExtractionTests(unittest.TestCase):
    def test_preserves_physical_page_number(self):
        pdf = PdfWriter()
        for letter in ("First", "Second"):
            page = pdf.add_blank_page(width=300, height=300)
            font = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            })
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 25 100 Td ({letter} page) Tj ET".encode())
            page[NameObject("/Contents")] = pdf._add_object(stream)
        target = io.BytesIO()
        pdf.write(target)
        self.assertEqual(read_source("notes.pdf", target.getvalue(), 2, 2), [{"page": 2, "text": "Second page"}])

    def test_chunk_size_and_page_attribution(self):
        pages = [{"page": 3, "text": "这是一段。反复测试。" * 120}, {"page": 9, "text": "新增一页。"}]
        chunks = split_pages(pages, limit=300)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[-1][-1]["page"], 9)
        self.assertTrue(all(sum(len(page["text"]) for page in block) <= 300 for block in chunks))

    def test_merge_filters_unverifiable_quote_and_bad_edges(self):
        result = reference_output()
        result["nodes"].append({"title": "tlb", "summary": "同名项", "evidence": [{"page": 99, "quote": "错误原文"}]})
        result["edges"].append({"source": "TLB", "target": "不存在", "kind": "应用", "note": ""})
        result["edges"].append({"source": "LRU", "target": "FIFO", "kind": "对比", "note": ""})
        graph = merge_graphs([result], [PAGES])
        self.assertEqual(len(graph["nodes"]), 13)
        self.assertEqual(len(graph["edges"]), 13)
        self.assertEqual(len(graph["warnings"]), 2)
        node = next(node for node in graph["nodes"] if node["title"] == "TLB")
        self.assertEqual(len(node["evidence"]), 1)
        self.assertEqual(node["evidence"][0]["page"], 2)

    def test_reject_duplicate_symmetric_edge_and_bool_page(self):
        graph = demo_graph()
        relation = next(edge for edge in graph["edges"] if edge["kind"] == "对比")
        graph["edges"].append({
            **relation, "source": relation["target"], "target": relation["source"],
        })
        with self.assertRaisesRegex(ValueError, "重复关系"):
            validate_draft(graph, PAGES, graph["nodes"])
        graph["edges"].pop()
        graph["nodes"][0]["evidence"][0]["page"] = True
        with self.assertRaisesRegex(ValueError, "页码格式"):
            validate_draft(graph, PAGES, graph["nodes"])

    def test_missing_nodes_or_invalid_model_schema(self):
        with self.assertRaisesRegex(ModelError, "nodes 或 edges"):
            merge_graphs([{"nodes": "bad", "edges": []}], [PAGES])
        with self.assertRaisesRegex(ModelError, "没有返回可用知识点"):
            merge_graphs([{"nodes": [], "edges": []}], [PAGES])


class ModelProtocolTests(unittest.TestCase):
    def test_chat_adapter_keeps_credentials_on_server_and_handles_provider_errors(self):
        messages = []

        class FakeEndpoint(BaseHTTPRequestHandler):
            def log_message(self, _format, *_args):
                return

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                messages.append((self.path, self.headers.get("Authorization"), payload))
                if len(messages) == 2:
                    self.send_error(429, "fixture response")
                    return
                response = json.dumps({
                    "choices": [{"message": {"content": json.dumps(reference_output())}}],
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeEndpoint)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ, {
                "KG_LLM_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1",
                "KG_LLM_MODEL": "test-model",
                "KG_LLM_API_KEY": "fixture-key",
                "KG_LLM_JSON_MODE": "1",
            }):
                model = ChatModel()
                self.assertEqual(model.generate(PAGES), reference_output())
                with self.assertRaisesRegex(ModelError, "HTTP 429"):
                    model.generate(PAGES)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        path, authorization, request = messages[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(authorization, "Bearer fixture-key")
        self.assertNotIn("fixture-key", json.dumps(request))
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertEqual(request["messages"][0]["content"], STRUCTURED_PROMPT)
        self.assertEqual(json.loads(request["messages"][1]["content"])["pages"], PAGES)


if __name__ == "__main__":
    unittest.main()
