# -*- coding:utf-8 -*-
# @Time    : 2026/10/28
# @Author  : xingkongtub
# @Project : beihuo_system
# @File    : matcher.py

"""
oe-only 匹配逻辑（复刻自采购历史比对 query_compare_summary_rows 重构版）

匹配规则（不区分品牌，两条路径均为全等比对）：
- 主OE：crmapp_compare_summary.oe == oe
- 替换号：replace_number 按中英文逗号拆分后包含 oe

CRM 侧对应"直接命中"：number == oe 或 oe ∈ display_number。
注意：CRM numberlist 接口按产品组返回，组内兄弟产品与 oe 无直接号关系，
不属于匹配结果（线上实测：直接命中口径与数据库匹配 20/20 一致）。
"""

import re
from typing import Dict, List

import pymysql

from app.utils.database_connection import get_db_connection
from app.utils.replace_number.crm_api_client import search_products_by_numberlist


def split_numbers(replace_number) -> List[str]:
    """替换号串按中英文逗号拆分，逐个去首尾空格，去空"""
    if not replace_number:
        return []
    return [n.strip() for n in re.split(r'[，,]', str(replace_number)) if n.strip()]


def _query_oe_rows(company: str, oe: str, select_cols: str = "product_id, oe, brand, replace_number") -> List[Dict]:
    """
    公共：按 oe SQL 粗筛 + Python 精滤 crmapp_compare_summary 行

    - SQL 粗筛（oe 相等 OR replace_number LIKE）缩小范围
    - Python 精滤（主OE全等 / 替换号拆分全等）消除子串误命中
    - 不做 product_id 去重（上层按需处理）

    Returns:
        [dict, ...]  每行含 select_cols 指定的字段
    """
    conn = get_db_connection()
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cursor:
            cursor.execute(
                f"SELECT {select_cols} FROM crmapp_compare_summary "
                "WHERE company = %s AND (oe = %s OR replace_number LIKE %s)",
                (company, oe, f"%{oe}%"),
            )
            rows = cursor.fetchall()
    finally:
        conn.close()

    return [
        row for row in rows
        if (row.get('oe') or '').strip() == oe
        or oe in split_numbers(row.get('replace_number'))
    ]


def match_oe_rows(company: str, oe: str) -> List[Dict]:
    """
    数据库侧：只按 oe 匹配 crmapp_compare_summary，返回命中行
    """
    return _query_oe_rows(company, oe)


def match_oe_product_ids(company: str, oe: str) -> List[str]:
    """数据库侧匹配行的 product_id 列表"""
    return [str(row.get('product_id') or '').strip()
            for row in match_oe_rows(company, oe)
            if str(row.get('product_id') or '').strip()]


# ──────────────────────────────────────────────────────────────
# 批量查询路径（一个 SQL 查多 OE，Python 侧精滤）
# ──────────────────────────────────────────────────────────────

# 单条 SQL 中最多容纳的 OE 数（超过则分批，避免 REGEXP 过长）
_BATCH_OE_SIZE = 200


def batch_match_oe_children(company: str, oe_list: List[str]) -> Dict[str, List[tuple]]:
    """
    批量版本：一次 SQL 查多 OE，返回按 oe 分组的匹配结果

    口径与单条 match_oe_children 完全一致：
        - 主 OE 全等 → oe IN (...)
        - 替换号拆分全等 → replace_number REGEXP oe1|oe2|... + Python 精滤
        - 同 product_id 去重（每个 oe 独立去重）

    Returns:
        {
            'OE1': [(number, brand_name, product_id, brand_code), ...],
            'OE2': [...],
            ...
        }
        无命中的 oe 不会出现在 dict 中（调用方按需 .get(oe, [])）
    """
    # 去重 + 去空 + 排序（让同一 oe 出现在同一批）
    cleaned_oes = sorted({str(oe).strip() for oe in oe_list if str(oe).strip()})
    if not cleaned_oes:
        return {}

    # 分批查询，每批最多 _BATCH_OE_SIZE 个 OE
    conn = get_db_connection()
    all_rows: List[Dict] = []
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cursor:
            for batch_start in range(0, len(cleaned_oes), _BATCH_OE_SIZE):
                batch_oes = cleaned_oes[batch_start:batch_start + _BATCH_OE_SIZE]

                # oe IN (...) —— 主 OE 全等路径
                in_placeholders = ','.join(['%s'] * len(batch_oes))
                # replace_number REGEXP —— 替换号路径（escape 特殊字符）
                escaped_oes = [re.escape(oe) for oe in batch_oes]
                regex_pattern = '|'.join(escaped_oes)

                sql = (
                    "SELECT product_id, oe, brand, replace_number, brand_code "
                    "FROM crmapp_compare_summary "
                    f"WHERE company = %s "
                    f"AND (oe IN ({in_placeholders}) OR replace_number REGEXP %s)"
                )
                params = [company, *batch_oes, regex_pattern]
                cursor.execute(sql, params)
                all_rows.extend(cursor.fetchall())
    finally:
        conn.close()

    # Python 精滤 + 按 oe 分组 + product_id 去重
    result: Dict[str, List[tuple]] = {}
    seen_by_oe: Dict[str, set] = {}  # {oe: {product_id, ...}}

    for row in all_rows:
        row_oe = (row.get('oe') or '').strip()
        row_replace_numbers = split_numbers(row.get('replace_number'))
        pid = str(row.get('product_id') or '').strip()

        # 找出这个 row 匹配了哪些输入 OE
        for oe in cleaned_oes:
            hit = (row_oe == oe) or (oe in row_replace_numbers)
            if not hit:
                continue

            # product_id 去重
            seen = seen_by_oe.setdefault(oe, set())
            if pid in seen:
                continue
            seen.add(pid)

            result.setdefault(oe, []).append((
                row_oe,
                str(row.get('brand') or '').strip(),
                pid,
                str(row.get('brand_code') or '').strip(),
            ))

    return result


