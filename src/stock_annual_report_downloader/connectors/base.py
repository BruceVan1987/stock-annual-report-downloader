from __future__ import annotations

from abc import ABC, abstractmethod

import requests

from stock_annual_report_downloader.domain.models import Company, Period, ReportCandidate


class BaseConnector(ABC):
    @abstractmethod
    def discover(
        self,
        *,
        session: requests.Session,
        company: Company,
        years: set[int],
        periods: set[Period],
    ) -> list[ReportCandidate]:
        """
        发现该公司满足条件的“候选报告列表”（仅元数据 + source_url）。
        - years/periods 为最终要下载的目标范围
        """
        raise NotImplementedError

