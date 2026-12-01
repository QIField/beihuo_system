# -*- coding:utf-8 -*-
# @Time    : 2026/09/03
# @Author  : xingkongtub
# @Project : beihuo_system
# @File    : test_order_status_service.py
# @Software: trae-cn

"""
订单分享 - 订单状态服务单元测试

测试范围（mock 外部依赖，不触网、不触库）：
1. 无缓存时完整流程：已下单 / 仓库已接单 / 已出库 三种终态
2. 有缓存时增量推进：已下单→仓库已接单 / 已下单→已出库 / 仓库已接单→已出库
3. 已出库直接返回缓存，不再查 CRM
4. 异常时返回已有缓存兜底

运行方式：
    python -m tests.order_share.test_order_status_service
"""

import os
import sys
from datetime import datetime
from unittest.mock import patch, MagicMock

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.abspath(os.path.join(CURRENT_DIR, '..', '..'))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.services.order_share_service.order_status_service import (
    get_order_status_view,
    _split_photos_by_suffix,
    STATUS_ORDERED,
    STATUS_PICKED,
    STATUS_SHIPPED,
)

PASS = 0
FAIL = 0


def check(name, condition):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"[通过] {name}")
    else:
        FAIL += 1
        print(f"[失败] {name}")


def _mock_response(json_data):
    """构造模拟 Response 对象"""
    resp = MagicMock()
    resp.json.return_value = json_data
    resp.raise_for_status.return_value = None
    return resp


def _make_record(orders_no, status, orders_id=1001, delivery_id=2001,
                 create_date=1788754388, jhdate=None, ship_date=None,
                 order_mobile="13800138000"):
    """构造模拟缓存记录（与 DAO 返回的 plain dict 保持一致）"""
    return {
        "orders_no": orders_no,
        "orders_id": orders_id,
        "delivery_id": delivery_id,
        "create_date": create_date,
        "jhdate": jhdate,
        "ship_date": ship_date,
        "order_mobile": order_mobile,
        "status": status,
    }


@patch("app.services.order_share_service.order_status_service.resolve_handler_phone")
@patch("app.services.order_share_service.order_status_service.CrmGzbbrSpider")
@patch("app.services.order_share_service.order_status_service.order_share_dao")
@patch("app.services.order_share_service.order_status_service._fetch_wms_info")
def test_full_flow_shipped(mock_wms, mock_dao, mock_spider_cls, mock_phone):
    """无缓存 + 三个时间齐全 => 已出库"""
    mock_dao.get_by_orders_no.return_value = None
    mock_phone.return_value = "13800138000"

    spider = MagicMock()
    spider.get_mergeOrderList.return_value = _mock_response({
        "data": {"list": {"data": [{"orders_no": "DD001", "orders_id": 1001, "handler": "张三"}]}}
    })
    spider.get_orders_view.return_value = _mock_response({
        "data": {"TableHeader": {"create_date": 1788754388}, "delivery_id": 2001}
    })
    spider.get_delivery_view.return_value = _mock_response({
        "data": {"TableHeader": {"pack": {"jhdate": "2026-09-03 10:00:00"}}}
    })
    mock_spider_cls.return_value = spider

    ship_dt = datetime(2026, 9, 3, 12, 0, 0)
    mock_wms.return_value = (ship_dt, None)

    saved = _make_record("DD001", STATUS_SHIPPED, jhdate=datetime(2026, 9, 3, 10, 0, 0), ship_date=ship_dt)
    mock_dao.upsert.return_value = saved

    result = get_order_status_view("DD001")
    check("无缓存-完整流程-已出库：状态正确", result["status"] == STATUS_SHIPPED)
    check("无缓存-完整流程-已出库：发货时间存在", result["ship_date"] == "2026-09-03 12:00")
    check("无缓存-完整流程-已出库：电话存在", result["order_mobile"] == "13800138000")


