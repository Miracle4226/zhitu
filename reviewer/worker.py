"""Persist progress after each model call so interruptions can be resumed."""

import logging
import time
import uuid

from sqlalchemy import or_, select, update

from .extraction import ChatModel, ModelError, merge_graphs, split_pages
from .storage import books


LEASE_SECONDS = 600
logger = logging.getLogger(__name__)


def run_one(engine, model_factory=ChatModel):
    now = int(time.time())
    available = or_(
        books.c.status == "queued",
        (books.c.status == "running") & (books.c.heartbeat < now - LEASE_SECONDS),
    )
    token = uuid.uuid4().hex
    with engine.begin() as connection:
        book = connection.execute(
            select(books).where(available).order_by(books.c.id).limit(1)
        ).mappings().first()
        if book is None:
            return None
        identifier = book["id"]
        claimed = connection.execute(
            update(books).where(books.c.id == identifier, available).values(
                status="running", job_token=token, heartbeat=now, error=None,
            )
        ).rowcount
    if not claimed:
        return None

    def save(**values):
        with engine.begin() as connection:
            return connection.execute(
                update(books).where(
                    books.c.id == identifier, books.c.job_token == token,
                ).values(**values)
            ).rowcount == 1

    stage = "准备"
    try:
        chunks = split_pages(book["pages"])
        results = list(book["work"])
        stage = "批次抽取"
        model = model_factory() if len(results) < len(chunks) else None
        for chunk in chunks[len(results):]:
            result = model.generate(chunk)
            if not isinstance(result, dict) or any(
                not isinstance(result.get(key), list) for key in ("nodes", "edges")
            ):
                raise ModelError("模型结果缺少 nodes 或 edges 数组。")
            results.append(result)
            if not save(work=results, completed_chunks=len(results), heartbeat=int(time.time())):
                return identifier, "released"
        stage = "合并"
        graph = merge_graphs(results, chunks)
        stage = "保存草稿"
        saved = save(
            draft=graph, status="ready", work=[], completed_chunks=len(chunks),
            job_token=None, heartbeat=None, revision=books.c.revision + 1,
        )
        return identifier, "ready" if saved else "released"
    except ModelError as error:
        # ModelError messages in the model adapter and graph validation are written for administrators.
        message = f"{stage}阶段失败。{error}"
    except Exception as error:
        # Raw exception messages can contain source content or provider details.
        logger.error("Extraction failed: book=%s stage=%s exception=%s",
                     identifier, stage, type(error).__name__)
        message = f"{stage}阶段发生异常，请检查服务日志后重试。"
    save(status="failed", error=message, job_token=None, heartbeat=None)
    return identifier, "failed"
