# -*- coding: utf-8 -*-
"""
CRM 新建产品后的映射扩展 + 重试上传编排模块

职责：
- 接收 CRM 新建的 SUCCESS / EXISTED 结果
- 展开为完整的 (原始记录 → 实际上传 OE) 映射队列
- 应用多映射规则（原厂跳过、最高价去重、全量保留不同 upload_oe）
- 写回主表：UPDATE 原记录 + INSERT 复制行（upload_expand_count 递增）
"""

from collections import defaultdict

from .database import get_db_connection
from app.services.oe_match_service.matcher import batch_match_oe_children
from app.utils.crm_product.crm_productAdd.models import ProcessStatus
from app.utils.logger_config import get_task_logger


logger = get_task_logger('virtual_inventory')

# 需要跳过的品牌（crm_processor 里原厂已卡住，不会走到这里）
ORIGINAL_BRANDS = {'原厂', '原厂国内4s件'}


# ──────────────────────────────────────────────────────────────
# 第一步：从 CRM 新建结果 + oe_children_cache 构建完整映射
# ──────────────────────────────────────────────────────────────

def build_upload_mappings(process_results, company='fsbbr'):
    """
    接收 CRM 新建返回的 ProcessResult 列表，展开为完整映射队列。

    每个原始记录可能扩展出多条映射（命中 CRM 里多个替换号）。

    Args:
        process_results: SUCCESS / EXISTED 的 ProcessResult，
                         每个已挂载 source_id / source_price / source_supplier
        company: 公司代码，用于查 oe_children_cache

    Returns:
        List[dict]，每项 = {
            source_id, source_oe, source_brand, source_price, source_supplier,
            upload_oe, upload_brand,
        }
    """
    if not process_results:
        return []

    # 收集所有原始 OE，批量查 oe_children_cache（全量替换号）
    source_oes = list({r.oe_number for r in process_results})
    oe_children_cache = batch_match_oe_children(company, source_oes)
    logger.info(f"[重试上传] 预查询 {len(source_oes)} 个原始 OE，命中 {len(oe_children_cache)} 个")

    mappings = []

    for result in process_results:
        source_id = getattr(result, 'source_id', None)
        source_price = getattr(result, 'source_price', 0.0) or 0.0
        source_supplier = getattr(result, 'source_supplier', '') or ''
        source_oe = result.oe_number
        source_brand = result.brand or ''

        # 跳过原厂 / 原厂国内4s件（crm_processor 已卡住，不会走到这里）
        if source_brand in ORIGINAL_BRANDS:
            logger.info(f"[跳过原厂] oe={source_oe}, brand={source_brand}")
            continue

        if result.status == ProcessStatus.SUCCESS:
            # 新建成功：只有一个映射，就是新建用的 OE 和品牌
            mappings.append({
                'source_id': source_id,
                'source_oe': source_oe,
                'source_brand': source_brand,
                'source_price': source_price,
                'source_supplier': source_supplier,
                'upload_oe': source_oe,
                'upload_brand': source_brand,
            })

        elif result.status == ProcessStatus.EXISTED:
            # 已存在：取 oe_children_cache 里这个原始 OE 命中的全量替换号
            all_hits = oe_children_cache.get(source_oe, [])
            crm_brand = result.upload_brand or source_brand
            matched_hits = [h for h in all_hits if h[1] == crm_brand]

            if matched_hits:
                # 本地表命中了 → 全量展开（可能多个替换号）
                for hit in matched_hits:
                    hit_oe, hit_brand = hit[0], hit[1]
                    logger.info(
                        f"[映射构建][EXISTED·本地表] source_oe={source_oe} upload_oe={hit_oe} "
                        f"upload_brand={hit_brand} supplier={source_supplier}"
                    )
                    mappings.append({
                        'source_id': source_id,
                        'source_oe': source_oe,
                        'source_brand': source_brand,
                        'source_price': source_price,
                        'source_supplier': source_supplier,
                        'upload_oe': hit_oe,
                        'upload_brand': hit_brand,
                    })
            elif result.upload_oe:
                # 本地表没命中 → fallback 用 ProcessResult 自带的（来自 CRM 接口，实时）
                logger.info(
                    f"[映射构建][EXISTED·CRM接口] source_oe={source_oe} upload_oe={result.upload_oe} "
                    f"upload_brand={result.upload_brand} supplier={source_supplier}  "
                    f"(本地表未命中，fallback CRM 接口)"
                )
                mappings.append({
                    'source_id': source_id,
                    'source_oe': source_oe,
                    'source_brand': source_brand,
                    'source_price': source_price,
                    'source_supplier': source_supplier,
                    'upload_oe': result.upload_oe,
                    'upload_brand': result.upload_brand or crm_brand,
                })
            else:
                continue

    logger.info(f"[重试上传] 构建映射队列 {len(mappings)} 条")
    return mappings


# ──────────────────────────────────────────────────────────────
# 第二步：最高价去重
#   key = (供应商, upload_oe, upload_brand)，同 key 只留最高价
# ──────────────────────────────────────────────────────────────