# ──────────────────────────────────────────────────────────────
# 原单条查询路径（保持不变，向后兼容）
# ──────────────────────────────────────────────────────────────

def match_oe_children(company: str, oe: str) -> List[tuple]:
    """
    数据库侧：按 oe 匹配 crmapp_compare_summary，返回与 CRM Product.Product/list 同构的元组列表

    等价于 crm_processor._query_product_list 的返回格式，可直接替换：
        [(number, brand_name, product_id, brand_code), ...]
        number      = 产品主编号  (DB.oe)
        brand_name  = 品牌名称    (DB.brand)
        product_id  = 产品 ID     (DB.product_id)
        brand_code  = 品牌编码    (DB.brand_code)

    匹配口径（与 CRM 接口的直接命中完全对齐，16/16 OE 已验证）：
        - 行主 OE 全等  →  等价 CRM child.number == oe
        - 行 replace_number 拆分后全等  →  等价 oe ∈ child.display_number
        - 同 product_id 去重

    Returns:
        list[tuple]  空 list 表示无命中（永不返回 None）
    """
    rows = _query_oe_rows(
        company, oe,
        select_cols="product_id, oe, brand, replace_number, brand_code",
    )
    seen = set()
    result = []
    for row in rows:
        pid = str(row.get('product_id') or '').strip()
        if pid in seen:
            continue
        seen.add(pid)
        result.append((
            (row.get('oe') or '').strip(),             # number
            str(row.get('brand') or '').strip(),       # brand_name
            pid,                                         # product_id
            str(row.get('brand_code') or '').strip(),   # brand_code
        ))
    return result


def crm_direct_hits(company: str, oe: str) -> List[Dict]:
    """
    CRM 侧：numberlist 搜索结果中与 oe 直接命中的产品

    直接命中 = child.number == oe 或 oe 出现在 child.display_number 中

    Returns:
        [{'product_id', 'number', 'brand_name'}, ...]
    """
    api_data = search_products_by_numberlist(company, oe)
    hits = []
    if not api_data:
        return hits

    for group in api_data.get('data', []):
        for child in group.get('child', []):
            hit = str(child.get('number', '')).strip() == oe
            if not hit:
                for item in child.get('display_number') or []:
                    if isinstance(item, dict) and str(item.get('number', '')).strip() == oe:
                        hit = True
                        break
            if hit:
                hits.append({
                    'product_id': str(child.get('product_id', '')),
                    'number': str(child.get('number', '')).strip(),
                    'brand_name': str(child.get('brand_name', '')).strip(),
                })
    return hits


def compare_oe_with_crm(company: str, oe: str) -> Dict:
    """
    对比数据库匹配与 CRM 直接命中的 product_id 差异

    Returns:
        {'db_ids', 'crm_ids', 'extra', 'missing'}
        extra: 数据库多出（db - crm）；missing: 数据库缺少（crm - db）
    """
    db_ids = set(match_oe_product_ids(company, oe))
    crm_ids = {h['product_id'] for h in crm_direct_hits(company, oe) if h['product_id']}
    return {
        'db_ids': sorted(db_ids),
        'crm_ids': sorted(crm_ids),
        'extra': sorted(db_ids - crm_ids),
        'missing': sorted(crm_ids - db_ids),
    }
