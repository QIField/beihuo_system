# -*- coding:utf-8 -*-
"""
供应商库存数据接口

实时调用原始数据源获取数据，不查本地 MySQL，一次性返回全量。
三家原始数据源：
  - 腾隆  → SQL Server yyserver.dbo.kucun
  - 昌盛  → 石车道 ERP /part/list API
  - 佳配  → 辅助服务 Excel JSON 下载
"""

import json
import uuid
import pyodbc
import requests
from datetime import datetime
from flask import jsonify, request

from app.api import api_bp


# ========== 腾隆：直连 SQL Server ==========

TENGLONG_CONN_STR = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=159.75.116.155,5399;"
    "DATABASE=yyserver;"
    "UID=sa;PWD=sql37365680.;"
    "TrustServerCertificate=yes;Encrypt=no"
)


@api_bp.route('/supplier_inventory/tenglong')
def get_tenglong():
    """实时从 SQL Server kucun 表获取腾隆全量原始数据"""
    try:
        conn = pyodbc.connect(TENGLONG_CONN_STR)
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM kucun WHERE gs = '腾隆'")
        cols = [d[0] for d in cursor.description]
        rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
        conn.close()
        return jsonify({'code': 0, 'msg': 'success', 'supplier': '腾隆',
                        'total': len(rows), 'data': rows})
    except Exception as e:
        return jsonify({'code': 500, 'msg': f'腾隆数据获取失败: {e}'}), 500


# ========== 昌盛：石车道 API ==========

CHANGSHENG_API_KEY = '8364491E669A4E7BA272862935A60909'
CHANGSHENG_API_SECRET = '2167511AE9734D7F80E5F010AF5A05B6'
CHANGSHENG_PAGE_SIZE = 2000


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


def _changsheng_fetch_page(token, page_index):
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
    return resp.json()


@api_bp.route('/supplier_inventory/changsheng')
def get_changsheng():
    """实时从石车道 ERP 翻页拉取昌盛全量原始数据"""
    try:
        token = _changsheng_login()
        page_index = 1
        all_rows = []
        while True:
            result = _changsheng_fetch_page(token, page_index)
            if result.get('head', {}).get('status') != '200':
                break
            parts = result['body'].get('parts', [])
            all_rows.extend(parts)
            if len(parts) < CHANGSHENG_PAGE_SIZE:
                break
            page_index += 1

        for row in all_rows:
            row.pop('fetch_time', None)

        return jsonify({'code': 0, 'msg': 'success', 'supplier': '昌盛',
                        'total': len(all_rows), 'data': all_rows})
    except Exception as e:
        return jsonify({'code': 500, 'msg': f'昌盛数据获取失败: {e}'}), 500


# ========== 佳配：辅助服务 Excel JSON ==========

JIAPEI_BASE = "http://113.45.176.129:8001"


@api_bp.route('/supplier_inventory/jiapei')
def get_jiapei():
    """实时从辅助服务下载佳配全量 Excel JSON"""
    try:
        files = requests.get(f"{JIAPEI_BASE}/get_xlsx_files").json().get('files', [])
        all_rows = []
        for f in files:
            data = requests.get(f"{JIAPEI_BASE}/download/{f['filename']}").json().get('data', [])
            all_rows.extend(data)

        return jsonify({'code': 0, 'msg': 'success', 'supplier': '佳配',
                        'total': len(all_rows), 'data': all_rows})
    except Exception as e:
        return jsonify({'code': 500, 'msg': f'佳配数据获取失败: {e}'}), 500