def dedupe_by_highest_price(mappings):
    """
    多条映射指向同一个 (供应商, upload_oe, upload_brand) 时，只留价格最高的那条。
    不同 upload_oe 的映射互不影响，各保留各的。
    """
    best = {}
    for m in mappings:
        key = (m['source_supplier'], m['upload_oe'], m['upload_brand'])
        price = m['source_price']
        if key not in best or price > best[key]['source_price']:
            if key in best:
                logger.info(
                    f"[最高价选择] supplier={m['source_supplier']} upload_oe={m['upload_oe']} "
                    f"old_price={best[key]['source_price']} new_price={price} 保留最高价"
                )
            best[key] = m
        else:
            logger.info(
                f"[过滤低价] supplier={m['source_supplier']} upload_oe={m['upload_oe']} "
                f"price={price} < existing={best[key]['source_price']} 丢弃"
            )
    result = list(best.values())
    removed = len(mappings) - len(result)
    if removed > 0:
        logger.info(f"[重试上传] 最高价去重：{len(mappings)} → {len(result)} (去除 {removed} 条)")
    return result


# ──────────────────────────────────────────────────────────────
# 第三步：写回主表
#   - 按 source_id 分组
#   - 每组第一条：UPDATE 原记录 upload_oe / upload_brand
#   - 每组其余条：INSERT 复制行，upload_expand_count 从 1 开始递增
# ──────────────────────────────────────────────────────────────

def expand_rows_to_db(mappings, table_name):
    """
    将映射写入指定公司表。

    Args:
        mappings: dedupe 后的完整映射队列
        table_name: 目标表名，如 'virtual_inventory' 或 'virtual_inventory_zhbbr'
    """
    if not mappings:
        logger.info(f"[{table_name}] 无映射可写入")
        return 0, 0

    # 按 source_id 分组
    groups = defaultdict(list)
    for m in mappings:
        groups[m['source_id']].append(m)

    logger.info(f"[{table_name}] 开始写入：{len(groups)} 个 source_id，共 {len(mappings)} 条映射")

    db = get_db_connection()
    updated_count = 0
    inserted_count = 0

    try:
        for source_id, group in groups.items():
            first = group[0]

            # 1) UPDATE 原记录
            update_sql = f"""
                UPDATE {table_name}
                SET upload_oe = %s, upload_brand = %s
                WHERE id = %s
            """
            affected = db.execute_update(
                update_sql,
                (first['upload_oe'], first['upload_brand'], source_id)
            )
            if affected > 0:
                updated_count += 1
                logger.info(
                    f"[UPDATE] id={source_id} source_oe={first['source_oe']} → "
                    f"upload_oe={first['upload_oe']} upload_brand={first['upload_brand']}"
                )
            else:
                logger.warning(f"[UPDATE 0 行] id={source_id} upload_oe={first['upload_oe']}")

            # 2) INSERT 复制行（每条扩展行 upload_expand_count 递增）
            for i, m in enumerate(group[1:], 1):
                insert_sql = f"""
                    INSERT INTO {table_name}
                    (supplier_name, oe_code, brand, price, original_price, expiry_date,
                     warehouse, stock, remark, fetch_time, upload_supplier_name,
                     upload_oe, upload_brand, upload_expand_count)
                    SELECT supplier_name, oe_code, brand, price, original_price, expiry_date,
                           warehouse, stock, remark, fetch_time, upload_supplier_name,
                           %s, %s, %s
                    FROM {table_name}
                    WHERE id = %s
                """
                affected = db.execute_update(
                    insert_sql,
                    (m['upload_oe'], m['upload_brand'], i, source_id)
                )
                if affected > 0:
                    inserted_count += 1
                    logger.info(
                        f"[INSERT 复制] source_id={source_id} expand_count={i} "
                        f"upload_oe={m['upload_oe']} upload_brand={m['upload_brand']}"
                    )
                else:
                    logger.warning(
                        f"[INSERT 0 行] source_id={source_id} upload_oe={m['upload_oe']}"
                    )

    except Exception:
        logger.exception(f"[{table_name}] 写入映射时出错")
    finally:
        db.close()

    logger.info(f"[{table_name}] 写入完成：UPDATE {updated_count} 行, INSERT 复制 {inserted_count} 行")
    return updated_count, inserted_count


# ──────────────────────────────────────────────────────────────
# 主入口：串联三步
# ──────────────────────────────────────────────────────────────

def run_retry_upload_expand(process_results, table_name, company='fsbbr'):
    """
    完整执行映射扩展流程：构建 → 去重 → 写入主表。
    写入完成后，后续由正常的 B2B 上传流程统一扫描上传。

    Args:
        process_results: CRM 新建返回的 SUCCESS / EXISTED ProcessResult 列表
        table_name: 要写的公司表名
        company: 公司代码（用于查 oe_children_cache）

    Returns:
        (updated_count, inserted_count)
    """
    if not process_results:
        logger.info("[重试上传] 无 SUCCESS / EXISTED 结果，跳过")
        return 0, 0

    mappings = build_upload_mappings(process_results, company)
    if not mappings:
        logger.info("[重试上传] 无有效映射，跳过")
        return 0, 0

    mappings = dedupe_by_highest_price(mappings)
    if not mappings:
        logger.info("[重试上传] 去重后无映射，跳过")
        return 0, 0

    return expand_rows_to_db(mappings, table_name)
