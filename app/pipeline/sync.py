from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import requests

from app.connectors import SSEConnector, SZSEConnector
from app.domain.models import Company, Period, infer_board
from app.pipeline.extractor import extract_pdf_text
from app.pipeline.indexer import SearchIndex
from app.settings import Settings
from app.storage.db import DB
from app.storage.filestore import build_pdf_path, sha256_file
from app.utils.acw_sc_v2 import calc_acw_sc__v2_from_arg1, extract_arg1


class SyncHooks:
    """
    任务事件钩子：用于把同步过程中的日志/进度推送到任务系统或控制台。
    默认实现为空操作。
    """

    def log(self, msg: str, **extra):
        pass

    def progress(self, current: int, total: int, **extra):
        pass


def _ensure_dirs(*paths: Path) -> None:
    for p in paths:
        p.mkdir(parents=True, exist_ok=True)


def _download(session: requests.Session, url: str, out_path: Path, *, timeout: int) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # 某些站点对 Referer/UA 较敏感；这里做一个“按域名补 Referer”的兜底
    headers = {}
    if "static.sse.com.cn" in url or "query.sse.com.cn" in url:
        headers["Referer"] = "https://www.sse.com.cn/"
    if "disc.static.szse.cn" in url or "www.szse.cn" in url:
        headers["Referer"] = "https://www.szse.cn/"

    # SSE 的 static.sse.com.cn 常见“acw_sc__v2”反爬：首次返回 HTML+arg1，需计算 cookie 后重试
    if "static.sse.com.cn" in url:
        pre = session.get(url, timeout=timeout, headers=headers)
        pre.raise_for_status()
        ct = (pre.headers.get("Content-Type") or "").lower()
        if "text/html" in ct:
            arg1 = extract_arg1(pre.text)
            if arg1:
                session.cookies.set("acw_sc__v2", calc_acw_sc__v2_from_arg1(arg1))

    with session.get(url, stream=True, timeout=timeout, headers=headers) as r:
        r.raise_for_status()
        with out_path.open("wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 128):
                if chunk:
                    f.write(chunk)


def _is_pdf(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            head = f.read(5)
        return head.startswith(b"%PDF")
    except Exception:
        return False


def sync_reports(
    settings: Settings,
    *,
    companies: list[tuple[str, str, str]],  # (exchange, code, name)
    years: set[int],
    periods: set[Period],
    hooks: SyncHooks | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, int]:
    data_dir = settings.resolved_data_dir
    var_dir = settings.resolved_var_dir
    _ensure_dirs(data_dir, var_dir, var_dir / "logs")

    db = DB(var_dir / "solo.db")
    idx = SearchIndex(var_dir / "whoosh_index")

    session = requests.Session()
    session.headers.update({"User-Agent": settings.user_agent})

    sse = SSEConnector(referer=settings.sse_referer, user_agent=settings.user_agent)
    szse = SZSEConnector()

    hooks = hooks or SyncHooks()
    should_cancel = should_cancel or (lambda: False)

    created_reports = 0
    downloaded_pdfs = 0
    indexed_reports = 0

    # 先发现所有候选报告，得出 total（用于进度条）
    per_company_candidates: list[tuple[Company, int, list]] = []
    total_reports = 0

    for exchange, code, name in companies:
        company = Company(
            exchange=exchange,
            code=code,
            name=name,
            board=infer_board(exchange, code),
            industry=None,
        )
        company_id = db.upsert_company(
            exchange=company.exchange,
            code=company.code,
            name=company.name,
            board=company.board,
            industry=company.industry,
        )

        hooks.log("发现报告候选", exchange=company.exchange, code=company.code, name=company.name)
        connector = sse if company.exchange == "SSE" else szse
        candidates = connector.discover(
            session=session, company=company, years=years, periods=periods
        )

        filtered = []
        for cand in candidates:
            if any(k in cand.title for k in settings.title_deny_keywords):
                continue
            filtered.append(cand)
        filtered.sort(key=lambda x: (x.publish_date, x.source_id), reverse=True)
        per_company_candidates.append((company, company_id, filtered))
        total_reports += len(filtered)

    hooks.progress(0, total_reports)

    processed = 0
    for company, company_id, filtered in per_company_candidates:
        if should_cancel():
            break
        hooks.log(
            "开始处理公司",
            exchange=company.exchange,
            code=company.code,
            name=company.name,
            count=len(filtered),
        )

        for cand in filtered:
            if should_cancel():
                break

            processed += 1
            hooks.progress(processed, total_reports, title=cand.title)
            report_id = db.insert_report_if_absent(
                company_id=company_id,
                fiscal_year=cand.fiscal_year,
                period=cand.period,
                publish_date=cand.publish_date,
                title=cand.title,
                source=cand.exchange,
                source_id=cand.source_id,
                source_url=cand.source_url,
            )
            if report_id is None:
                # 已存在：若本地还没 PDF，则允许重试下载/索引
                existing_id = db.get_report_id_by_source(
                    source=cand.exchange, source_id=cand.source_id
                )
                if not existing_id:
                    continue
                pdf_rel = db.get_file_path(report_id=existing_id, file_type="pdf")
                has_pdf = False
                if pdf_rel:
                    p = settings.resolved_data_dir / pdf_rel
                    has_pdf = p.exists() and _is_pdf(p)
                if has_pdf:
                    continue
                report_id = existing_id
            else:
                created_reports += 1

            abs_pdf_path, rel_pdf_path = build_pdf_path(
                data_dir=data_dir,
                exchange=cand.exchange,
                code=cand.code,
                name=cand.name,
                fiscal_year=cand.fiscal_year,
                period=cand.period,
                publish_date=cand.publish_date,
                source_id=cand.source_id,
            )

            hooks.log("下载PDF", url=cand.source_url, path=rel_pdf_path)
            _download(session, cand.source_url, abs_pdf_path, timeout=settings.request_timeout_sec)
            if not _is_pdf(abs_pdf_path):
                # 站点可能返回了 HTML/错误页（尽管 HTTP 200）
                try:
                    abs_pdf_path.unlink(missing_ok=True)
                except Exception:
                    pass
                # 跳过该条（保留 reports 记录以便后续重试）
                continue
            downloaded_pdfs += 1

            digest = sha256_file(abs_pdf_path)
            db.insert_file(
                report_id=report_id,
                file_type="pdf",
                path=rel_pdf_path,
                sha256=digest,
                bytes_size=abs_pdf_path.stat().st_size,
            )

            try:
                text = extract_pdf_text(abs_pdf_path)
            except Exception:
                # 抽取失败不阻断：仍保留 PDF 与元数据，全文索引写入空内容
                text = ""
                hooks.log("PDF抽取文本失败（已降级为空）", title=cand.title)
            # 抽取文本落地（可选，但便于调试/复用）
            # rel_pdf_path 形如 "pdf/交易所/公司/.../*.pdf"
            rel_txt_path = rel_pdf_path.replace("pdf/", "text/", 1).replace(".pdf", ".txt")
            abs_txt_path = data_dir / rel_txt_path
            abs_txt_path.parent.mkdir(parents=True, exist_ok=True)
            abs_txt_path.write_text(text, encoding="utf-8", errors="ignore")
            db.insert_file(
                report_id=report_id,
                file_type="text",
                path=rel_txt_path,
                sha256=None,
                bytes_size=abs_txt_path.stat().st_size,
            )

            idx.upsert_report(
                report_id=report_id,
                title=cand.title,
                content=text,
                exchange=cand.exchange,
                board=cand.board,
                fiscal_year=cand.fiscal_year,
                period=cand.period,
                company_id=company_id,
            )
            indexed_reports += 1

            time.sleep(settings.min_interval_sec_per_exchange)

    db.close()
    return {
        "created_reports": created_reports,
        "downloaded_pdfs": downloaded_pdfs,
        "indexed_reports": indexed_reports,
    }


def sync_sample(settings: Settings) -> dict[str, int]:
    years = set(settings.target_years)
    periods: set[Period] = set(settings.target_periods)
    companies = [(c.exchange, c.code, c.name) for c in settings.sample_companies]
    return sync_reports(settings, companies=companies, years=years, periods=periods)
