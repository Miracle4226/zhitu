"""Flask entry point for the knowledge graph and review application."""

import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

import click
from flask import (
    Flask, abort, current_app, flash, g, jsonify, redirect, render_template,
    request, session, url_for,
)
from sqlalchemy import insert, select, update
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

from .extraction import KINDS, MAX_FILE_BYTES, read_source, split_pages, validate_draft
from .sample import PAGES, demo_graph, number_theory_demo
from .storage import books, metadata, open_engine, reviews, users
from .worker import run_one


INTERVALS = {"new": 0, "forgot": 1, "unclear": 3, "known": 7}
REVIEW_LEVELS = {"new": "待复习", "forgot": "忘记", "unclear": "模糊", "known": "掌握"}
BEIJING_TIME = timezone(timedelta(hours=8))
DEMO_TITLE = "操作系统 · 虚拟内存"
USERNAME = re.compile(r"[a-z0-9_]{3,24}")


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    production = os.getenv("KG_ENV") == "production"
    secret = os.getenv("KG_SECRET_KEY", "")
    database = os.getenv("KG_DATABASE_URL", "").strip()
    if production and (len(secret) < 32 or not database.startswith("mysql+pymysql://")):
        raise RuntimeError("生产环境需要不少于 32 字符的 KG_SECRET_KEY 和 MySQL 连接地址。")
    app.config.from_mapping(
        SECRET_KEY=secret or secrets.token_hex(32),
        DATABASE_URL=database or ("sqlite:///" + str(Path(app.instance_path) / "study.sqlite")),
        MAX_CONTENT_LENGTH=MAX_FILE_BYTES + 512 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=production,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=8 * 3600,
    )
    if config:
        app.config.update(config)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    app.extensions["db"] = open_engine(app.config["DATABASE_URL"])
    if os.getenv("KG_TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    @app.before_request
    def initialize_request():
        g.user = None
        if request.endpoint == "static":
            return None
        if user_id := session.get("user_id"):
            g.user = first(select(users.c.id, users.c.username, users.c.role).where(users.c.id == user_id))
        if request.method in {"POST", "PUT", "DELETE"}:
            sent = (request.headers.get("X-CSRF-Token") or request.form.get("_csrf", "")).encode()
            expected = session.get("csrf", "").encode()
            if not expected or not secrets.compare_digest(sent, expected):
                abort(400, "会话校验失败，请刷新页面后重试。")
        return None

    @app.context_processor
    def template_context():
        return {"csrf_token": csrf_token, "relation_kinds": KINDS}

    @app.after_request
    def response_headers(response):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if request.endpoint != "static":
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.errorhandler(HTTPException)
    def handle_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error=error.description), error.code
        return render_template("error.html", code=error.code, message=error.description), error.code

    @app.get("/")
    def library():
        collection = all_rows(select(
            books.c.id, books.c.title, books.c.author, books.c.description,
            books.c.published,
        ).where(books.c.published.is_not(None)).order_by(books.c.published_at.desc()))
        return render_template("library.html", collection=collection)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "").strip().lower()
            password = request.form.get("password", "")
            account = first(select(users).where(users.c.username == username)) if USERNAME.fullmatch(username) else None
            if account and 10 <= len(password) <= 128 and check_password_hash(account["password_hash"], password):
                session.clear()
                session["user_id"] = account["id"]
                session.permanent = True
                return redirect(url_for("library"))
            flash("用户名或密码有误。", "error")
        return render_template("auth.html", register=False)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            username = request.form.get("username", "").strip().lower()
            password = request.form.get("password", "")
            if request.form.get("confirm") != password:
                flash("两次输入的密码不一致。", "error")
            else:
                try:
                    identifier = create_account(username, password)
                except ValueError as error:
                    flash(str(error), "error")
                else:
                    session.clear()
                    session["user_id"] = identifier
                    session.permanent = True
                    return redirect(url_for("library"))
        return render_template("auth.html", register=True)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("library"))

    @app.get("/books/<int:book_id>")
    def book_view(book_id):
        book = public_book(book_id)
        return render_template("book.html", book=book)

    @app.get("/api/books/<int:book_id>/graph")
    def book_graph(book_id):
        book = public_book(book_id)
        graph = book["published"]
        progress = {}
        if g.user:
            visible_nodes = index_public_nodes(graph)
            progress = {
                row["node_id"]: {"level": row["level"], "due_at": row["due_at"]}
                for row in all_rows(select(reviews).where(
                    reviews.c.user_id == g.user["id"], reviews.c.book_id == book_id,
                ))
                if row["node_id"] in visible_nodes
            }
        return jsonify(
            nodes=graph["nodes"], edges=graph["edges"],
            progress=progress, signed_in=bool(g.user),
        )

    @app.post("/api/books/<int:book_id>/nodes/<node_id>/review")
    @require_user
    def rate_node(book_id, node_id):
        book = public_book(book_id)
        if node_id not in index_public_nodes(book["published"]):
            abort(404, "该知识点不存在或已撤回。")
        data = request.get_json(silent=True)
        level = data.get("level") if isinstance(data, dict) else None
        if not isinstance(level, str) or level not in INTERVALS:
            abort(400, "请选择有效的复习结果。")
        now = int(time.time())
        values = dict(
            user_id=g.user["id"], book_id=book_id, node_id=node_id,
            level=level, updated_at=now, due_at=now + INTERVALS[level] * 86400,
        )
        with db().begin() as connection:
            if connection.dialect.name == "mysql":
                statement = mysql_insert(reviews).values(**values)
                key_column = reviews.c.node_id
                statement = statement.on_duplicate_key_update(
                    **(
                        {"node_id": key_column} if level == "new"
                        else {field: values[field] for field in ("level", "updated_at", "due_at")}
                    )
                )
            else:
                statement = sqlite_insert(reviews).values(**values)
                key = ("user_id", "book_id", "node_id")
                statement = statement.on_conflict_do_nothing(index_elements=key) if level == "new" else (
                    statement.on_conflict_do_update(
                        index_elements=key,
                        set_={field: values[field] for field in ("level", "updated_at", "due_at")},
                    )
                )
            connection.execute(statement)
            row = connection.execute(select(reviews.c.level, reviews.c.due_at).where(
                reviews.c.user_id == g.user["id"], reviews.c.book_id == book_id,
                reviews.c.node_id == node_id,
            )).mappings().one()
        return jsonify(dict(row))

    @app.get("/review")
    @require_user
    def review_queue():
        saved = all_rows(select(
            reviews.c.node_id, reviews.c.level, reviews.c.due_at,
            books.c.id, books.c.title, books.c.published,
        ).join(books, reviews.c.book_id == books.c.id).where(
            reviews.c.user_id == g.user["id"], books.c.published.is_not(None),
        ).order_by(reviews.c.due_at))
        now = int(time.time())
        entries = []
        graph_indexes = {}
        for row in saved:
            if row["id"] not in graph_indexes:
                graph_indexes[row["id"]] = index_public_nodes(row["published"])
            node = graph_indexes[row["id"]].get(row["node_id"])
            if node:
                entries.append({
                    "book_id": row["id"], "book_title": row["title"],
                    "id": node["id"], "title": node["title"], "summary": node["summary"],
                    "level_label": REVIEW_LEVELS[row["level"]],
                    "due": row["due_at"] <= now,
                    "date": datetime.fromtimestamp(row["due_at"], BEIJING_TIME).date().isoformat(),
                })
        return render_template("review.html", entries=entries)

    @app.route("/admin", methods=["GET", "POST"])
    @require_admin
    def admin():
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            author = request.form.get("author", "").strip()
            description = request.form.get("description", "").strip()
            try:
                if not title or len(title) > 160 or len(author) > 100 or len(description) > 500:
                    raise ValueError("请填写书名，并检查书名、作者或说明的长度。")
                if request.form.get("consent") != "yes":
                    raise ValueError("请确认有权把所选资料发送给配置的模型服务。")
                source = request.files.get("source")
                if not source or not source.filename:
                    raise ValueError("请先选择需要抽取的资料。")
                source_pages = read_source(
                    source.filename, source.stream.read(MAX_FILE_BYTES + 1),
                    optional_page("first"), optional_page("last"),
                )
            except ValueError as error:
                flash(str(error), "error")
            else:
                with db().begin() as connection:
                    result = connection.execute(insert(books).values(
                        title=title, author=author, description=description, pages=source_pages,
                        status="queued", total_chunks=len(split_pages(source_pages)), work=[],
                        created_at=int(time.time()),
                    ))
                    identifier = result.inserted_primary_key[0]
                flash("已创建抽取任务。后台工作进程会处理资料。", "success")
                return redirect(url_for("admin_book", book_id=identifier))
        collection = all_rows(select(
            books.c.id, books.c.title, books.c.author, books.c.status,
            books.c.published_at, books.c.completed_chunks, books.c.total_chunks,
        ).order_by(books.c.id.desc()))
        return render_template("admin.html", collection=collection)

    @app.get("/admin/books/<int:book_id>")
    @require_admin
    def admin_book(book_id):
        book = admin_book_or_404(book_id)
        return render_template(
            "editor.html", book=book, pages=[item["page"] for item in book["pages"]],
        )

    @app.get("/api/admin/books/<int:book_id>/status")
    @require_admin
    def admin_status(book_id):
        row = first(select(
            books.c.status, books.c.completed_chunks, books.c.total_chunks, books.c.error,
        ).where(books.c.id == book_id))
        if row is None:
            abort(404, "资料不存在。")
        return jsonify(dict(row))

    @app.post("/admin/books/<int:book_id>/retry")
    @require_admin
    def retry(book_id):
        admin_book_or_404(book_id)
        with db().begin() as connection:
            connection.execute(update(books).where(
                books.c.id == book_id, books.c.status == "failed",
                books.c.completed_chunks >= books.c.total_chunks,
            ).values(work=[], completed_chunks=0))
            result = connection.execute(update(books).where(
                books.c.id == book_id, books.c.status == "failed",
            ).values(status="queued", error=None))
        if not result.rowcount:
            abort(409, "只有失败的任务可以重试。")
        return redirect(url_for("admin_book", book_id=book_id))

    @app.get("/api/admin/books/<int:book_id>/pages/<int:page_number>")
    @require_admin
    def source_page(book_id, page_number):
        book = admin_book_or_404(book_id)
        page = next((item for item in book["pages"] if item["page"] == page_number), None)
        if page is None:
            abort(404, "所选范围没有这一页的文字。")
        return jsonify(page)

    @app.route("/api/admin/books/<int:book_id>/draft", methods=["GET", "PUT"])
    @require_admin
    def edit_draft(book_id):
        book = admin_book_or_404(book_id)
        if book["status"] != "ready" or not book["draft"]:
            abort(409, "请等待生成图谱草稿。")
        if request.method == "GET":
            return jsonify(graph=book["draft"], revision=book["revision"])
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or type(payload.get("revision")) is not int:
            abort(400, "缺少正确的草稿版本号。")
        if book["revision"] != payload["revision"]:
            abort(409, "草稿已更新。请刷新后重新编辑。")
        try:
            graph = validate_draft(payload.get("graph"), book["pages"], book["draft"]["nodes"])
        except ValueError as error:
            abort(400, str(error))
        with db().begin() as connection:
            result = connection.execute(update(books).where(
                books.c.id == book_id, books.c.revision == book["revision"],
            ).values(draft=graph, revision=books.c.revision + 1))
        if not result.rowcount:
            abort(409, "草稿已更新。请刷新后重新编辑。")
        return jsonify(graph=graph, revision=book["revision"] + 1)

    @app.post("/api/admin/books/<int:book_id>/publication")
    @require_admin
    def publication(book_id):
        book = admin_book_or_404(book_id)
        payload = request.get_json(silent=True)
        action = payload.get("action") if isinstance(payload, dict) else None
        revision = payload.get("revision") if isinstance(payload, dict) else None
        if action not in ("publish", "withdraw") or type(revision) is not int:
            abort(400, "发布操作或版本号无效。")
        if book["status"] != "ready":
            abort(409, "当前任务状态不允许发布或撤回，请等待图谱进入待校订状态。")
        if book["revision"] != revision:
            abort(409, "草稿版本已更新，请刷新页面后重试。")
        graph, at = None, None
        if action == "publish":
            graph = book["draft"]
            if not graph or any(not node["evidence"] for node in graph["nodes"]):
                abort(400, "发布前需要为每个知识点补齐可核对的出处。")
            at = int(time.time())
        with db().begin() as connection:
            result = connection.execute(update(books).where(
                books.c.id == book_id, books.c.revision == revision,
            ).values(published=graph, published_at=at, revision=books.c.revision + 1))
        if not result.rowcount:
            abort(409, "草稿已更新。请刷新后重试。")
        return jsonify(published=bool(graph), revision=revision + 1)

    @app.cli.command("init-db")
    def init_db():
        metadata.create_all(db())
        click.echo("数据库表已就绪。")

    @app.cli.command("create-admin")
    @click.option("--username", prompt=True)
    @click.password_option(confirmation_prompt=True)
    def create_admin(username, password):
        try:
            create_account(username.strip().lower(), password, role="admin")
        except ValueError as error:
            raise click.ClickException(str(error)) from error
        click.echo("管理员已经创建。")

    @app.cli.command("seed-demo")
    @click.option("--number-theory", is_flag=True, help="导入离线数论演示资料。")
    def seed_demo(number_theory):
        if number_theory:
            title = "数论基础 · 知识网络"
            author = "用户提供资料 · AI 整理"
            description = "从整除与同余到二次互反律。出处为随图谱提供的短摘录，未与原书核对。"
            pages, graph = number_theory_demo()
        else:
            title = DEMO_TITLE
            author = "课程演示笔记"
            description = "从虚拟地址到页面置换，用知识网络串起操作系统中的关键概念。"
            pages, graph = PAGES, demo_graph()
        if first(select(books.c.id).where(books.c.title == title)):
            click.echo("示例已经存在。")
            return
        now = int(time.time())
        with db().begin() as connection:
            connection.execute(insert(books).values(
                title=title, author=author, description=description,
                pages=pages, draft=graph, published=graph, status="ready",
                work=[], total_chunks=1, completed_chunks=1, revision=1,
                created_at=now, published_at=now,
            ))
        click.echo(f"已发布演示资料，共 {len(graph['nodes'])} 个知识点。")

    @app.cli.command("worker")
    @click.option("--once", is_flag=True, help="处理至多一个任务后退出。")
    def worker(once):
        click.echo("知识抽取工作进程已启动。")
        while True:
            result = run_one(db())
            if result:
                click.echo(f"资料 #{result[0]} · {result[1]}")
            if once:
                break
            if not result:
                time.sleep(2)

    return app


