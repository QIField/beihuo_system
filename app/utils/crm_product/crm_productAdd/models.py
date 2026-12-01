"""
CRM 产品添加模块的数据模型
"""

from dataclasses import dataclass
from typing import Optional


# 处理状态常量
class ProcessStatus:
    SUCCESS = 'success'
    EXISTED = 'existed'
    FAILED = 'failed'


@dataclass
class ProcessResult:
    """
    单个 OE+品牌的处理结果

    Attributes:
        oe_number: 原始 OE 号
        brand: 原始品牌名称
        status: 处理状态 (success / existed / failed)
        product_id: CRM 产品 ID，成功或已存在时可能返回
        message: 结果描述
        brand_code_updated: 是否成功更新 brand_code（三列模式）
        upload_oe: 实际上传 B2B 的 OE 号
            SUCCESS  → 新建用的那个 OE (= oe_number)
            EXISTED  → 命中的 CRM 产品主 OE
            FAILED   → 空字符串
        upload_brand: 实际上传 B2B 的品牌
        matched_replace_number: EXISTED 时命中的 CRM 产品主 OE（等于 upload_oe）
    """
    oe_number: str
    status: str
    brand: Optional[str] = None
    product_id: Optional[str] = None
    message: str = ''
    brand_code_updated: bool = False
    upload_oe: str = ''
    upload_brand: str = ''
    matched_replace_number: str = ''

    def is_success(self) -> bool:
        """是否处理成功（包含已存在）"""
        return self.status in (ProcessStatus.SUCCESS, ProcessStatus.EXISTED)
