from __future__ import annotations

from datetime import date

import akshare as ak
import pandas as pd

from app.storage.db import DB, SwLeaderRow


def today_str() -> str:
    return date.today().isoformat()


def refresh_sw_sectors_first(db: DB) -> list[dict[str, str]]:
    """
    拉取申万一级行业列表并写入缓存表 sw_sectors_first。
    """
    df = ak.sw_index_first_info()
    sectors = [{"code": r["行业代码"], "name": r["行业名称"]} for _, r in df.iterrows()]
    db.upsert_sw_sectors_first(sectors)
    return sectors


def _third_codes_by_first_name(first_name: str) -> list[str]:
    """
    用“名称链路”把三级行业归属到一级行业：
      third_info['上级行业'](二级名称) -> second_info['上级行业'](一级名称)
    """
    second = ak.sw_index_second_info()[["行业名称", "上级行业"]].dropna()
    second_map = dict(
        zip(second["行业名称"].astype(str), second["上级行业"].astype(str), strict=False)
    )

    third = ak.sw_index_third_info()[["行业代码", "上级行业"]].dropna()
    out = []
    for _, r in third.iterrows():
        second_name = str(r["上级行业"])
        parent_first = second_map.get(second_name)
        if parent_first == first_name:
            out.append(str(r["行业代码"]))
    return out


def refresh_all_sw_first_leaders(
    db: DB, *, top_n: int = 3, exclude_st: bool = True
) -> dict[str, int]:
    """
    扫描申万一级行业全量龙头（按市值 top_n），并写入缓存表。
    注意：该过程会产生较多外部请求，建议作为后台任务执行，并配合限速/缓存策略。
    """
    # 确保一级行业列表存在
    sectors = db.list_sw_sectors_first()
    if not sectors:
        refresh_sw_sectors_first(db)
        sectors = db.list_sw_sectors_first()

    first_name_to_code = {s.name: s.code for s in sectors}

    # 先构造 “三级行业 -> 一级行业名称” 映射
    second = ak.sw_index_second_info()[["行业名称", "上级行业"]].dropna()
    second_map = dict(
        zip(second["行业名称"].astype(str), second["上级行业"].astype(str), strict=False)
    )
    third = ak.sw_index_third_info()[["行业代码", "上级行业"]].dropna()
    third_to_first: dict[str, str] = {}
    for _, r in third.iterrows():
        third_code = str(r["行业代码"])
        second_name = str(r["上级行业"])
        first_name = second_map.get(second_name)
        if first_name:
            third_to_first[third_code] = first_name

    frames = []
    for third_code, first_name in third_to_first.items():
        df = ak.sw_index_third_cons(symbol=third_code)
        df = df[["股票代码", "股票简称", "市值"]].copy()
        df["一级行业"] = first_name
        frames.append(df)

    if not frames:
        return {"sectors": 0, "leaders": 0}

    all_df = pd.concat(frames, ignore_index=True)
    all_df["股票代码"] = all_df["股票代码"].astype(str)
    all_df["股票简称"] = all_df["股票简称"].astype(str)

    all_df = all_df[all_df["股票代码"].str.endswith((".SH", ".SZ"))]
    if exclude_st:
        all_df = all_df[~all_df["股票简称"].str.contains("ST|退", regex=True)]

    agg = (
        all_df.groupby(["一级行业", "股票代码", "股票简称"], as_index=False)["市值"]
        .max()
        .sort_values(["一级行业", "市值"], ascending=[True, False])
    )

    as_of = today_str()
    leaders_written = 0
    for first_name, sub in agg.groupby("一级行业"):
        sector_code = first_name_to_code.get(first_name)
        if not sector_code:
            continue
        top = sub.head(int(top_n))
        leaders: list[SwLeaderRow] = []
        for i, (_, row) in enumerate(top.iterrows(), start=1):
            leaders.append(
                SwLeaderRow(
                    sector_code=sector_code,
                    as_of_date=as_of,
                    rank=i,
                    stock_code=str(row["股票代码"]),
                    stock_name=str(row["股票简称"]),
                    market_cap=float(row["市值"]) if row["市值"] is not None else None,
                )
            )
        db.replace_sw_leaders_first(sector_code=sector_code, as_of_date=as_of, leaders=leaders)
        leaders_written += len(leaders)

    return {"sectors": len(sectors), "leaders": leaders_written}


