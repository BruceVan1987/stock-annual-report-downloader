from stock_annual_report_downloader.domain.models import parse_year_period_from_title


def test_parse_year_period_annual():
    y, p = parse_year_period_from_title("贵州茅台2024年年度报告")
    assert y == 2024
    assert p == "annual"


def test_parse_year_period_semiannual():
    y, p = parse_year_period_from_title("宁德时代：2025年半年度报告")
    assert y == 2025
    assert p == "semiannual"
