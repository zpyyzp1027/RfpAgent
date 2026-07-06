"""FastAPI web application for RFP Auto-Response Agent."""

import asyncio
import logging
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from pydantic import BaseModel
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from rfp_agent.config import AppConfig
from rfp_agent.parser.template_loader import load_template, list_templates
from rfp_agent.kb.store import KnowledgeStore
from rfp_agent.kb.vector_store import VectorStore
from rfp_agent.kb.importer import Importer
from rfp_agent.engine.llm_engine import (
    AVAILABLE_MODELS,
    DEFAULT_MODEL,
    create_llm,
)
from rfp_agent.services.answering import answer_rfp
from rfp_agent.web.tasks import TaskManager, TaskStatus

# ---------------------------------------------------------------------------
# Logging — console + file (set up ONCE on the root logger so all
# rfp_agent.* loggers inherit it, even after uvicorn resets basicConfig)
# ---------------------------------------------------------------------------
from rfp_agent.config import PROJECT_ROOT

LOG_DIR = PROJECT_ROOT / "data" / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "web.log"

_log_fmt = logging.Formatter(
    "%(asctime)s  %(levelname)-5s  %(name)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

def _setup_logging():
    """Configure rfp_agent logger — idempotent, won't be clobbered by uvicorn."""
    _logger = logging.getLogger("rfp_agent")
    if _logger.handlers:
        return
    _logger.setLevel(logging.INFO)
    _logger.propagate = False  # don't bubble up to root (uvicorn controls root)
    # Console
    ch = logging.StreamHandler()
    ch.setFormatter(_log_fmt)
    _logger.addHandler(ch)
    # File (append, UTF-8)
    fh = logging.FileHandler(str(LOG_FILE), encoding="utf-8")
    fh.setFormatter(_log_fmt)
    _logger.addHandler(fh)

_setup_logging()
logger = logging.getLogger("rfp_agent.web")

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

STATIC_DIR = Path(__file__).parent / "static"
UPLOAD_DIR = Path(tempfile.gettempdir()) / "rfp_agent_uploads"
OUTPUT_DIR = Path(tempfile.gettempdir()) / "rfp_agent_output"

app = FastAPI(title="RFP Auto-Response Agent", version="0.1.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

task_manager = TaskManager()
config = AppConfig()


class ChatRequest(BaseModel):
    message: str
    history: list[dict] = []
    model: str = DEFAULT_MODEL
    stream: bool = True


@dataclass
class KBQueryResult:
    handled: bool
    reply: str = ""


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def index():
    html_path = STATIC_DIR / "index.html"
    return HTMLResponse(html_path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# API — metadata
# ---------------------------------------------------------------------------

@app.get("/api/models")
async def get_models():
    return {
        "models": {k: v["label"] for k, v in AVAILABLE_MODELS.items()},
        "default": DEFAULT_MODEL,
    }


@app.get("/api/templates")
async def get_templates():
    return {"templates": list_templates()}


@app.get("/api/kb/stats")
async def kb_stats():
    config.ensure_dirs()
    with KnowledgeStore(config.db_path) as store:
        return store.stats()


# ---------------------------------------------------------------------------
# API — import
# ---------------------------------------------------------------------------

@app.post("/api/import")
async def import_file(
    file: UploadFile = File(...),
    template: str = Form(...),
    replace: bool = Form(False),
):
    logger.info("Import request: file=%s template=%s replace=%s", file.filename, template, replace)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    file_path = UPLOAD_DIR / file.filename
    with open(file_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    try:
        tpl = load_template(template)
    except FileNotFoundError as e:
        raise HTTPException(status_code=400, detail=str(e))

    config.ensure_dirs()
    with KnowledgeStore(config.db_path) as store:
        vs = VectorStore(config.chroma_dir)
        vs.open()
        importer = Importer(store, vs)
        result = importer.import_excel(file_path, tpl, replace=replace)

    logger.info("Import done: %s", result)
    return result


# ---------------------------------------------------------------------------
# API — answer (background task)
# ---------------------------------------------------------------------------

@app.post("/api/answer")
async def start_answer(
    file: UploadFile = File(...),
    template: str = Form(...),
    model_key: str = Form(DEFAULT_MODEL),
    use_llm: bool = Form(False),
):
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    file_path = UPLOAD_DIR / file.filename
    with open(file_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    task = task_manager.create(
        input_file=str(file_path),
        template=template,
        model_key=model_key,
        use_llm=use_llm,
    )
    logger.info(
        "[%s] Task created: file=%s tpl=%s model=%s llm=%s",
        task.task_id, file.filename, template, model_key, use_llm,
    )
    task.log_info(f"任务创建: 文件={file.filename}, 模板={template}, 模型={model_key}, LLM={'启用' if use_llm else '关闭'}")
    asyncio.create_task(_run_answer(task))
    return {"task_id": task.task_id}


async def _run_answer(task):
    """Execute the full answer pipeline in background."""
    t_start = time.time()
    try:
        input_path = Path(task.input_file)
        tpl = load_template(task.template)
        config.ensure_dirs()

        out_dir = OUTPUT_DIR / task.task_id
        out_dir.mkdir(parents=True, exist_ok=True)

        def _update_counts(summary: dict):
            task.matched = summary.get("exact", 0)
            task.ref_from_kb = summary.get("semantic_ref", 0)
            task.new_cases = summary.get("new_case", 0)
            task.llm_inferred = summary.get("llm_inferred", 0)

        def _on_event(event: str, payload: dict):
            if event == "parse_start":
                task.status = TaskStatus.PARSING
                task.progress_msg = "正在解析标书..."
                logger.info("[%s] Phase: PARSING %s", task.task_id, input_path.name)
                task.log_info(f"开始解析: {input_path.name}")
            elif event == "parse_complete":
                task.total_cases = payload["total_cases"]
                task.progress_msg = f"解析完成：{task.total_cases} 条 case"
                logger.info(
                    "[%s] Parsed %d cases in %.1fs",
                    task.task_id,
                    task.total_cases,
                    payload["elapsed"],
                )
                task.log_info(
                    f"解析完成: {task.total_cases} 条 case（{payload['elapsed']:.1f}s）"
                )
            elif event == "match_start":
                task.status = TaskStatus.MATCHING
                task.progress_msg = "正在匹配知识库..."
                logger.info("[%s] Phase: MATCHING", task.task_id)
                task.log_info("开始匹配知识库...")
            elif event == "match_progress":
                done = payload["done"]
                total = payload["total"]
                exact_count = payload["exact_count"]
                task.matched = exact_count
                task.progress_msg = f"匹配中 {done}/{total}（精确/模糊 {exact_count}）..."
                if done == total or done % 500 == 0:
                    logger.info(
                        "[%s] Match progress: %d/%d exact_or_fuzzy=%d (%.1fs)",
                        task.task_id,
                        done,
                        total,
                        exact_count,
                        payload["elapsed"],
                    )
                    task.log_info(
                        f"Phase1 匹配进度: {done}/{total}"
                        f"（精确/模糊 {exact_count}，{payload['elapsed']:.1f}s）"
                    )
            elif event == "match_complete":
                summary = payload["summary"]
                _update_counts(summary)
                semantic_count = summary.get("semantic_high", 0) + summary.get("semantic_mid", 0)
                task.progress_msg = f"匹配完成：{task.matched} 精确匹配"
                logger.info(
                    "[%s] Phase1 done (%.1fs): exact=%d fuzzy=%d semantic=%d unmatched=%d",
                    task.task_id,
                    payload["elapsed"],
                    summary.get("exact", 0),
                    summary.get("fuzzy_id", 0),
                    semantic_count,
                    summary.get("new_case", 0),
                )
                task.log_info(
                    f"Phase1 完成 ({payload['elapsed']:.1f}s): "
                    f"精确={summary.get('exact', 0)}, 模糊ID={summary.get('fuzzy_id', 0)}, "
                    f"语义={semantic_count}, 未匹配={summary.get('new_case', 0)}"
                )
            elif event == "deep_search_start":
                task.status = TaskStatus.DEEP_SEARCH
                task.progress_msg = f"深度搜索 {payload['total_cases']} 条未匹配..."
                logger.info(
                    "[%s] Phase: DEEP_SEARCH — %d cases",
                    task.task_id,
                    payload["total_cases"],
                )
                task.log_info(f"开始深度搜索: {payload['total_cases']} 条待搜索")
            elif event == "deep_search_complete":
                task.ref_from_kb = payload["ref_count"]
                task.new_cases = payload["new_count"]
                task.progress_msg = f"深度搜索完成：{task.ref_from_kb} 条参考匹配"
                logger.info(
                    "[%s] Deep search done (%.1fs): ref=%d new=%d",
                    task.task_id,
                    payload["elapsed"],
                    task.ref_from_kb,
                    task.new_cases,
                )
                task.log_info(
                    f"深度搜索完成 ({payload['elapsed']:.1f}s): "
                    f"参考匹配={task.ref_from_kb}, 仍未匹配={task.new_cases}"
                )
            elif event == "deep_search_skipped":
                logger.info("[%s] Deep search skipped — no unmatched cases", task.task_id)
                task.log_info("无需深度搜索（全部已匹配）")
            elif event == "llm_start":
                task.status = TaskStatus.LLM_INFERENCE
                task.progress_msg = f"LLM 推理 {payload['total_cases']} 条新增 case..."
                logger.info(
                    "[%s] Phase: LLM_INFERENCE — %d cases, model=%s",
                    task.task_id,
                    payload["total_cases"],
                    payload["model_key"],
                )
                task.log_info(
                    f"开始 LLM 推理: {payload['total_cases']} 条新增 case"
                    f"（模型: {payload['model_key']}）"
                )
            elif event == "llm_progress":
                task.llm_inferred = payload["done"]
                task.progress_msg = (
                    f"LLM 推理中 {payload['done']}/{payload['total']}..."
                )
                logger.info(
                    "[%s] LLM inferred %d/%d: %s",
                    task.task_id,
                    payload["done"],
                    payload["total"],
                    payload["case_id"],
                )
                task.log_info(
                    f"LLM 推理 {payload['done']}/{payload['total']}: {payload['case_id']}"
                )
            elif event == "llm_error":
                friendly = _friendly_llm_error(Exception(payload["error"]))
                logger.warning(
                    "[%s] LLM failed for %s: %s",
                    task.task_id,
                    payload["case_id"],
                    payload["error"],
                )
                task.log_warn(f"LLM 推理失败: {payload['case_id']} — {friendly}")
            elif event == "llm_aborted":
                logger.warning("[%s] Too many LLM errors, skipping remaining", task.task_id)
                task.log_warn("连续失败过多，跳过剩余 LLM 推理")
            elif event == "llm_complete":
                task.llm_inferred = payload["inferred"]
                logger.info(
                    "[%s] LLM done (%.1fs): inferred=%d errors=%d",
                    task.task_id,
                    payload["elapsed"],
                    payload["inferred"],
                    payload["errors"],
                )
                task.log_info(
                    f"LLM 推理完成 ({payload['elapsed']:.1f}s): "
                    f"推理={payload['inferred']}, 失败={payload['errors']}"
                )
            elif event == "llm_skipped":
                if payload.get("reason") == "no_new_cases":
                    logger.info("[%s] LLM skipped — no new cases", task.task_id)
                    task.log_info("无需 LLM 推理（无新增 case）")
                else:
                    logger.info("[%s] LLM disabled by user", task.task_id)
                    task.log_info("LLM 推理已关闭")
            elif event == "write_start":
                task.status = TaskStatus.WRITING
                task.progress_msg = "正在生成输出文件..."
                logger.info("[%s] Phase: WRITING", task.task_id)
                task.log_info("开始生成输出文件...")
            elif event == "write_complete":
                task.output_answered = payload["answered_path"]
                task.output_report = payload["report_path"]
                if payload.get("diff_path"):
                    task.output_diff = payload["diff_path"]
                logger.info(
                    "[%s] Output written (%.1fs): %s",
                    task.task_id,
                    payload["elapsed"],
                    Path(payload["answered_path"]).name,
                )
                task.log_info(
                    f"输出文件生成完成 ({payload['elapsed']:.1f}s): "
                    f"{Path(payload['answered_path']).name}"
                )
            elif event == "match_pipeline_complete":
                _update_counts(payload["summary"])
                task.progress_msg = (
                    f"匹配 {task.matched} / 参考 {task.ref_from_kb} / 新增 {task.new_cases}"
                )

        def _run_pipeline():
            return answer_rfp(
                input_path=input_path,
                template=tpl,
                output_dir=out_dir,
                config=config,
                use_llm=task.use_llm,
                model_key=task.model_key,
                on_event=_on_event,
            )

        result = await asyncio.to_thread(_run_pipeline)
        summary = result.summary
        _update_counts(summary)
        task.status = TaskStatus.COMPLETED
        t_total = time.time() - t_start
        task.progress_msg = (
            f"完成！共 {task.total_cases} 条：精确 {summary.get('exact', 0)} / "
            f"参考 {summary.get('semantic_ref', 0)} / "
            f"LLM {summary.get('llm_inferred', 0)} / "
            f"新增 {summary.get('new_case', 0)}"
        )
        logger.info(
            "[%s] COMPLETED in %.1fs — exact=%d ref=%d llm=%d new=%d",
            task.task_id, t_total,
            summary.get("exact", 0),
            summary.get("semantic_ref", 0),
            summary.get("llm_inferred", 0),
            summary.get("new_case", 0),
        )
        task.log_info(
            f"全部完成！总耗时 {t_total:.1f}s — "
            f"精确 {summary.get('exact', 0)} / "
            f"参考 {summary.get('semantic_ref', 0)} / "
            f"LLM {summary.get('llm_inferred', 0)} / "
            f"新增 {summary.get('new_case', 0)}"
        )

    except Exception as e:
        task.status = TaskStatus.FAILED
        task.error = str(e)
        task.progress_msg = f"错误: {e}"
        logger.exception("[%s] FAILED: %s", task.task_id, e)
        task.log_error(f"处理失败: {e}")


@app.get("/api/answer/{task_id}/status")
async def answer_status(task_id: str, log_offset: int = Query(0, ge=0)):
    task = task_manager.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task.to_dict(log_offset=log_offset)


@app.get("/api/answer/{task_id}/download/{file_type}")
async def answer_download(task_id: str, file_type: str):
    task = task_manager.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    path_map = {
        "answered": task.output_answered,
        "diff": task.output_diff,
        "report": task.output_report,
    }
    file_path = path_map.get(file_type)
    if not file_path or not Path(file_path).exists():
        raise HTTPException(status_code=404, detail=f"File '{file_type}' not available")

    return FileResponse(
        path=file_path,
        filename=Path(file_path).name,
        media_type="application/octet-stream",
    )


# ---------------------------------------------------------------------------
# API — chat
# ---------------------------------------------------------------------------

@app.post("/api/chat")
async def chat(body: ChatRequest):
    message = body.message
    history = body.history
    model_key = body.model
    stream = body.stream

    if not message.strip():
        raise HTTPException(status_code=400, detail="Empty message")

    logger.info("Chat: model=%s msg=%s", model_key, message[:80])

    # KB/database queries are fully local. They must not fall through to LLM.
    kb_result = _try_kb_query(message)
    if kb_result.handled:
        logger.info("Chat routed to KB query")
        if stream:
            async def _gen():
                escaped = kb_result.reply.replace("\n", "\\n")
                yield f"data: {escaped}\n\n"
                yield "data: [DONE]\n\n"
            return StreamingResponse(_gen(), media_type="text/event-stream")
        return {"reply": kb_result.reply}

    try:
        llm = create_llm(model_key)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    logger.info("Chat routed to LLM: %s", model_key)

    if stream:
        async def event_generator():
            try:
                for chunk in llm.stream_chat(message, history):
                    escaped = chunk.replace("\n", "\\n")
                    yield f"data: {escaped}\n\n"
            except Exception as e:
                logger.error("Chat LLM error: %s", e)
                friendly = _friendly_llm_error(e)
                yield f"data: {friendly}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(event_generator(), media_type="text/event-stream")
    else:
        try:
            reply = llm.chat(message, history)
        except Exception as e:
            logger.error("Chat LLM error: %s", e)
            friendly = _friendly_llm_error(e)
            return {"reply": friendly}


def _friendly_llm_error(exc: Exception) -> str:
    """Convert raw LLM API errors into user-friendly Chinese messages."""
    msg = str(exc)
    if "不支持模型" in msg or "model" in msg.lower() and ("not found" in msg.lower() or "invalid" in msg.lower()):
        return "当前选择的模型暂不可用，请在右上角切换其他模型后重试。"
    if "401" in msg or "authentication" in msg.lower() or "api_key" in msg.lower():
        return "模型 API 密钥无效或未配置，请检查服务端环境变量。"
    if "403" in msg or "permission" in msg.lower():
        return "当前 API 密钥没有访问该模型的权限，请切换模型或检查密钥。"
    if "429" in msg or "rate" in msg.lower():
        return "请求过于频繁，请稍后再试。"
    if "timeout" in msg.lower() or "timed out" in msg.lower():
        return "模型响应超时，请稍后重试或切换更快的模型。"
    if "connection" in msg.lower():
        return "无法连接到模型服务，请检查网络或稍后重试。"
    return f"模型调用失败，请切换模型重试。（详情已记录到日志）"


def _try_kb_query(message: str) -> KBQueryResult:
    """Handle KB queries without invoking LLM.

    Handles:
    1. Stats queries: "知识库有多少条"
    2. Case ID lookup: "解释 EE-0030"
    3. Feature/capability search: any text → semantic search in KB
    """
    import re
    raw_msg = message.strip()
    msg = raw_msg.lower()
    explicit_kb_query = _is_explicit_kb_query(msg)

    # --- 1. KB stats ---
    if _is_kb_stats_query(msg):
        try:
            config.ensure_dirs()
            with KnowledgeStore(config.db_path) as store:
                stats = store.stats()
            lines = [f"**知识库统计**\n"]
            lines.append(f"- 总计: **{stats['total_cases']}** 条 case\n")
            if stats["by_operator"]:
                lines.append("**按运营商:**")
                for op, cnt in stats["by_operator"].items():
                    lines.append(f"- {op}: {cnt} 条")
            if stats["by_region"]:
                lines.append("\n**按区域:**")
                for reg, cnt in stats["by_region"].items():
                    lines.append(f"- {reg}: {cnt} 条")
            return KBQueryResult(True, "\n".join(lines))
        except Exception as exc:
            return KBQueryResult(True, f"查询知识库统计失败：{exc}")

    # --- 2. Case ID lookup ---
    case_match = re.search(
        r"(?:explain|解释|查询|查看|查找)\s+([A-Za-z0-9\-_.]+)", msg, re.IGNORECASE
    )
    if not case_match:
        case_match = re.search(r"\b([A-Z][A-Z0-9]*[-_][A-Z0-9\-_.]+)\b", message)
        if case_match and (
            explicit_kb_query
            or any(kw in msg for kw in ["是什么", "什么意思", "what is", "explain", "解释"])
        ):
            pass
        else:
            case_match = None

    if case_match:
        case_id = case_match.group(1)
        try:
            from rfp_agent.parser.normalizer import normalize_case_id as _norm
            from rfp_agent.parser.normalizer import extract_base_id
            config.ensure_dirs()
            with KnowledgeStore(config.db_path) as store:
                normalized = _norm(case_id)
                exact = store.find_exact(normalized)
                if not exact:
                    base = extract_base_id(case_id)
                    exact = store.find_by_base_id(base)
                if exact:
                    return KBQueryResult(True, _format_case_results(exact, case_id))
                else:
                    return KBQueryResult(True, f"知识库中未找到 case: **{case_id}**")
        except Exception as exc:
            return KBQueryResult(True, f"查询 case 失败：{exc}")

    # --- 3. Feature / capability search (semantic) ---
    # Skip greetings, help requests, and conversational messages
    skip_patterns = [
        "你好", "hi", "hello", "hey", "help", "帮助", "谢谢", "thanks",
        "怎么用", "怎么使用", "如何使用", "介绍", "你是谁", "你能做什么",
        "功能", "你的功能",
    ]
    if len(msg) < 3 or any(msg.startswith(p) or msg == p for p in skip_patterns):
        return KBQueryResult(False)
    # Skip if the message is conversational (contains many Chinese chars + question)
    if not explicit_kb_query and len(msg) > 15 and not re.search(r"[a-zA-Z0-9]{2,}", message):
        return KBQueryResult(False)

    # If the message looks like a feature query, do semantic search
    query_hints = [
        "支持", "support", "是否", "能不能", "有没有", "能否", "数据库查询", "知识库查询",
        "comply", "complian",
        "查询", "查一下", "查下", "查找", "搜索", "搜一下", "search", "find", "look",
    ]
    is_query = any(kw in msg for kw in query_hints)

    # Also treat technical terms as implicit queries (eSIM, VoLTE, 5G, etc.)
    tech_pattern = re.search(
        r"(?:e?sim|volte|vonr|vowifi|iwlan|5g|4g|lte|nr|"
        r"ca|carrier.?agg|mimo|band|n\d{1,3}|b\d{1,3}|"
        r"redcap|gnss|gps|bluetooth|wifi|wlan|nfc|"
        r"ims|sms|mms|rcs|ussd|ss|call|voice|video|"
        r"ota|fota|sota|drx|cdrx|antenna|rf|"
        r"apn|pdn|qos|slice|ursp|snpn|"
        r"fwa|cpe|gateway|router|modem)",
        msg, re.IGNORECASE
    )
    is_query = is_query or bool(tech_pattern)

    if not (explicit_kb_query or is_query):
        return KBQueryResult(False)

    try:
        config.ensure_dirs()
        vs = VectorStore(config.chroma_dir)
        vs.open()
        if vs.count() == 0:
            return KBQueryResult(True, "知识库为空，当前没有可查询的历史记录。")

        query_text = _clean_kb_search_query(raw_msg)
        if not query_text:
            return KBQueryResult(True, "请提供要查询的 case ID、功能点或需求描述。")

        hits = vs.search(query_text, n_results=10)
        if not hits:
            return KBQueryResult(True, f"知识库中未找到与 **{query_text}** 相关的内容。")

        with KnowledgeStore(config.db_path) as store:
            results = []
            seen_ids = set()
            for hit_id, score in hits:
                if score < 0.35:
                    continue
                from rfp_agent.parser.normalizer import normalize_case_id as _norm
                cases = store.find_exact(_norm(hit_id))
                if not cases:
                    continue
                c = cases[0]
                if c.case_id in seen_ids:
                    continue
                seen_ids.add(c.case_id)
                results.append((c, score))

            if not results:
                return KBQueryResult(True, f"知识库中未找到与 **{query_text}** 相关的内容。")

            return KBQueryResult(True, _format_search_results(query_text, results))
    except Exception as exc:
        if explicit_kb_query:
            return KBQueryResult(True, f"查询知识库失败：{exc}")
        return KBQueryResult(False)


def _is_explicit_kb_query(msg: str) -> bool:
    return any(
        kw in msg
        for kw in [
            "知识库",
            "数据库",
            "kb",
            "历史记录",
            "历史case",
            "历史 case",
            "历史响应",
            "查库",
            "库里",
        ]
    )


def _is_kb_stats_query(msg: str) -> bool:
    stats_keywords = ["统计", "多少条", "多少数据", "数据量", "总计", "总数", "有多少", "kb stats"]
    if msg in ("kb", "知识库", "数据库"):
        return True
    return _is_explicit_kb_query(msg) and any(kw in msg for kw in stats_keywords)


def _clean_kb_search_query(message: str) -> str:
    import re

    query = message.strip()
    replacements = [
        r"^(请)?(帮我)?(查询|查找|查看|搜索|搜一下|查一下|查下)\s*",
        r"(知识库|数据库|kb|历史记录|历史case|历史 case|历史响应|查库|库里)",
        r"(里面|中|里)",
    ]
    for pattern in replacements:
        query = re.sub(pattern, " ", query, flags=re.IGNORECASE)
    query = re.sub(r"\s+", " ", query).strip(" ：:，,。")
    return query


def _format_case_results(cases: list, query_id: str) -> str:
    """Format case ID lookup results."""
    if len(cases) == 1:
        c = cases[0]
        lines = [
            f"**{c.case_id}**\n",
            f"- 运营商: {c.operator}",
            f"- 区域: {c.region}",
            f"- 分类: {c.category}",
            f"- 需求: {c.requirement_text}",
            f"- 状态: **{c.response_status}**",
        ]
        if c.response_detail:
            lines.append(f"- 详情: {c.response_detail}")
        lines.append(f"- 来源: {c.source_file}")
        return "\n".join(lines)

    lines = [f"找到 **{len(cases)}** 条匹配 **{query_id}** 的记录：\n"]
    for c in cases[:5]:
        status_icon = "✅" if "support" in c.response_status.lower() or "compli" in c.response_status.lower() else "⚠️"
        lines.append(
            f"{status_icon} **{c.case_id}** [{c.operator}] — "
            f"{c.response_status}"
        )
        if c.requirement_text:
            lines.append(f"   {c.requirement_text[:100]}")
        lines.append("")
    if len(cases) > 5:
        lines.append(f"... 还有 {len(cases) - 5} 条")
    return "\n".join(lines)


def _format_search_results(query: str, results: list) -> str:
    """Format semantic search results for feature/capability queries."""
    lines = [f"**搜索: {query}**\n"]
    lines.append(f"找到 {len(results)} 条相关记录：\n")

    # Group by support status
    supported = []
    partial = []
    not_supported = []
    other = []
    for c, score in results:
        status = (c.response_status or "").strip().lower()
        # Classify support status
        if not status or status in ("", "n/a", "na", "tbd"):
            other.append((c, score))
        elif any(k in status for k in [
            "not support", "unsupport", "non-compli", "not compli",
            "non compli", "不支持", "非対応", "not applicable",
        ]) or status in ("n", "no", "b", "c", "x"):
            not_supported.append((c, score))
        elif any(k in status for k in [
            "partial", "limited", "条件付", "一部",
        ]):
            partial.append((c, score))
        elif any(k in status for k in [
            "support", "compli", "yes", "fully", "pass",
            "対応", "支持", "conform",
        ]) or status in ("a", "o", "y"):
            supported.append((c, score))
        else:
            other.append((c, score))

    def _render_group(items, icon):
        for c, score in items:
            req = c.requirement_text[:80] if c.requirement_text else ""
            detail = ""
            if c.response_detail:
                detail = f"\n   💬 {c.response_detail[:120]}"
            lines.append(
                f"{icon} `{c.case_id}` [{c.operator}] **{c.response_status}** "
                f"(相似度 {score:.0%})\n"
                f"   {req}{detail}\n"
            )

    if supported:
        lines.append("**✅ 支持:**")
        _render_group(supported, "✅")
    if partial:
        lines.append("**⚠️ 部分支持:**")
        _render_group(partial, "⚠️")
    if not_supported:
        lines.append("**❌ 不支持:**")
        _render_group(not_supported, "❌")
    if other:
        lines.append("**📋 其他:**")
        _render_group(other, "📋")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------

@app.on_event("startup")
async def startup():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    config.ensure_dirs()
    logger.info("RFP Agent Web started")
    logger.info("  Log file : %s", LOG_FILE)
    logger.info("  Uploads  : %s", UPLOAD_DIR)
    logger.info("  Output   : %s", OUTPUT_DIR)