def compute_sw_first_leaders(
    *,
    sector_code: str,
    sector_name: str,
    top_n: int = 3,
    exclude_st: bool = True,
) -> list[SwLeaderRow]:
    """
    计算某个申万一级行业的“龙头”：
    - 以市值排序取 top_n
    - 过滤 ST/退市等
    - 仅保留沪深（.SH/.SZ）
    """
    third_codes = _third_codes_by_first_name(sector_name)
    frames = []
    for code in third_codes:
        df = ak.sw_index_third_cons(symbol=code)
        # 该接口返回的“申万1级/2级/3级”列在部分情况下为占位符（如 '—'），
        # 这里不依赖其内容，直接用我们自己的“三级 -> 一级”映射结果做聚合。
        frames.append(df[["股票代码", "股票简称", "市值"]])
    if not frames:
        return []

    all_df = pd.concat(frames, ignore_index=True)
    all_df["股票代码"] = all_df["股票代码"].astype(str)
    all_df["股票简称"] = all_df["股票简称"].astype(str)

    all_df = all_df[all_df["股票代码"].str.endswith((".SH", ".SZ"))]
    if exclude_st:
        all_df = all_df[~all_df["股票简称"].str.contains("ST|退", regex=True)]

    # 同一股票可能出现在多个三级行业，取最大市值即可
    agg = (
        all_df.groupby(["股票代码", "股票简称"], as_index=False)["市值"]
        .max()
        .sort_values("市值", ascending=False)
    )
    agg = agg.head(int(top_n))

    as_of = today_str()
    leaders: list[SwLeaderRow] = []
    for i, (_, row) in enumerate(agg.iterrows(), start=1):
        leaders.append(
            SwLeaderRow(
                sector_code=sector_code,
                as_of_date=as_of,
                rank=i,
                stock_code=str(row["股票代码"]),
                stock_name=str(row["股票简称"]),
                market_cap=float(row["市值"]) if row["市值"] is not None else None,
            )
        )
    return leaders


def get_or_refresh_sw_first_leaders(
    db: DB, *, sector_code: str, top_n: int = 3, force_refresh: bool = False
) -> list[SwLeaderRow]:
    as_of = today_str()
    if not force_refresh:
        cached = db.list_sw_leaders_first(sector_code=sector_code, as_of_date=as_of)
        if cached and len(cached) >= min(1, top_n):
            return cached[:top_n]

    # 获取 sector_name（优先DB缓存；若空则刷新一次一级行业列表）
    sectors = db.list_sw_sectors_first()
    m = {s.code: s.name for s in sectors}
    if sector_code not in m:
        refresh_sw_sectors_first(db)
        sectors = db.list_sw_sectors_first()
        m = {s.code: s.name for s in sectors}
    sector_name = m.get(sector_code)
    if not sector_name:
        return []

    leaders = compute_sw_first_leaders(
        sector_code=sector_code, sector_name=sector_name, top_n=top_n
    )
    db.replace_sw_leaders_first(sector_code=sector_code, as_of_date=as_of, leaders=leaders)
    return leaders


def stock_code_to_exchange(stock_code: str) -> tuple[str, str]:
    """
    将 '600519.SH' -> ('SSE','600519')；'000333.SZ' -> ('SZSE','000333')
    """
    code, suffix = stock_code.split(".", 1)
    if suffix.upper() == "SH":
        return "SSE", code
    return "SZSE", code