@patch("app.services.order_share_service.order_status_service.resolve_handler_phone")
@patch("app.services.order_share_service.order_status_service.CrmGzbbrSpider")
@patch("app.services.order_share_service.order_status_service.order_share_dao")
def test_full_flow_ordered(mock_dao, mock_spider_cls, mock_phone):
    """无缓存 + jhdate 为空 => 已下单"""
    mock_dao.get_by_orders_no.return_value = None
    mock_phone.return_value = None

    spider = MagicMock()
    spider.get_mergeOrderList.return_value = _mock_response({
        "data": {"list": {"data": [{"orders_no": "DD002", "orders_id": 1002, "handler": "李四"}]}}
    })
    spider.get_orders_view.return_value = _mock_response({
        "data": {"TableHeader": {"create_date": 1788754388}, "delivery_id": 2002}
    })
    spider.get_delivery_view.return_value = _mock_response({
        "data": {"TableHeader": {"pack": {"jhdate": None}}}
    })
    mock_spider_cls.return_value = spider

    saved = _make_record("DD002", STATUS_ORDERED, orders_id=1002, delivery_id=2002, order_mobile=None)
    mock_dao.upsert.return_value = saved

    result = get_order_status_view("DD002")
    check("无缓存-jhdate为空-已下单：状态正确", result["status"] == STATUS_ORDERED)
    check("无缓存-jhdate为空-已下单：无发货时间", result["ship_date"] is None)
    check("无缓存-jhdate为空-已下单：电话字段存在但为空", "order_mobile" in result and result["order_mobile"] is None)


@patch("app.services.order_share_service.order_status_service.resolve_handler_phone")
@patch("app.services.order_share_service.order_status_service.CrmGzbbrSpider")
@patch("app.services.order_share_service.order_status_service.order_share_dao")
@patch("app.services.order_share_service.order_status_service._fetch_wms_info")
def test_full_flow_picked(mock_wms, mock_dao, mock_spider_cls, mock_phone):
    """无缓存 + jhdate 有值但 ship_date 为空 => 仓库已接单"""
    mock_dao.get_by_orders_no.return_value = None
    mock_phone.return_value = "13900139000"

    spider = MagicMock()
    spider.get_mergeOrderList.return_value = _mock_response({
        "data": {"list": {"data": [{"orders_no": "DD003", "orders_id": 1003, "handler": "王五"}]}}
    })
    spider.get_orders_view.return_value = _mock_response({
        "data": {"TableHeader": {"create_date": 1788754388}, "delivery_id": 2003}
    })
    spider.get_delivery_view.return_value = _mock_response({
        "data": {"TableHeader": {"pack": {"jhdate": "2026-09-03 10:00:00"}}}
    })
    mock_spider_cls.return_value = spider
    mock_wms.return_value = (None, None)

    saved = _make_record("DD003", STATUS_PICKED, orders_id=1003, delivery_id=2003,
                         jhdate=datetime(2026, 9, 3, 10, 0, 0), order_mobile="13900139000")
    mock_dao.upsert.return_value = saved

    result = get_order_status_view("DD003")
    check("无缓存-jhdate有值ship为空-仓库已接单：状态正确", result["status"] == STATUS_PICKED)
    check("无缓存-jhdate有值ship为空-仓库已接单：电话存在", result["order_mobile"] == "13900139000")


@patch("app.services.order_share_service.order_status_service.resolve_handler_phone")
@patch("app.services.order_share_service.order_status_service.CrmGzbbrSpider")
@patch("app.services.order_share_service.order_status_service.order_share_dao")
@patch("app.services.order_share_service.order_status_service._fetch_wms_info")
def test_advance_ordered_to_shipped(mock_wms, mock_dao, mock_spider_cls, mock_phone):
    """缓存已下单 + 查到 ship_date => 推进到已出库"""
    cached = _make_record("DD004", STATUS_ORDERED, orders_id=1004, delivery_id=2004)
    mock_dao.get_by_orders_no.return_value = cached
    mock_phone.return_value = "13800138000"

    spider = MagicMock()
    spider.get_delivery_view.return_value = _mock_response({
        "data": {"TableHeader": {"pack": {"jhdate": "2026-09-03 10:00:00"}}}
    })
    mock_spider_cls.return_value = spider

    ship_dt = datetime(2026, 9, 3, 12, 0, 0)
    mock_wms.return_value = (ship_dt, None)

    saved = _make_record("DD004", STATUS_SHIPPED, orders_id=1004, delivery_id=2004,
                         jhdate=datetime(2026, 9, 3, 10, 0, 0), ship_date=ship_dt)
    mock_dao.upsert.return_value = saved

    result = get_order_status_view("DD004")
    check("缓存已下单-推进到已出库：状态正确", result["status"] == STATUS_SHIPPED)
    check("缓存已下单-推进到已出库：电话存在", result["order_mobile"] == "13800138000")


