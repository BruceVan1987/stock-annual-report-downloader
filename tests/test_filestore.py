from pathlib import Path

from stock_annual_report_downloader.storage.filestore import build_pdf_path


def test_build_pdf_path_sanitizes_source_id(tmp_path: Path):
    abs_path, rel = build_pdf_path(
        data_dir=tmp_path,
        exchange="SSE",
        code="600519",
        name="贵州茅台",
        fiscal_year=2024,
        period="annual",
        publish_date="2025-04-03",
        source_id="https://static.sse.com.cn/disclosure/listedinfo/announcement/c/new/2025-04-03/600519_20250403_QVTI.pdf",
    )
    assert rel.startswith("pdf/SSE/600519_贵州茅台/2024/annual/")
    assert rel.endswith(".pdf")
    # 应该取 URL 最后一个文件名片段
    assert "600519_20250403_QVTI" in rel
    assert abs_path.name.endswith(".pdf")
