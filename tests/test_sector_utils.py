from stock_annual_report_downloader.sector.sw import stock_code_to_exchange


def test_stock_code_to_exchange():
    assert stock_code_to_exchange("600519.SH") == ("SSE", "600519")
    assert stock_code_to_exchange("000333.SZ") == ("SZSE", "000333")
