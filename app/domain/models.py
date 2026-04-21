from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

Exchange = Literal["SSE", "SZSE"]
Board = Literal["主板", "科创板", "创业板"]
Period = Literal["annual", "semiannual"]


def infer_board(exchange: Exchange, code: str) -> Board:
    if exchange == "SSE":
        if code.startswith(("688", "689")):
            return "科创板"
        return "主板"
    # SZSE
    if code.startswith(("300", "301")):
        return "创业板"
    return "主板"


_YEAR_RE = re.compile(r"(20\d{2})\s*年")


def parse_year_period_from_title(title: str) -> tuple[int | None, Period | None]:
    """
    解析标题中的“财报年度 + 报告期类型（年报/半年报）”。
    约定：
      - 含“年度报告” => annual
      - 含“半年度报告” => semiannual
    """
    m = _YEAR_RE.search(title)
    year = int(m.group(1)) if m else None

    period: Period | None = None
    if "半年度报告" in title:
        period = "semiannual"
    elif "年度报告" in title:
        period = "annual"
    return year, period


@dataclass(frozen=True)
class Company:
    exchange: Exchange
    code: str
    name: str
    board: Board
    industry: str | None = None  # 行业/板块（若可从接口获得）


@dataclass(frozen=True)
class ReportCandidate:
    exchange: Exchange
    code: str
    name: str
    board: Board
    title: str
    publish_date: str  # YYYY-MM-DD
    fiscal_year: int
    period: Period
    source_id: str
    source_url: str
