from __future__ import annotations

import asyncio
import html
import json
import re
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.responses import StreamingResponse

from app.pipeline.indexer import SearchIndex
from app.pipeline.sync import SyncHooks, sync_reports, sync_sample
from app.sector.sw import (
    get_or_refresh_sw_first_leaders,
    refresh_all_sw_first_leaders,
    refresh_sw_sectors_first,
    stock_code_to_exchange,
    today_str,
)
from app.settings import settings
from app.storage.db import DB
from app.tasks.manager import TaskContext, TaskManager

app = FastAPI(title="A股财报自动下载与检索")

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "web" / "templates"))

static_dir = BASE_DIR / "web" / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

task_manager = TaskManager(max_workers=2)


def _db() -> DB:
    return DB(settings.resolved_var_dir / "solo.db")


def _index() -> SearchIndex:
    return SearchIndex(settings.resolved_var_dir / "whoosh_index")


def _build_snippet(text: str, query: str, *, window: int = 90) -> str:
    """
    返回用于展示的 HTML 片段（已做基础转义，命中词用 <mark> 包裹）。
    """
    q = (query or "").strip()
    if not text:
        return ""
    if not q:
        return html.escape(text[: window * 2]) + ("…" if len(text) > window * 2 else "")

    # 简单切词：按空白分割；若没有空白则整体作为一个词
    terms = [t for t in re.split(r"\s+", q) if t]
    term = terms[0] if terms else q
    idx = text.find(term)
    if idx < 0:
        raw = text[: window * 2]
    else:
        start = max(0, idx - window)
        end = min(len(text), idx + window)
        raw = text[start:end]

    escaped = html.escape(raw)
    for t in terms[:5]:
        if not t:
            continue
        escaped = re.sub(re.escape(html.escape(t)), lambda m: f"<mark>{m.group(0)}</mark>", escaped)
    return (
        ("…" if idx > window else "")
        + escaped
        + ("…" if idx >= 0 and len(text) - idx > window else "")
    )


@app.get("/", response_class=HTMLResponse)
def index_page(request: Request):
    db = _db()
    companies = db.list_companies()
    sw_sectors = db.list_sw_sectors_first()
    if not sw_sectors:
        try:
            refresh_sw_sectors_first(db)
            sw_sectors = db.list_sw_sectors_first()
        except Exception:
            sw_sectors = []
    db.close()
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "companies": companies,
            "sw_sectors": sw_sectors,
            "years": settings.target_years,
            "periods": settings.target_periods,
        },
    )


@app.get("/report/{report_id}", response_class=HTMLResponse)
def report_page(request: Request, report_id: int):
    db = _db()
    report = db.get_report(report_id)
    if not report:
        db.close()
        raise HTTPException(status_code=404, detail="报告不存在")
    company = db.get_company(report.company_id)
    pdf_rel = db.get_file_path(report_id=report_id, file_type="pdf")
    db.close()
    return templates.TemplateResponse(
        "report.html",
        {
            "request": request,
            "report": report,
            "company": company,
            "pdf_url": f"/api/reports/{report_id}/pdf" if pdf_rel else None,
        },
    )


@app.get("/api/companies")
def api_companies(
    exchange: str | None = None, board: str | None = None, keyword: str | None = None
):
    db = _db()
    rows = db.list_companies(exchange=exchange, board=board, keyword=keyword)
    db.close()
    return [r.__dict__ for r in rows]


@app.get("/api/reports")
def api_reports(
    company_id: int | None = None,
    exchange: str | None = None,
    board: str | None = None,
    fiscal_year: int | None = None,
    period: str | None = None,
):
    db = _db()
    rows = db.list_reports(
        company_id=company_id,
        exchange=exchange,
        board=board,
        fiscal_year=fiscal_year,
        period=period,
    )
    out = []
    for r in rows:
        out.append(r.__dict__)
    db.close()
    return out


