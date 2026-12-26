"""适配器基类、统一报价字段归一化与评分逻辑。"""
from __future__ import annotations

import abc
from typing import Any


class QuoteError(Exception):
    """查价失败时抛出，message 直接展示给前端。"""


class BaseAdapter(abc.ABC):
    """所有物流系统适配器的基类。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.id: str = cfg["id"]
        self.label: str = cfg.get("label") or self.id
        self.type: str = cfg.get("type", "")

    @abc.abstractmethod
    def meta(self) -> dict:
        """返回下拉选项数据：productLarge / warehouses / destinations / fbaWarehouses / goodsTypes / packings。"""

    @abc.abstractmethod
    def quote(self, req: dict) -> list[dict]:
        """返回原始渠道报价列表（每条含 exception 字段，空字符串/None 表示有效）。"""


# 统一后的报价字段（前端只认这一套）
NUMERIC_FIELDS = [
    "weig", "vol", "volcbm", "divSize", "chargeYf", "chargeYfNoFuel", "fuelRate",
    "fuelCharge", "otherfeeStandard", "totalChargeStandard", "totalChargeUnitSum",
    "chargeYfUnitSum", "chargeYfStandard", "otherFeeUnitSum", "managementfeeStandard",
    "hikePlusPrice", "exch",
]
STRING_FIELDS = [
    "productName", "productCode", "productLargeName", "productCategoryName", "destName",
    "chargeUnit", "formulaYf", "usableGoodsTypes", "quoteGroupName", "ruleFlipName",
    "zoneSchemeZoneName", "createUserName", "quoteMode", "standardCur",
]
INT_FIELDS = ["productId", "productLargeId", "productCategoryId", "quoteId", "ruleFlipId"]


def _to_float(v: Any):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def normalize_quote(item: dict, system_id: str, system_label: str) -> dict:
    """把各系统原始报价条目归一化成统一结构。"""
    q: dict[str, Any] = {
        "system": system_id,
        "systemLabel": system_label,
        "exception": (item.get("exception") or "").strip(),
    }
    for f in NUMERIC_FIELDS:
        q[f] = _to_float(item.get(f))
    for f in STRING_FIELDS:
        q[f] = item.get(f) if item.get(f) is not None else ""
    for f in INT_FIELDS:
        v = item.get(f)
        try:
            q[f] = int(v) if v is not None and v != "" else None
        except (TypeError, ValueError):
            q[f] = None
    # 附加信息
    other = item.get("otherfeeList") or []
    remarks = item.get("remarkList") or []
    q["otherfeeList"] = other if isinstance(other, list) else []
    q["remarkList"] = remarks if isinstance(remarks, list) else []
    # 时效（kld 未提供；其他系统可在 mapping 里映射 aging（数字天数）或 agingText（文本，如 "3-5个工作日"））
    aging = item.get("aging", item.get("agingDay"))
    q["aging"] = _to_float(aging)
    q["agingText"] = str(item.get("agingText") or "")
    # 原始未识别字段透传（方便后续扩展）
    q["extra"] = {
        k: v for k, v in item.items()
        if k not in q and k not in ("remarkList", "otherfeeList")
    }
    return q


def score_quotes(quotes: list[dict]) -> dict:
    """计算评分与「最优」标记。

    综合评分 = 价格分*0.8 + 费用透明度分*0.1 + 时效分*0.1
      - 价格分：100 * 最低总价 / 该条总价（总价最低者 = 100）
      - 费用透明度分：附加费为 0 或附有附加费明细（otherfeeList 非空）= 100，否则 60
      - 时效分：有时效数据时 100 * 最短时效 / 该条时效；未设置时效 = 60
    同时标记：isLowestTotal（总价最低）、isLowestUnit（单价最低）、isBestScore（综合评分最高）。
    """
    totals = [q["totalChargeStandard"] for q in quotes if q.get("totalChargeStandard") is not None]
    units = [q["totalChargeUnitSum"] for q in quotes if q.get("totalChargeUnitSum") is not None]
    agings = [q["aging"] for q in quotes if isinstance(q.get("aging"), (int, float)) and q["aging"] > 0]

    min_total = min(totals) if totals else None
    min_unit = min(units) if units else None
    min_aging = min(agings) if agings else None

    for q in quotes:
        total = q.get("totalChargeStandard")
        q["priceScore"] = round(100.0 * min_total / total, 1) if (total and min_total) else None
        fee = q.get("otherfeeStandard") or 0
        q["feeScore"] = 100 if (fee == 0 or q.get("otherfeeList")) else 60
        aging = q.get("aging")
        if aging and min_aging:
            q["agingScore"] = round(100.0 * min_aging / aging, 1)
        else:
            q["agingScore"] = 60
        if q["priceScore"] is not None:
            q["score"] = round(q["priceScore"] * 0.8 + q["feeScore"] * 0.1 + q["agingScore"] * 0.1, 1)
        else:
            q["score"] = None
        q["isLowestTotal"] = bool(total is not None and min_total is not None and abs(total - min_total) < 1e-6)
        q["isLowestUnit"] = bool(q.get("totalChargeUnitSum") is not None and min_unit is not None and abs(q["totalChargeUnitSum"] - min_unit) < 1e-6)

    scores = [q["score"] for q in quotes if q.get("score") is not None]
    max_score = max(scores) if scores else None
    for q in quotes:
        q["isBestScore"] = bool(q.get("score") is not None and max_score is not None and abs(q["score"] - max_score) < 1e-6)

    return {"minTotal": min_total, "minUnit": min_unit, "minAging": min_aging, "maxScore": max_score}


def sort_quotes(quotes: list[dict], sort_type: str) -> list[dict]:
    """按 sortType 排序：PRICE=总价最低优先；SCORE=综合评分最高优先；UNIT=单价最低优先。"""
    if sort_type == "SCORE":
        return sorted(quotes, key=lambda q: (-(q.get("score") or -1), q.get("totalChargeStandard") or 1e18))
    if sort_type == "UNIT":
        return sorted(quotes, key=lambda q: (q.get("totalChargeUnitSum") if q.get("totalChargeUnitSum") is not None else 1e18,))
    return sorted(quotes, key=lambda q: (q.get("totalChargeStandard") if q.get("totalChargeStandard") is not None else 1e18,))


def summarize_exceptions(items: list[dict]) -> list[dict]:
    """统计被过滤渠道的异常原因分布。"""
    from collections import Counter
    c = Counter((x.get("exception") or "").strip() for x in items if (x.get("exception") or "").strip())
    return [{"reason": k, "count": v} for k, v in c.most_common()]
