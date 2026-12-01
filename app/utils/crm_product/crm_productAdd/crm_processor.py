"""
CRM 产品处理核心逻辑

职责：
- 处理单个 OE（process_single_oe）
- 批量处理 items（process_items）
- 与 CRM 接口交互获取品牌、OE 信息、添加产品等
"""

import time
from typing import Callable, Dict, List, Optional

from .crm_brand_id import get_brand_list
from .crm_get_oe_link import get_oe_link
from .crm_Product_Add import add_product
from .crm_updateView import update_brand_code, update_brand_code_by_oe
from .excel_data_loader import find_brand_by_alias
from .models import ProcessResult, ProcessStatus

from app.services.oe_match_service.matcher import (
    match_oe_children as _match_oe_children,
    batch_match_oe_children as _batch_match_oe_children,
)


CRM_BRAND_INDEX_URL = 'https://crm.gzbbr.com/api/Product.Brand/index'

# 需要 OE + 品牌同时精确匹配的品牌
ORIGINAL_BRANDS = {'原厂', '原厂国内4s件'}


def _retry_request(func: Callable, name: str, max_retries: int = 1):
    """
    带重试的请求包装器
    """
    for i in range(max_retries + 1):
        try:
            return func()
        except Exception as e:
            if i < max_retries:
                print(f"  {name} 请求失败，重试第 {i + 1} 次...")
                time.sleep(1)
            else:
                print(f"  {name} 请求失败: {e}")
                return None
    return None


def _save_result(db_manager, oe_number: str, brand: str, result: ProcessResult):
    """
    保存处理结果到数据库（数据库模式用）
    """
    if db_manager is None:
        return

    try:
        from .db_manager import update_msg_with_processed_result
        # database_mode 模式下传了 skip_update_msg=True 就跳过——
        # 因为 retry_upload / 第二次 B2B 需要靠 update_msg LIKE '%产品数据不存在%' 筛选，
        # 覆盖掉会导致扫不到
        if not getattr(db_manager, 'skip_update_msg', False):
            update_msg_with_processed_result(db_manager, oe_number, brand, _format_result_message(result))
    except Exception as e:
        print(f"更新数据库中 OE号 {oe_number} 和品牌 {brand} 的处理结果时出错: {e}")


def _format_result_message(result: ProcessResult) -> str:
    """
    将 ProcessResult 格式化为旧的字符串消息，兼容数据库模式
    """
    if result.status == ProcessStatus.SUCCESS:
        msg = f"成功 - product_id: {result.product_id}" if result.product_id else f"成功 - {result.message}"
    elif result.status == ProcessStatus.EXISTED:
        msg = f"已存在 - {result.message}"
    else:
        msg = f"失败 - {result.message}"

    if result.brand_code_updated:
        msg += " | brand_code更新成功"

    return msg


def _search_brand_info_by_name(session, headers: dict, brand_name: str) -> Optional[tuple]:
    """
    根据品牌名称从 CRM 查询品牌信息

    Returns:
        (brand_id, 系统品牌名)，未匹配返回 None
    """
    id_response = session.get(
        CRM_BRAND_INDEX_URL,
        params={'l_name_zh': brand_name},
        headers=headers,
        timeout=30
    )
    if id_response.status_code != 200:
        return None

    brand_list = id_response.json().get('data', {}).get('list', [])
    for brand_item in brand_list:
        if brand_item.get('l_name_zh') == brand_name:
            return (brand_item.get('brand_id'), brand_item.get('l_name_zh') or brand_name)
    return None


def _get_brand_id(session, brand: str, use_alias: bool = True) -> Optional[str]:
    """
    根据品牌名称获取品牌 ID，支持别名匹配
    """
    info = _get_brand_info(session, brand, use_alias)
    return info[0] if info else None


def _get_brand_info(session, brand: str, use_alias: bool = True) -> Optional[tuple]:
    """
    根据品牌名称获取品牌信息，支持别名匹配

    Returns:
        (brand_id, 系统品牌名)，未匹配返回 None
    """
    from config import get_auth_headers

    headers = get_auth_headers(session)

    # 直接匹配
    matched = _search_brand_info_by_name(session, headers, brand)
    if matched:
        return matched

    # 别名匹配
    if use_alias:
        corrected_brand = find_brand_by_alias(brand)
        if corrected_brand and corrected_brand != brand:
            return _search_brand_info_by_name(session, headers, corrected_brand)

    return None


def _query_product_list_from_db(company: str, oe_number: str) -> list:
    """
    查 crmapp_compare_summary 按主 OE + 替换号全匹配。
    输出格式：
        [(number, brand_name, product_id, brand_code), ...]

    口径已验证 16/16 OE 与 CRM POST numberlist 接口全字段对齐，
    比原 GET number 实现更准（不漏替换号命中）、更快（零 HTTP 开销）。

    Returns:
        list  空 list 表示无命中（永不返回 None）
    """
    return _match_oe_children(company, oe_number)


