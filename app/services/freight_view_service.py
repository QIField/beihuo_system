# -*- coding:utf-8 -*-
"""
freight_view_service.py —— 运费查看业务层

职责：
  1. 提供运费查看页面的业务逻辑（查询、更新运费金额）
  2. 所有数据库操作通过 orm_session 上下文管理器，保持事务一致性

说明：
  - DAO 层：app/dao/freight_view_dao.py
  - API 层：app/api/freight_view_api.py
  - 页面路由：app/routes/freight_view_web.py
"""

from app.dao import freight_view_dao
from app.utils.orm.session import orm_session

_MAX_LIMIT = 500


def get_order_list(keyword="", page=1, limit=20, sort_field=None, sort_order='desc',
                   start_date=None, end_date=None):
    """
    分页查询订单列表（用于运费查看表格）

    返回字段：customer, order_no, photos, yunfei(运费), amount(订单金额),
              以及 id, order_date, status, ship_date 等辅助字段

    :param keyword: 客户名称 / 订单号 模糊搜索
    :param page: 页码，默认 1
    :param limit: 每页条数，默认 20，上限 500
    :param sort_field: 排序字段
    :param sort_order: 排序方向 'asc' / 'desc'
    :param start_date: 创建日期起始（'yyyy-MM-dd'）
    :param end_date: 创建日期结束（'yyyy-MM-dd'）
    :return: {"list": [...], "total": N, "page": N, "limit": N}
    """
    page = page if page and page > 0 else 1
    limit = limit if limit and limit > 0 else 20
    limit = min(limit, _MAX_LIMIT)

    with orm_session() as session:
        rows, total = freight_view_dao.query_orders(
            session,
            keyword=keyword,
            page=page,
            limit=limit,
            sort_field=sort_field,
            sort_order=sort_order,
            start_date=start_date,
            end_date=end_date,
        )
        stats = freight_view_dao.get_freight_stats(
            session, keyword=keyword,
            start_date=start_date, end_date=end_date,
        )

    return {
        "list": rows,
        "total": total,
        "page": page,
        "limit": limit,
        "stats": stats,
    }


def update_order_freight(order_id, yunfei):
    """
    更新单条订单的运费金额

    :param order_id: 订单主键 ID
    :param yunfei: 运费金额（float 或 None）
    :return: 更新后的订单字典
    :raises ValueError: 订单不存在时
    """
    if order_id is None:
        raise ValueError("订单 ID 不能为空")

    # None / 空字符串 → 清空运费（存 None 让数据库为 NULL）
    if yunfei is None or yunfei == '':
        freight_value = None
    else:
        try:
            # 统一存成 'X.XX' 字符串格式，与 amount 字段保持一致
            freight_value = f"{float(yunfei):.2f}"
        except (ValueError, TypeError):
            raise ValueError(f"运费金额格式错误: {yunfei}")

    with orm_session() as session:
        updated = freight_view_dao.update_freight(session, order_id, freight_value)

    return updated


def get_order_detail(order_id):
    """
    根据 ID 获取订单详情

    :param order_id: 订单主键 ID
    :return: 订单字典 或 None
    """
    with orm_session() as session:
        return freight_view_dao.get_by_id(session, order_id)


def verify_order(order_id):
    """
    核销订单（将 verification 置为 1）

    :param order_id: 订单主键 ID
    :return: 更新后的订单字典
    :raises ValueError: 订单不存在时
    """
    if order_id is None:
        raise ValueError("订单 ID 不能为空")

    with orm_session() as session:
        return freight_view_dao.verify_order(session, order_id)
