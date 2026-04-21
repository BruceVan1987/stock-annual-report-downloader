from __future__ import annotations

import argparse

from stock_annual_report_downloader.pipeline.sync import sync_sample
from stock_annual_report_downloader.settings import settings


def main() -> None:
    parser = argparse.ArgumentParser(description="A股财报下载与检索（本地工具）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("sync-sample", help="同步样本2+2公司（下载+抽取+索引）")

    args = parser.parse_args()
    if args.cmd == "sync-sample":
        stats = sync_sample(settings)
        print(stats)


if __name__ == "__main__":
    main()