@app.get("/api/sw/sectors/first")
def api_sw_sectors_first():
    db = _db()
    sectors = db.list_sw_sectors_first()
    if not sectors:
        refresh_sw_sectors_first(db)
        sectors = db.list_sw_sectors_first()
    db.close()
    return [s.__dict__ for s in sectors]


@app.get("/api/sw/sectors/first/{sector_code}/leaders")
def api_sw_sector_first_leaders(sector_code: str, top_n: int = 3, refresh: int = 0):
    db = _db()
    leaders = get_or_refresh_sw_first_leaders(
        db, sector_code=sector_code, top_n=int(top_n), force_refresh=bool(refresh)
    )
    db.close()
    return [leader.__dict__ for leader in leaders[: int(top_n)]]


@app.get("/api/reports/{report_id}/pdf")
def api_report_pdf(report_id: int):
    db = _db()
    rel = db.get_file_path(report_id=report_id, file_type="pdf")
    db.close()
    if not rel:
        raise HTTPException(status_code=404, detail="本地未找到PDF文件")
    abs_path = settings.resolved_data_dir / rel
    if not abs_path.exists():
        raise HTTPException(status_code=404, detail="PDF文件不存在")
    # 注意：iframe 预览需要 inline；若设置 filename，Starlette 可能默认按 attachment 下发，导致浏览器报 net::ERR_ABORTED
    return FileResponse(
        str(abs_path),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{abs_path.name}"'},
    )


@app.post("/api/search")
def api_search(payload: dict[str, Any] = Body(...)):
    q = (payload.get("q") or "").strip()
    filters = payload.get("filters") or {}

    idx = _index()
    hits = idx.search(q=q, filters=filters, limit=50)

    # 回表补充元数据
    db = _db()
    results = []
    for h in hits:
        report = db.get_report(int(h["report_id"]))
        if not report:
            continue
        company = db.get_company(report.company_id)
        txt_rel = db.get_file_path(report_id=report.id, file_type="text")
        snippet_html = ""
        if txt_rel:
            p = settings.resolved_data_dir / txt_rel
            if p.exists():
                # 只读前 20000 字符，避免大文件慢
                try:
                    snippet_html = _build_snippet(
                        p.read_text(encoding="utf-8", errors="ignore")[:20000], q
                    )
                except Exception:
                    snippet_html = ""
        results.append(
            {
                "hit": h,
                "report": report.__dict__,
                "company": company.__dict__ if company else None,
                "link": f"/report/{report.id}",
                "snippet_html": snippet_html,
            }
        )
    db.close()
    return results


@app.post("/api/tasks/sync")
def api_sync_sample():
    """
    触发“样本2+2公司”同步（下载 + 入库 + 抽取 + 建索引）。
    """
    stats = sync_sample(settings)
    return JSONResponse({"ok": True, "stats": stats})