def _find_existed_children(oe_number: str, brand: str, product_items: list) -> list:
    """
    查找 OE+品牌已存在于 CRM 中的所有产品条目。

    原厂 / 原厂国内4s件：必须 OE 和品牌同时精确匹配。
    其他品牌：只要品牌名在结果中出现过即视为已存在。

    Returns:
        所有匹配的 (number, brand_name, product_id, brand_code) 元组列表
    """
    if not product_items:
        return []

    if brand in ORIGINAL_BRANDS:
        return [item for item in product_items if item[0] == oe_number and item[1] == brand]

    return [item for item in product_items if item[1] == brand]


def _find_existed_child(oe_number: str, brand: str, product_items: list) -> Optional[tuple]:
    """
    查找 OE+品牌已存在于 CRM 中的第一条产品条目。

    Returns:
        匹配的 (number, brand_name, product_id, brand_code) 元组，不存在返回 None
    """
    children = _find_existed_children(oe_number, brand, product_items)
    return children[0] if children else None


def _is_product_existed_in_crm(oe_number: str, brand: str, product_items: list) -> bool:
    """
    判断 OE+品牌是否已存在于 CRM 中。
    """
    return _find_existed_child(oe_number, brand, product_items) is not None


def _get_oe_info(session, oe_number: str) -> Optional[dict]:
    """
    获取 OE 信息
    """
    return _retry_request(lambda: get_oe_link(oe_number, session), 'get_oe_link')


def _resolve_product_name(oe_number: str, oe_info: dict, product_df) -> Optional[str]:
    """
    解析产品名称：仅使用 CRM 返回
    """
    return oe_info.get('product_name') or None


def _add_product(session, oe_number: str, brand_id: str, product_name: str, oe_info: dict) -> dict:
    """
    调用 CRM 添加产品

    Returns:
        CRM 接口原始响应
    """
    vehicle_name = oe_info.get('vehicle_name', '')
    brand_name = oe_info.get('brand_name', '')

    product_data = {
        'number': oe_number,
        'brand_id': brand_id,
        'l_name_zh': product_name,
        'l_name_zh_store': product_name,
        'cass_oebrand_name': brand_name,
        'l_model_zh': vehicle_name
    }

    return _retry_request(lambda: add_product(product_data, session), 'crmProductAdd')


def process_single_oe(item: dict, product_df, alias_df, db_manager=None, session=None, use_brand_alias: bool = True, company: Optional[str] = None, oe_children_cache: Optional[Dict[str, list]] = None) -> ProcessResult:
    """
    处理单个 OE 号码（核心逻辑）

    Args:
        item: {oe_number, brand, brand_code?, mode}
        product_df: 产品数据 DataFrame
        alias_df: 别名数据 DataFrame（保留兼容，当前未使用）
        db_manager: 数据库管理器（数据库模式用）
        session: 已认证的 CRM session
        use_brand_alias: 是否使用品牌别名映射
        company: 门店代码，必填。用于 DB 路径查存在性（crmapp_compare_summary），
                 口径已验证 16/16 OE 与 CRM POST numberlist 全字段对齐，
                 比原 GET number 实现更准（补替换号命中）、更快（零 HTTP）。
        oe_children_cache: 批量预查询缓存 {oe: [(number, brand_name, product_id, brand_code), ...]}
                            有值时直接取缓存，不再单独查 SQL；None 时回退到单条查询。

    Returns:
        ProcessResult
    """
    assert company, "process_single_oe 必须传 company，用于 DB 路径查存在性"

    oe_number = item['oe_number']
    brand = item['brand']
    brand_code = item.get('brand_code', '')

    # 步骤 1: 获取品牌 ID
    brand_id = _get_brand_id(session, brand, use_alias=use_brand_alias)
    if not brand_id:
        result = ProcessResult(oe_number, ProcessStatus.FAILED, brand=brand, message=f"没有匹配到品牌ID: {brand}")
        _save_result(db_manager, oe_number, brand, result)
        return result

    # 步骤 1.5: 前置存在性校验 —— 优先用批量缓存，无缓存则单条查询
    if oe_children_cache is not None:
        product_items = oe_children_cache.get(oe_number, [])
    else:
        product_items = _query_product_list_from_db(company, oe_number)
    if _is_product_existed_in_crm(oe_number, brand, product_items):
        # 取第一个命中的条目（非原厂可能命中多个替换号，全量映射在上层 retry_upload 模块处理）
        matched = _find_existed_child(oe_number, brand, product_items)
        upload_oe = matched[0] if matched else oe_number
        upload_brand = matched[1] if matched else brand
        result = ProcessResult(
            oe_number, ProcessStatus.EXISTED, brand=brand,
            message='OE和品牌已存在于CRM中',
            upload_oe=upload_oe,
            upload_brand=upload_brand,
            matched_replace_number=upload_oe,
        )
        _save_result(db_manager, oe_number, brand, result)
        return result

    # 步骤 2: 获取 OE 信息
    oe_info = _get_oe_info(session, oe_number)
    if not oe_info:
        result = ProcessResult(oe_number, ProcessStatus.FAILED, brand=brand, message='获取 OE 信息失败')
        _save_result(db_manager, oe_number, brand, result)
        return result

    # 步骤 3: 校验 OE 信息字段（产品名称 > 车型 > 原厂品牌）
    product_name = oe_info.get('product_name', '')
    if not product_name:
        result = ProcessResult(oe_number, ProcessStatus.FAILED, brand=brand, message='未返回产品名称')
        _save_result(db_manager, oe_number, brand, result)
        return result

    vehicle_name = oe_info.get('vehicle_name', '')
    if not vehicle_name:
        result = ProcessResult(oe_number, ProcessStatus.FAILED, brand=brand, message='未返回车型')
        _save_result(db_manager, oe_number, brand, result)
        return result

    brand_name = oe_info.get('brand_name', '')
    if not brand_name:
        result = ProcessResult(oe_number, ProcessStatus.FAILED, brand=brand, message='未返回原厂品牌')
        _save_result(db_manager, oe_number, brand, result)
        return result

    # 步骤 4: 添加产品
    add_response = _add_product(session, oe_number, brand_id, product_name, oe_info)
    if not add_response:
        result = ProcessResult(oe_number, ProcessStatus.FAILED, brand=brand, message='添加产品请求失败')
        _save_result(db_manager, oe_number, brand, result)
        return result

    status = add_response.get('status')
    msg = add_response.get('msg', '')
    product_id = add_response.get('data')

    # 步骤 5: 处理响应结果
    if status == 200:
        result = ProcessResult(
            oe_number, ProcessStatus.SUCCESS, brand=brand,
            product_id=str(product_id), message=msg,
            upload_oe=oe_number, upload_brand=brand,
        )
    elif status == 201:
        if '该物料已关联当前组织' in msg:
            result = ProcessResult(
                oe_number, ProcessStatus.EXISTED, brand=brand,
                product_id=str(product_id) if product_id else None, message=msg,
                upload_oe=oe_number, upload_brand=brand,
            )
        else:
            result = ProcessResult(
                oe_number, ProcessStatus.SUCCESS, brand=brand,
                product_id=str(product_id) if product_id else None, message=msg,
                upload_oe=oe_number, upload_brand=brand,
            )
    else:
        result = ProcessResult(oe_number, ProcessStatus.FAILED, brand=brand, message=msg)
        _save_result(db_manager, oe_number, brand, result)
        return result

    # 步骤 6: 更新 brand_code（三列模式取文件品牌号 / 确认新建取实际更新品牌号）
    if brand_code and result.product_id:
        update_result = update_brand_code(session, result.product_id, brand_code)
        result.brand_code_updated = bool(update_result)

    _save_result(db_manager, oe_number, brand, result)
    return result


