# -*- coding:utf-8 -*-
"""
freight_view_dao.py —— 运费查看数据访问层

职责：提供 wms_orders 表的查询 / 更新操作，用于运费查看页面。
使用 SQLAlchemy ORM 方式，遵循项目现有 DAO 风格。
"""

from sqlalchemy import or_, func, Numeric

from app.models.orm_models.wms_orders import WmsOrders


def _apply_keyword(query, keyword):
    """给 query 追加 客户 / 订单号 模糊搜索条件"""
    if keyword:
        like = f"%{keyword}%"
        return query.filter(
            or_(
                WmsOrders.customer.like(like),
                WmsOrders.order_no.like(like),
            )
        )
    return query


def query_orders(session, keyword=None, page=1, limit=20,
                 sort_field=None, sort_order='desc'):
    """
    分页查询订单列表（支持关键字搜索 + 排序）

    :param session: SQLAlchemy Session 对象
    :param keyword: 模糊搜索关键词（客户名称 / 订单号）
    :param page: 页码，从 1 开始
    :param limit: 每页条数
    :param sort_field: 排序字段（None / 'yunfei' / 'amount' / 'created_at'）
    :param sort_order: 排序方向 'asc' / 'desc'
    :return: (当前页数据字典列表, 总条数)
    """
    query = session.query(WmsOrders)
    query = _apply_keyword(query, keyword)

    total = query.count()

    # 排序处理
    sort_column_map = {
        'yunfei': WmsOrders.yunfei,
        'amount': WmsOrders.amount,
        'customer': WmsOrders.customer,
        'order_no': WmsOrders.order_no,
    }
    sort_column = sort_column_map.get(sort_field, WmsOrders.created_at)

    direction = sort_column.asc() if sort_order == 'asc' else sort_column.desc()
    rows = (
        query.order_by(direction, WmsOrders.id.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )

    return [row.to_dict() for row in rows], total


def get_freight_stats(session, keyword=None):
    """
    全局运费统计

    :param session: SQLAlchemy Session 对象
    :param keyword: 与列表查询相同的 keyword
    :return: {"total": N, "pending": N, "freight_sum": float}
    """
    total = _apply_keyword(session.query(WmsOrders), keyword).count()
    pending = _apply_keyword(session.query(WmsOrders), keyword).filter(
        or_(WmsOrders.yunfei.is_(None), WmsOrders.yunfei == '')
    ).count()

    # DB 端 CAST 后 SUM，避免 Python 侧空字符串无法转 float
    sum_query = session.query(
        func.coalesce(
            func.sum(func.cast(WmsOrders.yunfei, Numeric(12, 2))),
            0.0
        )
    ).filter(
        WmsOrders.yunfei.isnot(None),
        WmsOrders.yunfei != '',
    )
    sum_query = _apply_keyword(sum_query, keyword)

    return {
        "total": total,
        "pending": pending,
        "freight_sum": float(sum_query.scalar() or 0.0),
    }


def get_by_id(session, order_id):
    """根据 ID 获取单条订单，返回字典或 None"""
    order = session.query(WmsOrders).filter(WmsOrders.id == order_id).first()
    return order.to_dict() if order else None


def update_freight(session, order_id, yunfei):
    """
    更新单条订单运费金额

    :param yunfei: 'X.XX' 格式字符串 或 None
    :raises ValueError: 订单不存在
    """
    order = session.query(WmsOrders).filter(WmsOrders.id == order_id).first()
    if not order:
        raise ValueError(f"订单不存在: id={order_id}")

    order.yunfei = yunfei
    session.commit()
    session.refresh(order)
    return order.to_dict()