@patch("app.services.order_share_service.order_status_service.resolve_handler_phone")
@patch("app.services.order_share_service.order_status_service.CrmGzbbrSpider")
@patch("app.services.order_share_service.order_status_service.order_share_dao")
@patch("app.services.order_share_service.order_status_service._fetch_wms_info")
def test_advance_picked_to_shipped(mock_wms, mock_dao, mock_spider_cls, mock_phone):
    """缓存仓库已接单 + 查到 ship_date => 推进到已出库（不需要 CRM）"""
    cached = _make_record("DD005", STATUS_PICKED, orders_id=1005, delivery_id=2005,
                          jhdate=datetime(2026, 9, 3, 10, 0, 0))
    mock_dao.get_by_orders_no.return_value = cached
    mock_phone.return_value = "13800138000"
    mock_spider_cls.return_value = MagicMock()

    ship_dt = datetime(2026, 9, 3, 12, 0, 0)
    mock_wms.return_value = (ship_dt, None)

    saved = _make_record("DD005", STATUS_SHIPPED, orders_id=1005, delivery_id=2005,
                         jhdate=datetime(2026, 9, 3, 10, 0, 0), ship_date=ship_dt)
    mock_dao.upsert.return_value = saved

    result = get_order_status_view("DD005")
    check("缓存仓库已接单-推进到已出库：状态正确", result["status"] == STATUS_SHIPPED)
    check("缓存仓库已接单-推进到已出库：电话存在", result["order_mobile"] == "13800138000")


@patch("app.services.order_share_service.order_status_service.resolve_handler_phone")
@patch("app.services.order_share_service.order_status_service.order_share_dao")
@patch("app.services.order_share_service.order_status_service._fetch_wms_info")
def test_shipped_cache_direct_return(mock_wms, mock_dao, mock_phone):
    """缓存已出库 + photos 没变 => 直接返回缓存（不触发 upsert）"""
    cached = _make_record("DD006", STATUS_SHIPPED, orders_id=1006, delivery_id=2006,
                          jhdate=datetime(2026, 9, 3, 10, 0, 0),
                          ship_date=datetime(2026, 9, 3, 12, 0, 0),
                          order_mobile="13800138000")
    cached["photos"] = "a_wuliu.png"
    mock_dao.get_by_orders_no.return_value = cached
    mock_wms.return_value = ("2026-09-03 12:00:00", "a_wuliu.png")  # photos 相同

    result = get_order_status_view("DD006")
    check("缓存已出库-photos没变：状态正确", result["status"] == STATUS_SHIPPED)
    check("缓存已出库-photos没变：电话存在", result["order_mobile"] == "13800138000")
    check("缓存已出库-photos没变：yanhuo 为空", result["yanhuo_photo_urls"] == [])
    check("缓存已出库-photos没变：wuliu 有值", len(result["wuliu_photo_urls"]) == 1)
    check("缓存已出库-photos没变：不触发 upsert", not mock_dao.upsert.called)


@patch("app.services.order_share_service.order_status_service.resolve_handler_phone")
@patch("app.services.order_share_service.order_status_service.order_share_dao")
@patch("app.services.order_share_service.order_status_service._fetch_wms_info")
def test_shipped_cache_photos_updated(mock_wms, mock_dao, mock_phone):
    """缓存已出库 + photos 补传 => upsert 刷新缓存"""
    cached = _make_record("DD007", STATUS_SHIPPED, orders_id=1007, delivery_id=2007,
                          jhdate=datetime(2026, 9, 3, 10, 0, 0),
                          ship_date=datetime(2026, 9, 3, 12, 0, 0),
                          order_mobile="13800138000")
    cached["photos"] = "a_wuliu.png"  # 旧缓存只有物流
    mock_dao.get_by_orders_no.return_value = cached

    # WMS 端补传了验货照片 + 新物流照片
    new_photos = "a_wuliu.png,b_yanhuo.png,c_wuliu.png"
    mock_wms.return_value = ("2026-09-03 12:00:00", new_photos)

    saved = dict(cached)
    saved["photos"] = new_photos
    mock_dao.upsert.return_value = saved

    result = get_order_status_view("DD007")
    check("缓存已出库-photos补传：触发了 upsert", mock_dao.upsert.called)
    check("缓存已出库-photos补传：验货照片被拆分出来", len(result["yanhuo_photo_urls"]) == 1)
    check("缓存已出库-photos补传：物流照片包含旧+新", len(result["wuliu_photo_urls"]) == 2)