def db():
    return current_app.extensions["db"]


def first(query):
    with db().connect() as connection:
        return connection.execute(query).mappings().first()


def all_rows(query):
    with db().connect() as connection:
        return connection.execute(query).mappings().all()


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def create_account(username, password, role="reader"):
    if not USERNAME.fullmatch(username):
        raise ValueError("用户名需为 3 至 24 个小写字母、数字或下划线。")
    if not 10 <= len(password) <= 128:
        raise ValueError("密码长度需为 10 至 128 个字符。")
    try:
        with db().begin() as connection:
            result = connection.execute(insert(users).values(
                username=username, password_hash=generate_password_hash(password), role=role,
            ))
            return result.inserted_primary_key[0]
    except IntegrityError as error:
        raise ValueError("该用户名已被使用。") from error


def require_user(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not g.user:
            if request.path.startswith("/api/"):
                abort(401, "请登录后继续。")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def require_admin(view):
    @wraps(view)
    @require_user
    def wrapped(*args, **kwargs):
        if g.user["role"] != "admin":
            abort(403, "此操作需要管理员权限。")
        return view(*args, **kwargs)
    return wrapped


def public_book(identifier):
    result = first(select(
        books.c.id, books.c.title, books.c.author, books.c.description, books.c.published,
    ).where(books.c.id == identifier, books.c.published.is_not(None)))
    if result is None:
        abort(404, "资料不存在或尚未发布。")
    return result


def index_public_nodes(graph):
    """Use the published snapshot as the source of review visibility."""
    return {node["id"]: node for node in graph["nodes"]}


def admin_book_or_404(identifier):
    result = first(select(books).where(books.c.id == identifier))
    if result is None:
        abort(404, "资料不存在。")
    return result


def optional_page(field):
    value = request.form.get(field, "").strip()
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{1,6}", value) or int(value) == 0:
        raise ValueError("页码需为正整数。")
    return int(value)
