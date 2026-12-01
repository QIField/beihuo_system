# -*- coding:utf-8 -*-
"""
freight_view_web.py —— 运费查看页面路由

页面入口路由，负责渲染页面模板。
实际数据查询 / 更新由 app/api/freight_view_api.py 提供。

说明：
  - 本蓝图会被 app/routes/__init__.py 注册到 common_web_bp（/web 前缀）下
  - 页面模板：templates/freight_view/freight_view_main.html
"""

from flask import Blueprint, render_template
from app.core.permission.decorators import require_page_login

freight_view_web_bp = Blueprint(
    "freight_view_web",
    __name__,
    template_folder="../templates",
    static_folder="../static",
)


@freight_view_web_bp.route("/freight_view")
@require_page_login()
def freight_view():
    """运费查看主页面"""
    return render_template("freight_view/freight_view_main.html")