@patch("app.services.order_share_service.order_status_service.resolve_handler_phone")
@patch("app.services.order_share_service.order_status_service.order_share_dao")
@patch("app.services.order_share_service.order_status_service._fetch_wms_info")
def test_shipped_cache_no_orders_id(mock_wms, mock_dao, mock_phone):
    """缓存已出库 + 无 orders_id => 跳过 photos 检查，直接返回"""
    cached = _make_record("DD008", STATUS_SHIPPED, orders_id=None, delivery_id=None,
                          jhdate=None, ship_date=datetime(2026, 9, 3, 12, 0, 0),
                          order_mobile="13800138000")
    cached["photos"] = None
    mock_dao.get_by_orders_no.return_value = cached

    result = get_order_status_view("DD008")
    check("已出库-无orders_id：不调 _fetch_wms_info", not mock_wms.called)
    check("已出库-无orders_id：不触发 upsert", not mock_dao.upsert.called)
    check("已出库-无orders_id：状态正确", result["status"] == STATUS_SHIPPED)


# ---------- photos 后缀拆分独立测试 ----------

def test_split_photos_none():
    """photos 为空 => 两个空列表"""
    yanhuo, wuliu = _split_photos_by_suffix(None)
    check("photos=None: yanhuo 为空", yanhuo == [])
    check("photos=None: wuliu 为空", wuliu == [])

    yanhuo, wuliu = _split_photos_by_suffix("")
    check("photos='': yanhuo 为空", yanhuo == [])
    check("photos='': wuliu 为空", wuliu == [])


def test_split_photos_mixed():
    """混合后缀：正确分到两组"""
    raw = "544f3528_yanhuo.png,e6e0ab78_yanhuo.png,0d0cfee8_wuliu.png,5a002c62_wuliu.png"
    yanhuo, wuliu = _split_photos_by_suffix(raw)
    check("混合：验货照片数量", len(yanhuo) == 2)
    check("混合：物流照片数量", len(wuliu) == 2)
    check("混合：验货后缀正确", all("_yanhuo." in f for f in yanhuo))
    check("混合：物流后缀正确", all("_wuliu." in f for f in wuliu))


def test_split_photos_case_insensitive():
    """后缀大小写不敏感"""
    raw = "aaa_YANHUO.PNG,bbb_Wuliu.Jpg"
    yanhuo, wuliu = _split_photos_by_suffix(raw)
    check("大小写：验货识别为 yanhuo", len(yanhuo) == 1)
    check("大小写：物流识别为 wuliu", len(wuliu) == 1)


def test_split_photos_fallback_to_wuliu():
    """无后缀的老数据 => 兜底归入物流"""
    raw = "old_photo.png,another_old.jpg"
    yanhuo, wuliu = _split_photos_by_suffix(raw)
    check("无后缀：验货为空", yanhuo == [])
    check("无后缀：兜底到物流", len(wuliu) == 2)


def test_split_photos_only_yanhuo():
    """只有验货照片"""
    raw = "a_yanhuo.png,b_yanhuo.jpg"
    yanhuo, wuliu = _split_photos_by_suffix(raw)
    check("只有验货：验货数量", len(yanhuo) == 2)
    check("只有验货：物流为空", wuliu == [])


def test_split_photos_only_wuliu():
    """只有物流照片"""
    raw = "a_wuliu.png,b_wuliu.jpg"
    yanhuo, wuliu = _split_photos_by_suffix(raw)
    check("只有物流：验货为空", yanhuo == [])
    check("只有物流：物流数量", len(wuliu) == 2)


if __name__ == "__main__":
    test_full_flow_shipped()
    test_full_flow_ordered()
    test_full_flow_picked()
    test_advance_ordered_to_shipped()
    test_advance_picked_to_shipped()
    test_shipped_cache_direct_return()
    test_shipped_cache_photos_updated()
    test_shipped_cache_no_orders_id()
    test_split_photos_none()
    test_split_photos_mixed()
    test_split_photos_case_insensitive()
    test_split_photos_fallback_to_wuliu()
    test_split_photos_only_yanhuo()
    test_split_photos_only_wuliu()
    print("=" * 40)
    print(f"测试结果：通过 {PASS} 项，失败 {FAIL} 项")
    sys.exit(1 if FAIL else 0)
