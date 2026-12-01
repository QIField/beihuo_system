# -*- coding:utf-8 -*-
"""
供应商库存数据接口

实时调用原始数据源获取数据，不查本地 MySQL，一次性返回全量。
三家原始数据源：
  - 1  腾隆  → SQL Server yyserver.dbo.kucun
  - 2  昌盛  → 石车道 ERP /part/list API
  - 3  佳配  → 辅助服务 Excel JSON 下载
"""

import json
import math
import uuid
import pyodbc
import requests
from datetime import datetime
from flask import Response

from app.api import api_bp


def _clean_nan(obj):
    """递归清理 float('nan') → None，避免 JSON 序列化报错"""
    if isinstance(obj, float) and math.isnan(obj):
        return None
    if isinstance(obj, dict):
        return {k: _clean_nan(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_nan(v) for v in obj]
    return obj


def _json_response(payload, status=200):
    """统一 JSON 响应：ensure_ascii=False 中文直显，allow_nan=False 拒绝 NaN"""
    body = json.dumps(_clean_nan(payload), ensure_ascii=False, allow_nan=False, default=str)
    return Response(body, status=status, mimetype='application/json; charset=utf-8')


# ========== 常量 ==========

SUPPLIER_MAP = {1: '腾隆', 2: '昌盛', 3: '佳配'}

TENGLONG_CONN_STR = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=159.75.116.155,5399;"
    "DATABASE=yyserver;"
    "UID=sa;PWD=sql37365680.;"
    "TrustServerCertificate=yes;Encrypt=no"
)

CHANGSHENG_API_KEY = '8364491E669A4E7BA272862935A60909'
CHANGSHENG_API_SECRET = '2167511AE9734D7F80E5F010AF5A05B6'
CHANGSHENG_PAGE_SIZE = 2000
JIAPEI_BASE = "http://113.45.176.129:8001"


# ========== 各供应商抓取函数 ==========

def _fetch_tenglong():
    conn = pyodbc.connect(TENGLONG_CONN_STR)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM kucun WHERE gs = '腾隆'")
        cols = [d[0] for d in cursor.description]
        rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
        for row in rows:
            row.pop('gys', None)
            row.pop('gs', None)
        return rows
    finally:
        conn.close()


def _changsheng_login():
    resp = requests.post(
        "https://erp.shichedao.com/erpapi/v2/login",
        headers={"Content-Type": "application/json"},
        data=json.dumps({
            "head": {"time_stamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                     "request_no": str(uuid.uuid4()).replace("-", "").upper(),
                     "platform": "0"},
            "body": {"api_key": CHANGSHENG_API_KEY, "api_secret": CHANGSHENG_API_SECRET}
        })
    )
    return resp.json()['body']['access_token']


def _fetch_changsheng():
    token = _changsheng_login()
    page_index = 1
    all_rows = []
    while True:
        resp = requests.post(
            "https://erp.shichedao.com/erpapi/v2/part/list",
            headers={"Content-Type": "application/json", "Authorization": token},
            data=json.dumps({
                "head": {"time_stamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                         "request_no": str(uuid.uuid4()).replace("-", "").upper(),
                         "platform": "0"},
                "body": {"page_index": page_index, "page_size": CHANGSHENG_PAGE_SIZE}
            }),
            timeout=30
        )
        result = resp.json()
        if result.get('head', {}).get('status') != '200':
            break
        parts = result['body'].get('parts', [])
        all_rows.extend(parts)
        if len(parts) < CHANGSHENG_PAGE_SIZE:
            break
        page_index += 1
    for row in all_rows:
        row.pop('fetch_time', None)
    return all_rows


def _fetch_jiapei():
    files = requests.get(f"{JIAPEI_BASE}/get_xlsx_files").json().get('files', [])
    all_rows = []
    for f in files:
        data = requests.get(f"{JIAPEI_BASE}/download/{f['filename']}").json().get('data', [])
        all_rows.extend(data)
    for row in all_rows:
        row.pop('供应商名称', None)
        row.pop('失效时间', None)
    return all_rows


# ========== 统一入口 ==========

FETCHERS = {1: _fetch_tenglong, 2: _fetch_changsheng, 3: _fetch_jiapei}


@api_bp.route('/supplier_inventory/<int:supplier_id>')
def get_inventory(supplier_id):
    if supplier_id not in SUPPLIER_MAP:
        return _json_response({'code': 404, 'msg': f'不支持的供应商 ID: {supplier_id}，可选: 1/2/3'}, 404)

    supplier_name = SUPPLIER_MAP[supplier_id]
    fetcher = FETCHERS[supplier_id]

    try:
        rows = fetcher()
        return _json_response({
            'code': 0, 'msg': 'success',
            'supplier_id': supplier_id,
            'total': len(rows),
            'data': rows,
        })
    except Exception as e:
        return _json_response({'code': 500, 'msg': f'{supplier_name}数据获取失败: {e}'}, 500)
