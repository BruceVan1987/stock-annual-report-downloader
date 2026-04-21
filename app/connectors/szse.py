from __future__ import annotations

import random
from datetime import date
from typing import Any

import requests

from app.connectors.base import BaseConnector
from app.domain.models import Company, Period, ReportCandidate, parse_year_period_from_title


class SZSEConnector(BaseConnector):
    """
    深交所公告检索：
    - POST /api/disc/announcement/annList?random=...
      返回 data 列表，其中包含 title、publishTime、attachPath、id、secCode/secName 等字段。
    """

    BASE = "https://www.szse.cn"
    ANN_LIST = "https://www.szse.cn/api/disc/announcement/annList"

    def __init__(self) -> None:
        # 深交所公告类别编码：年报/半年报（来自规划阶段调研）
        self._annual_cat = "010301"
        self._semi_cat = "010303"

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Content-Type": "application/json",
            "Origin": self.BASE,
            "Referer": "https://www.szse.cn/disclosure/listed/notice/index.html",
            "X-Request-Type": "ajax",
            "X-Requested-With": "XMLHttpRequest",
        }

    def _payload(self, *, search_key: str, page_num: int, page_size: int) -> dict[str, Any]:
        # 通过 seDate 限制到 2024 起，减少扫描量
        today = date.today().isoformat()
        return {
            "seDate": ["2024-01-01", today],
            "searchKey": [search_key],
            "channelCode": ["listedNotice_disc"],
            "pageSize": page_size,
            "pageNum": page_num,
        }

    def discover(
        self,
        *,
        session: requests.Session,
        company: Company,
        years: set[int],
        periods: set[Period],
    ) -> list[ReportCandidate]:
        # 深交所 annList 的 searchKey 更适合用公司名称/关键词；用公司名后再按 secCode 精确过滤
        search_key = company.name

        candidates: list[ReportCandidate] = []
        page = 1
        page_size = 50

        # 简单分页：返回 data 为空即结束
        while True:
            url = f"{self.ANN_LIST}?random={random.random()}"
            payload = self._payload(search_key=search_key, page_num=page, page_size=page_size)
            resp = session.post(url, headers=self._headers(), json=payload, timeout=30)
            resp.raise_for_status()
            j = resp.json()
            data = j.get("data") or []
            if not data:
                break

            for item in data:
                title: str = item.get("title") or ""
                sec_codes = item.get("secCode") or []
                if sec_codes and str(sec_codes[0]) != company.code:
                    continue
                # 类别过滤（有些返回 bigCategoryId，有些返回 category）
                big_cat = item.get("bigCategoryId") or item.get("bigCategory") or ""
                if big_cat:
                    if "annual" in periods and big_cat == self._annual_cat:
                        pass
                    elif "semiannual" in periods and big_cat == self._semi_cat:
                        pass
                    else:
                        # 不是年度/半年度
                        continue

                fiscal_year, period = parse_year_period_from_title(title)
                if fiscal_year is None or period is None:
                    continue
                if fiscal_year not in years or period not in periods:
                    continue

                publish_time = item.get("publishTime") or item.get("publishTimeStr") or ""
                publish_date = publish_time.split(" ")[0] if publish_time else ""
                attach_path = item.get("attachPath") or ""
                if not attach_path:
                    continue
                source_url = f"https://disc.static.szse.cn/download{attach_path}"
                source_id = str(item.get("id") or attach_path.split("/")[-1])

                candidates.append(
                    ReportCandidate(
                        exchange="SZSE",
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

            page += 1
            if page > 50:
                # 防止意外无限循环（样本公司一般远小于此）
                break

        # 去重（source_id）
        uniq: dict[str, ReportCandidate] = {}
        for c in candidates:
            uniq[c.source_id] = c
        return list(uniq.values())
