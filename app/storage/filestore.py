from __future__ import annotations

import hashlib
import re
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_dir(p: Path) -> None:
    p.mkdir(parents=True, exist_ok=True)


def build_pdf_path(
    *,
    data_dir: Path,
    exchange: str,
    code: str,
    name: str,
    fiscal_year: int,
    period: str,
    publish_date: str,
    source_id: str,
) -> tuple[Path, str]:
    """
    返回 (绝对路径, 相对 data_dir 的路径字符串)。
    目录结构：data/pdf/<交易所>/<代码>_<公司名>/<年度>/<annual|semiannual>/*.pdf
    """
    safe_name = name.replace("/", "_").replace("\\", "_").strip()
    rel_dir = Path("pdf") / exchange / f"{code}_{safe_name}" / str(fiscal_year) / period
    ensure_dir(data_dir / rel_dir)

    # source_id 可能是 uuid / 公告ID / URL。为避免文件名过长或包含非法字符，这里做一次归一化。
    sid = str(source_id)
    if sid.startswith("http://") or sid.startswith("https://"):
        sid = sid.split("?")[0].rstrip("/").split("/")[-1]
    if "/" in sid or "\\" in sid:
        sid = sid.replace("\\", "/").split("/")[-1]
    sid = sid.removesuffix(".pdf").removesuffix(".PDF")
    sid = re.sub(r"[^0-9A-Za-z_-]+", "_", sid).strip("_")
    if len(sid) > 48:
        sid = sid[:48]

    filename = f"{code}_{fiscal_year}_{period}_{publish_date}_{sid}.pdf"
    rel_path = rel_dir / filename
    return (data_dir / rel_path), str(rel_path)