@app.post("/api/tasks")
def api_create_task(payload: dict[str, Any] = Body(...)):
    """
    创建后台任务（开源项目形态：可追踪、可取消、可查看日志/进度）。
    当前支持：
      - type=sync_sample
    """
    task_type = (payload.get("type") or "").strip()
    params = payload.get("params") or {}
    if task_type not in {"sync_sample", "sync_sw_sector_first", "refresh_sw_leaders_first"}:
        raise HTTPException(status_code=400, detail="暂不支持的任务类型")

    def fn(ctx: TaskContext, should_cancel):
        class Hooks(SyncHooks):
            def log(self, msg: str, **extra):
                ctx.emit(level="info", event_type="log", payload={"msg": msg, **extra})

            def progress(self, current: int, total: int, **extra):
                ctx.set_progress(current, total)
                if extra:
                    ctx.emit(
                        level="info",
                        event_type="progress",
                        payload={**extra, "current": current, "total": total},
                    )

        years = set(params.get("years") or settings.target_years)
        periods = set(params.get("periods") or settings.target_periods)

        if task_type == "refresh_sw_leaders_first":
            top_n = int(params.get("top_n") or 3)
            db = _db()
            ctx.emit(
                level="info",
                event_type="log",
                payload={"msg": "开始刷新全部板块龙头缓存", "top_n": top_n},
            )
            stats = refresh_all_sw_first_leaders(db, top_n=top_n)
            db.close()
            ctx.emit(level="info", event_type="log", payload={"msg": "刷新完成", "stats": stats})
            return

        if task_type == "sync_sample":
            companies = [(c.exchange, c.code, c.name) for c in settings.sample_companies]
        else:
            sector_code = str(params.get("sector_code") or "")
            top_n = int(params.get("top_n") or 3)
            if not sector_code:
                raise RuntimeError("缺少 sector_code")

            db = _db()
            leaders = get_or_refresh_sw_first_leaders(db, sector_code=sector_code, top_n=top_n)
            db.close()
            if not leaders:
                raise RuntimeError("未获取到该板块龙头列表")

            ctx.emit(
                level="info",
                event_type="log",
                payload={
                    "msg": "已选板块龙头",
                    "sector_code": sector_code,
                    "as_of_date": today_str(),
                    "leaders": [
                        {"code": leader.stock_code, "name": leader.stock_name} for leader in leaders
                    ],
                },
            )

            companies = []
            for leader in leaders:
                ex, code = stock_code_to_exchange(leader.stock_code)
                companies.append((ex, code, leader.stock_name))

        stats = sync_reports(
            settings,
            companies=companies,
            years=years,
            periods=periods,
            hooks=Hooks(),
            should_cancel=should_cancel,
        )
        ctx.emit(level="info", event_type="log", payload={"msg": "同步完成", "stats": stats})

    task_id = task_manager.submit(type=task_type, params=params, fn=fn)
    return {"ok": True, "task_id": task_id}


@app.get("/api/tasks")
def api_list_tasks(limit: int = 50):
    db = _db()
    tasks = db.list_tasks(limit=limit)
    db.close()
    return [t.__dict__ for t in tasks]


@app.get("/api/tasks/{task_id}")
def api_get_task(task_id: str):
    db = _db()
    task = db.get_task(task_id)
    db.close()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task.__dict__


@app.post("/api/tasks/{task_id}/cancel")
def api_cancel_task(task_id: str):
    ok = task_manager.cancel(task_id)
    if not ok:
        raise HTTPException(status_code=404, detail="任务不存在或已结束")
    db = _db()
    db.append_task_event(
        task_id=task_id, level="warn", event_type="log", payload={"msg": "收到取消请求"}
    )
    db.close()
    return {"ok": True}


@app.get("/api/tasks/{task_id}/events")
async def api_task_events(task_id: str, after_seq: int = 0):
    """
    Server-Sent Events：实时推送任务事件（log/progress）。
    """

    async def event_stream():
        last = int(after_seq)
        # 首次校验任务存在
        db0 = _db()
        task = db0.get_task(task_id)
        db0.close()
        if not task:
            yield 'event: error\ndata: {"msg":"任务不存在"}\n\n'
            return

        while True:
            db = _db()
            events = db.list_task_events(task_id=task_id, after_seq=last, limit=200)
            task_row = db.get_task(task_id)
            db.close()

            for ev in events:
                last = ev.seq
                payload = {
                    "seq": ev.seq,
                    "ts": ev.ts,
                    "level": ev.level,
                    "event_type": ev.event_type,
                    "payload": json.loads(ev.payload_json),
                }
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

            if task_row and task_row.status in {"success", "failed", "canceled"}:
                yield f"event: done\ndata: {json.dumps({'status': task_row.status}, ensure_ascii=False)}\n\n"
                return

            await asyncio.sleep(0.5)

    return StreamingResponse(event_stream(), media_type="text/event-stream")
