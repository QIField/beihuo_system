# -*- coding:utf-8 -*-
"""
freight_view_dao.py —— 运费查看数据访问层

职责：提供 wms_orders 表的查询 / 更新操作，用于运费查看页面。
使用 SQLAlchemy ORM 方式，遵循项目现有 DAO 风格。
"""

from datetime import datetime, timedelta

from sqlalchemy import or_, func, Numeric, and_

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


def _apply_date_range(query, start_date=None, end_date=None):
    """
    给 query 追加 created_at 日期范围过滤。

    - start_date / end_date 均为 'yyyy-MM-dd' 字符串
    - end_date 会 +1 天，用 created_at < next_day 保证包含结束日的全天
    """
    if not start_date and not end_date:
        return query

    conditions = []
    if start_date:
        try:
            start_dt = datetime.strptime(start_date, '%Y-%m-%d')
            conditions.append(WmsOrders.created_at >= start_dt)
        except ValueError:
            pass
    if end_date:
        try:
            end_dt = datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)
            conditions.append(WmsOrders.created_at < end_dt)
        except ValueError:
            pass

    if conditions:
        query = query.filter(and_(*conditions))
    return query


def query_orders(session, keyword=None, page=1, limit=20,
                 sort_field=None, sort_order='desc',
                 start_date=None, end_date=None):
    """
    分页查询订单列表（支持关键字搜索 + 排序 + 日期范围）

    :param session: SQLAlchemy Session 对象
    :param keyword: 模糊搜索关键词（客户名称 / 订单号）
    :param page: 页码，从 1 开始
    :param limit: 每页条数
    :param sort_field: 排序字段（None / 'yunfei' / 'amount' / 'created_at'）
    :param sort_order: 排序方向 'asc' / 'desc'
    :param start_date: 创建日期起始（'yyyy-MM-dd'）
    :param end_date: 创建日期结束（'yyyy-MM-dd'）
    :return: (当前页数据字典列表, 总条数)
    """
    query = session.query(WmsOrders)
    query = _apply_keyword(query, keyword)
    query = _apply_date_range(query, start_date, end_date)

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


def get_freight_stats(session, keyword=None, start_date=None, end_date=None):
    """
    全局运费统计

    :param session: SQLAlchemy Session 对象
    :param keyword: 与列表查询相同的 keyword
    :param start_date: 创建日期起始
    :param end_date: 创建日期结束
    :return: {"total": N, "pending": N, "freight_sum": float}
    """
    base = _apply_date_range(
        _apply_keyword(session.query(WmsOrders), keyword),
        start_date, end_date,
    )
    total = base.count()
    pending = base.filter(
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
    sum_query = _apply_date_range(sum_query, start_date, end_date)

    return {
        "total": total,
        "pending": pending,
        "freight_sum": float(sum_query.scalar() or 0.0),
    }


def get_by_id(session, order_id):
    """根据 ID 获取单条订单，返回字典或 None"""
    order = session.query(WmsOrders).filter(WmsOrders.id == order_id).first()
    return order.to_dict() if order else None


def _get_or_raise(session, order_id):
    """内部工具：按 ID 取订单，不存在抛 ValueError"""
    order = session.query(WmsOrders).filter(WmsOrders.id == order_id).first()
    if not order:
        raise ValueError(f"订单不存在: id={order_id}")
    return order


def update_freight(session, order_id, yunfei):
    """
    更新单条订单运费金额

    :param yunfei: 'X.XX' 格式字符串 或 None
    :raises ValueError: 订单不存在
    """
    order = _get_or_raise(session, order_id)
    order.yunfei = yunfei
    session.commit()
    session.refresh(order)
    return order.to_dict()


def verify_order(session, order_id):
    """
    核销订单（将 verification 置为 1）

    :raises ValueError: 订单不存在
    """
    order = _get_or_raise(session, order_id)
    order.verification = 1
    session.commit()
    session.refresh(order)
    return order.to_dict()
