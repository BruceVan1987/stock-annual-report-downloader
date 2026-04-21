from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from pydantic_settings import BaseSettings

Exchange = Literal["SSE", "SZSE"]
Period = Literal["annual", "semiannual"]


class CompanyConfig(BaseModel):
    exchange: Exchange
    code: str
    name: str


class Settings(BaseSettings):
    # 项目根目录（默认：以源码所在目录上一级为根）
    project_root: Path = Path(__file__).resolve().parents[1]

    # 数据落地目录（PDF/抽取文本）
    data_dir: Path | None = None

    # 运行时目录（db、索引、日志）
    var_dir: Path | None = None

    # 样本公司（2+2）
    sample_companies: list[CompanyConfig] = [
        CompanyConfig(exchange="SSE", code="600519", name="贵州茅台"),
        CompanyConfig(exchange="SSE", code="688981", name="中芯国际"),
        CompanyConfig(exchange="SZSE", code="300750", name="宁德时代"),
        CompanyConfig(exchange="SZSE", code="000333", name="美的集团"),
    ]

    target_years: list[int] = [2024, 2025]
    target_periods: list[Period] = ["annual", "semiannual"]

    # 标题过滤（避免摘要/英文/修订）
    title_deny_keywords: list[str] = ["摘要", "英文", "修订", "更正", "取消"]

    # 网络抓取限制
    request_timeout_sec: int = 30
    min_interval_sec_per_exchange: float = 0.6  # 同一交易所请求最小间隔
    max_retries: int = 3

    # SSE 接口对 Referer/UA 比较敏感
    # 社区抓包经验：该接口对 Referer 敏感，使用“信息披露/公告”页面 Referer 更稳
    sse_referer: str = "https://www.sse.com.cn/disclosure/listedinfo/announcement/"
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    )

    @property
    def resolved_data_dir(self) -> Path:
        return (self.data_dir or (self.project_root / "data")).resolve()

    @property
    def resolved_var_dir(self) -> Path:
        return (self.var_dir or (self.project_root / "var")).resolve()


settings = Settings()
