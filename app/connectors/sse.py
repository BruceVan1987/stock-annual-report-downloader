from __future__ import annotations

import json
import random
import re
from datetime import date
from typing import Any

import requests

from app.connectors.base import BaseConnector
from app.domain.models import Company, Period, ReportCandidate, parse_year_period_from_title


class SSEConnector(BaseConnector):
    """
    上交所定期报告查询（JSONP）：
      GET https://query.sse.com.cn/security/stock/queryCompanyBulletin.do
    通常需要带 Referer，否则可能返回“系统繁忙”。
    """

    QUERY = "https://query.sse.com.cn/security/stock/queryCompanyBulletin.do"
    PDF_HOST = "https://static.sse.com.cn"

    _jsonp_re = re.compile(r"^[^(]*\((.*)\)\s*;?\s*$", re.S)

    def __init__(self, *, referer: str, user_agent: str) -> None:
        self.referer = referer
        self.user_agent = user_agent

    def _headers(self) -> dict[str, str]:
        return {
            "Referer": self.referer,
            "User-Agent": self.user_agent,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }

    def _params(
        self, *, code: str, report_type: str, page_no: int, page_size: int
    ) -> dict[str, Any]:
        today = date.today().isoformat()
        return {
            "jsonCallBack": f"jsonpCallback{int(random.random() * 1e8)}",
            "isPagination": "true",
            "productId": code,
            "keyWord": "",
            "securityType": "0101,120100,020100,020200,120200",
            "reportType2": "DQBG",
            "reportType": report_type,  # YEARLY / QUATER2
            "beginDate": "2024-01-01",
            "endDate": today,
            "pageHelp.pageSize": str(page_size),
            "pageHelp.pageCount": "50",
            "pageHelp.pageNo": str(page_no),
            "pageHelp.beginPage": "1",
            "pageHelp.cacheSize": "1",
            "pageHelp.endPage": "5",
            "_": str(int(random.random() * 1e13)),
        }

    def _parse_jsonp(self, text: str) -> dict[str, Any]:
        m = self._jsonp_re.match(text.strip())
        raw = m.group(1) if m else text
        return json.loads(raw)

    def _normalize_pdf_url(self, u: str) -> str:
        if u.startswith("http://") or u.startswith("https://"):
            return u
        if not u.startswith("/"):
            u = "/" + u
        return self.PDF_HOST + u

    def discover(
        self,
        *,
        session: requests.Session,
        company: Company,
        years: set[int],
        periods: set[Period],
    ) -> list[ReportCandidate]:
        candidates: list[ReportCandidate] = []

        # 先按 reportType（年报/半年报）拉取，再用标题解析精确筛 2024/2025
        report_types: list[str] = []
        if "annual" in periods:
            report_types.append("YEARLY")
        if "semiannual" in periods:
            report_types.append("QUATER2")

        for rt in report_types:
            page_no = 1
            page_size = 25
            while True:
                resp = session.get(
                    self.QUERY,
                    headers=self._headers(),
                    params=self._params(
                        code=company.code, report_type=rt, page_no=page_no, page_size=page_size
                    ),
                    timeout=30,
                )
                resp.raise_for_status()
                j = self._parse_jsonp(resp.text)

                page_help = j.get("pageHelp") or {}
                items = page_help.get("data") or j.get("result") or j.get("results") or []
                if not items:
                    break

                for item in items:
                    # 上交所返回字段可能同时包含大小写/多命名，优先取常见的 TITLE/URL/SSEDATE
                    title = (
                        item.get("TITLE") or item.get("bulletinTitle") or item.get("title") or ""
                    ).strip()
                    fiscal_year, period = parse_year_period_from_title(title)
                    if fiscal_year is None or period is None:
                        continue
                    if fiscal_year not in years or period not in periods:
                        continue

                    publish_date = (
                        item.get("SSEDATE") or item.get("publishDate") or item.get("SSEDate") or ""
                    )
                    publish_date = str(publish_date)[:10].strip()

                    url = (
                        item.get("URL")
                        or item.get("bulletinUrl")
                        or item.get("url")
                        or item.get("downloadUrl")
                        or ""
                    )
                    if not url:
                        continue
                    source_url = self._normalize_pdf_url(url)

                    source_id = str(
                        item.get("bulletinId")
                        or item.get("id")
                        or item.get("bulletin_No")
                        or source_url
                    )

                    candidates.append(
                        ReportCandidate(
                            exchange="SSE",
                            code=company.code,
                            name=company.name,
                            board=company.board,
                            title=title,
                            publish_date=publish_date,
                            fiscal_year=fiscal_year,
                            period=period,
                            source_id=source_id,
                            source_url=source_url,
                        )
                    )

                # 分页结束判断：如果返回数量小于 page_size，认为结束
                if len(items) < page_size:
                    break
                page_no += 1
                if page_no > 50:
                    break

        # 去重（source_id）
        uniq: dict[str, ReportCandidate] = {}
        for c in candidates:
            uniq[c.source_id] = c
        return list(uniq.values())