def process_items(items: List[dict], product_df, alias_df, session, progress_callback=None, progress_offset: int = 0, total_items: int = None, use_brand_alias: bool = True, company: Optional[str] = None) -> Dict[str, ProcessResult]:
    """
    统一批量处理 items

    Args:
        items: 待处理 item 列表
        product_df: 产品数据 DataFrame
        alias_df: 别名数据 DataFrame
        session: CRM session
        progress_callback: 进度回调函数(current, total, message)
        progress_offset: 进度偏移量（多工作表场景）
        total_items: 总项目数
        use_brand_alias: 是否使用品牌别名映射
        company: 门店代码，有值时内部调用 process_single_oe 时开启 DB 路径查存在性

    Returns:
        {(oe_number, brand): ProcessResult}
    """
    assert company, "process_items 必须传 company，用于 DB 路径查存在性"

    # ── 先批量预查询所有 OE 的存在性缓存（一次 SQL 搞定，N 个 OE → ⌈N/200⌉ 次 SQL）──
    oe_list = list({item['oe_number'] for item in items if item.get('oe_number')})
    oe_children_cache: Dict[str, list] = _batch_match_oe_children(company, oe_list)
    print(f"[批量] 预查询 {len(oe_list)} 个 OE，命中 {len(oe_children_cache)} 个")

    results = {}
    completed = 0
    total = len(items)
    overall_total = total_items if total_items is not None else total

    for item in items:
        oe_number = item['oe_number']
        brand = item['brand']

        try:
            result = process_single_oe(
                item, product_df, alias_df,
                session=session,
                use_brand_alias=use_brand_alias,
                company=company,
                oe_children_cache=oe_children_cache,
            )
            results[(oe_number, brand)] = result
        except Exception as e:
            result = ProcessResult(oe_number, ProcessStatus.FAILED, brand=brand, message=f"处理异常: {e}")
            results[(oe_number, brand)] = result
            print(f"[失败] {oe_number} {brand}: {result.message}")

        completed += 1
        if completed % 10 == 0 or completed == total:
            print(f"进度: {completed}/{total}")

        if progress_callback:
            overall_progress = progress_offset + completed
            progress_callback(overall_progress, overall_total, f"已处理 {completed}/{total}")

    print(f"\n处理完成: {total} 条")
    return results
