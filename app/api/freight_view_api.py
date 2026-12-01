# -*- coding:utf-8 -*-
"""
freight_view_api.py —— 运费查看 API

职责：
  1. 提供运费查看页面的后端接口（查询列表、更新运费）
  2. 所有接口统一使用 JSON 响应格式

说明：
  - 页面路由放在 app/routes/freight_view_web.py
  - 本文件由 app/api/__init__.py 注册到 /new/api 主蓝图下
"""

from flask import Blueprint, request, jsonify

from app.core.permission.decorators import require_authentication
from app.services import freight_view_service


freight_view_bp = Blueprint(
    "freight_view",
    __name__,
    url_prefix="/freight_view",
)


@freight_view_bp.route("/list", methods=["GET"])
@require_authentication()
def freight_view_list_api():
    """
    运费查看 - 订单列表查询

    请求参数：
      - keyword: 模糊搜索（客户名称 / 订单号）
      - page: 页码，默认 1
      - limit: 每页条数，默认 20
      - sort_field: 排序字段（yunfei / amount / customer / order_no / created_at）
      - sort_order: 排序方向（asc / desc），默认 desc

    返回：
      {
        "code": 200,
        "msg": "查询成功",
        "data": {
          "list": [{id, customer, order_no, photos, yunfei, amount, ...}, ...],
          "total": N,
          "page": N,
          "limit": N
        }
      }
    """
    try:
        keyword = request.args.get("keyword", "").strip()
        page = request.args.get("page", 1, type=int)
        limit = request.args.get("limit", 20, type=int)
        sort_field = request.args.get("sort_field", "").strip() or None
        sort_order = request.args.get("sort_order", "desc").strip().lower()
        if sort_order not in ("asc", "desc"):
            sort_order = "desc"

        start_date = request.args.get("start_date", "").strip() or None
        end_date = request.args.get("end_date", "").strip() or None

        data = freight_view_service.get_order_list(
            keyword=keyword,
            page=page,
            limit=limit,
            sort_field=sort_field,
            sort_order=sort_order,
            start_date=start_date,
            end_date=end_date,
        )

        return jsonify({"code": 200, "msg": "查询成功", "data": data})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"查询订单列表失败: {str(e)}", "data": None})


@freight_view_bp.route("/detail", methods=["GET"])
@require_authentication()
def freight_view_detail_api():
    """
    运费查看 - 订单详情查询

    请求参数：
      - id: 订单主键 ID（必填）

    返回：
      {
        "code": 200,
        "msg": "查询成功",
        "data": {id, customer, order_no, photos, yunfei, amount, ...}
      }
    """
    try:
        order_id = request.args.get("id", type=int)
        if not order_id:
            return jsonify({"code": 400, "msg": "参数错误：id 必填", "data": None})

        data = freight_view_service.get_order_detail(order_id)
        if not data:
            return jsonify({"code": 404, "msg": "订单不存在", "data": None})

        return jsonify({"code": 200, "msg": "查询成功", "data": data})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"查询订单详情失败: {str(e)}", "data": None})


@freight_view_bp.route("/update", methods=["POST"])
@require_authentication()
def freight_view_update_api():
    """
    运费查看 - 更新运费金额

    请求体（JSON）：
      {
        "id": 123,        // 订单主键 ID（必填）
        "yunfei": 50.00   // 运费金额（必填，数字或空/null 表示清空）
      }

    返回：
      {
        "code": 200,
        "msg": "更新成功",
        "data": {...更新后的订单字典}
      }
    """
    try:
        payload = request.get_json(silent=True) or {}
        order_id = payload.get("id")
        yunfei = payload.get("yunfei")

        data = freight_view_service.update_order_freight(order_id, yunfei)
        return jsonify({"code": 200, "msg": "更新成功", "data": data})
    except ValueError as e:
        return jsonify({"code": 400, "msg": str(e), "data": None})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"更新运费失败: {str(e)}", "data": None})


@freight_view_bp.route("/verify", methods=["POST"])
@require_authentication()
def freight_view_verify_api():
    """
    运费查看 - 核销订单

    请求体（JSON）：
      {
        "id": 123   // 订单主键 ID（必填）
      }

    返回：
      {
        "code": 200,
        "msg": "核销成功",
        "data": {...更新后的订单字典}
      }
    """
    try:
        payload = request.get_json(silent=True) or {}
        order_id = payload.get("id")
        if not order_id:
            return jsonify({"code": 400, "msg": "参数错误：id 必填", "data": None})

        data = freight_view_service.verify_order(order_id)
        return jsonify({"code": 200, "msg": "核销成功", "data": data})
    except ValueError as e:
        return jsonify({"code": 400, "msg": str(e), "data": None})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"核销失败: {str(e)}", "data": None})
