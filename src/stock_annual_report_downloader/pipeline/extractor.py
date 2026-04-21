from __future__ import annotations

from pathlib import Path

from pdfminer.high_level import extract_text


def extract_pdf_text(pdf_path: Path) -> str:
    """
    PDF 文本抽取（优先处理文本型 PDF）。
    扫描版可能抽取为空；后续可扩展 OCR。
    """
    return extract_text(str(pdf_path)) or ""

