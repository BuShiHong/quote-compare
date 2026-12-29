"""一代（erp.1st56.com，OMS「运费查询」）查价适配器。

从浏览器抓包还原出的流程（前端是 Angular SPA，接口都走 /api）：
1. 登录：POST {base}/api/admin/login（表单 username / password）→ JSON {code:200, data:"<JWT>"}
   后续请求带请求头：authorization: <JWT>（不带 Bearer 前缀）、currentorg: <JWT 里的 org，如 01>、currentsys: oms
2. 发起查价：POST {base}/api/client-server/queryPrice/search（JSON）
   {"quotationType":"0","areaType":"0","countryCode":"US","city":null,"postcode":null,"amazonCode":null,
    "quantity":1,"countWeightType":"0","weight":10,"pagType":"1","bussinessTypeList":["0","1","2"],
    "time":null,"supplierId":null,"channelId":null,"pcsList":[],"recipientReq":{},"returnErrorFreight":0}
   - countWeightType：0=计费重(KG) / 1=方数(CBM)；实测方数模式返回「无可用渠道！」，所以统一用计费重
   - pagType：0 文件 / 1 包裹 / 2 包裹袋
   - 响应 data.query_price_id
3. 取结果表：POST {base}/api/itable/fetch-rows（JSON）
   {"startRow":0,"endRow":1000,"tableId":"clientQueryprice",
    "filterModel":{"query_price_id":{"type":"equals","filterType":"set","values":["<query_price_id>"]}}}
   响应 data.data[] 每条一个渠道（channel_name / channel_code / carrier / weight / unit_freight / freight_amount /
   conversion_amount / unit_conversion_amount / fuel_rate / freight_fuel_amount / volume_divisor / details /
   surcharge_fee_name_list / channel_remarks / origin …）
   - details 是 JSON 字符串：priceDetailList[{amount, feeName, currency, fuelRate, fuelAmount, chargeableWeight …}]
   - 实测（US 10KG）：折算总费用 conversion_amount = 运费 freight_amount + 运费燃油 freight_fuel_amount
     + 各附加费（amount + fuelAmount 之和）
"""
from __future__ import annotations

import base64
import json
import os
import threading
import time

import requests

from .base import BaseAdapter, QuoteError
from .itdida import TAB_GROUPS
from .kuajingv5 import tab_group

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")
DEFAULT_BASE_URL = "https://erp.1st56.com"
LOGIN_PATH = "/api/admin/login"
SEARCH_PATH = "/api/client-server/queryPrice/search"
ROWS_PATH = "/api/itable/fetch-rows"
TABLE_ID = "clientQueryprice"
# 包装类型：WPX 纸箱 → 1 包裹；DOC 文件 → 0 文件；PAK 包裹袋 → 2 包裹袋
PAG_TYPES = {"DOC": "0", "WPX": "1", "PAK": "2"}


def _jwt_payload(token: str) -> dict:
    try:
        seg = token.split(".")[1]
        seg += "=" * (-len(seg) % 4)
        return json.loads(base64.urlsafe_b64decode(seg.encode("ascii")))
    except Exception:  # noqa: BLE001
        return {}


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _percent(v):
    """'38.25%' → 0.3825；纯数字按原样。"""
    if v is None or v == "":
        return None
    s = str(v).strip()
    if s.endswith("%"):
        try:
            return round(float(s[:-1]) / 100.0, 6)
        except ValueError:
            return None
    return _num(s)


class YidaiAdapter(BaseAdapter):
    """一代（erp.1st56.com OMS）适配器：JWT 登录 + 查价 + 表格行。"""

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.base_url = (cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.env_prefix = cfg.get("env_prefix") or self.id.upper()
        self.username = str(cfg.get("username") or os.environ.get(self.env_prefix + "_USERNAME", "") or "").strip()
        self.password = str(cfg.get("password") or os.environ.get(self.env_prefix + "_PASSWORD", "") or "").strip()
        # 查价接口只收一个「计费重」：体积重按 CBM×1e6÷除数 折算，取实重与体积重的较大值
        self.vol_divisor = float(cfg.get("vol_divisor", 6000))
        self.bussiness_types = list(cfg.get("bussiness_type_list") or ["0", "1", "2"])
        self._lock = threading.Lock()
        self._token: str | None = None
        self._token_ts = 0.0
        self._org: str = ""
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})

    # ---------- 底层 ----------
    def _headers(self) -> dict:
        h = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Referer": self.base_url + "/oms/oms-waybill-query",
            "authorization": self._token or "",
            "currentsys": "oms",
        }
        if self._org:
            h["currentorg"] = self._org
        return h

    def _post_json(self, path: str, payload: dict, timeout: int = 60) -> dict:
        r = self._session.post(self.base_url + path, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                               headers=self._headers(), timeout=timeout)
        if r.status_code in (401, 403):
            raise QuoteError(f"{self.label}接口 {path} 返回 HTTP {r.status_code}（登录已失效）")
        if r.status_code != 200:
            raise QuoteError(f"{self.label}接口 {path} 返回 HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise QuoteError(f"{self.label}接口 {path} 返回非 JSON 内容")

    # ---------- 登录 ----------
    def _login(self) -> None:
        if not self.username:
            raise QuoteError(f"未配置 {self.label} 账号（config/systems.json → username/password 或环境变量 "
                             f"{self.env_prefix}_USERNAME/{self.env_prefix}_PASSWORD）")
        try:
            r = self._session.post(self.base_url + LOGIN_PATH,
                                   data={"username": self.username, "password": self.password},
                                   headers={"Accept": "application/json, text/plain, */*",
                                            "Referer": self.base_url + "/login",
                                            "Content-Type": "application/x-www-form-urlencoded"},
                                   timeout=30)
        except requests.RequestException as e:
            raise QuoteError(f"{self.label}登录失败：{e}")
        try:
            j = r.json()
        except ValueError:
            raise QuoteError(f"{self.label}登录失败：登录接口返回非 JSON（HTTP {r.status_code}）")
        tok = j.get("data")
        if r.status_code != 200 or str(j.get("code")) != "200" or not isinstance(tok, str) or not tok:
            raise QuoteError(f"{self.label}登录失败：{j.get('msg') or '账号或密码错误'}")
        self._token = tok
        self._token_ts = time.time()
        self._org = str(_jwt_payload(tok).get("org") or "")

    def _ensure_login(self, force: bool = False) -> None:
        with self._lock:
            if not force and self._token and (time.time() - self._token_ts) < 6 * 3600:
                return
            self._token = None
            self._login()

    # ---------- 元数据 ----------
    def meta(self) -> dict:
        return {
            "productLarge": [],
            "warehouses": [],
            "destinations": [],
            "fbaWarehouses": [],
            "goodsTypes": [{"code": "PH", "name": "普货"}],
            "packings": [{"code": "WPX", "name": "WPX(纸箱)"}, {"code": "DOC", "name": "DOC(文件)"},
                         {"code": "PAK", "name": "PAK(包裹)"}],
        }

    # ---------- 查价 ----------
    def _charge_weight(self, actual: float, volcbm: float) -> float:
        vol_weight = volcbm * 1_000_000.0 / self.vol_divisor if (volcbm > 0 and self.vol_divisor > 0) else 0.0
        return round(max(actual, vol_weight), 2)

    def quote(self, req: dict) -> list[dict]:
        dest_code = str(req.get("destCode") or "").strip().upper()
        if not dest_code:
            raise QuoteError(f"{self.label}查价需要目的地（destCode，如 US）")
        try:
            actual = float(req.get("actual") or 0)
        except (TypeError, ValueError):
            actual = 0.0
        try:
            volcbm = float(req.get("volcbm") or 0)
        except (TypeError, ValueError):
            volcbm = 0.0
        if actual <= 0 and volcbm <= 0:
            raise QuoteError(f"{self.label}查价需要实重或体积大于 0")
        weig = self._charge_weight(actual, volcbm)
        packing = str(req.get("packing") or "WPX").upper()
        pag_type = PAG_TYPES.get(packing, "1")
        try:
            quantity = int(float(req.get("pcs") or 1))
        except (TypeError, ValueError):
            quantity = 1
        payload = {
            "quotationType": "0", "areaType": "0", "countryCode": dest_code,
            "city": None, "postcode": None, "amazonCode": None,
            "quantity": max(quantity, 1), "countWeightType": "0", "weight": weig,
            "pagType": pag_type, "bussinessTypeList": self.bussiness_types,
            "time": None, "supplierId": None, "channelId": None, "pcsList": [],
            "recipientReq": {}, "returnErrorFreight": 0,
        }
        self._ensure_login()
        j = self._search(payload)
        if j is None:
            self._ensure_login(force=True)
            j = self._search(payload)
        qid = ((j or {}).get("data") or {}).get("query_price_id")
        if not qid:
            raise QuoteError(f"{self.label}查价失败：{j.get('msg') or '未返回 query_price_id'}")
        rows = self._fetch_rows(str(qid))
        dest_name = req.get("destName") or ""
        mapped = [self._map_row(x, dest_name) for x in rows if isinstance(x, dict)]
        return self._apply_tab_filter(mapped, req.get("productLargeId"))

    def _search(self, payload: dict) -> dict | None:
        """返回 JSON；登录失效（401/403 或 code=401）时返回 None 交给上层重登一次。"""
        try:
            j = self._post_json(SEARCH_PATH, payload)
        except QuoteError as e:
            if "登录已失效" in str(e):
                return None
            raise
        if str(j.get("code")) == "401":
            return None
        if str(j.get("code")) != "200":
            raise QuoteError(f"{self.label}查价失败：{j.get('msg') or '未知错误'}")
        return j

    def _fetch_rows(self, qid: str) -> list[dict]:
        out: list[dict] = []
        start = 0
        while True:
            payload = {
                "startRow": start, "endRow": start + 1000, "tableId": TABLE_ID,
                "filterModel": {"query_price_id": {"type": "equals", "filterType": "set", "values": [qid]}},
            }
            j = self._post_json(ROWS_PATH, payload)
            if str(j.get("code")) != "200":
                raise QuoteError(f"{self.label}取结果失败：{j.get('msg') or '未知错误'}")
            data = j.get("data") or {}
            batch = data.get("data") or []
            out.extend(batch)
            total = data.get("rowCount")
            try:
                total = int(total)
            except (TypeError, ValueError):
                total = len(out)
            if not batch or len(out) >= total:
                break
            start += len(batch)
        return out

    @staticmethod
    def _map_row(x: dict, dest_name: str = "") -> dict:
        name = x.get("channel_name") or x.get("channel_code") or ""
        code = x.get("channel_code") or ""
        carrier = x.get("carrier") or ""
        try:
            detail = json.loads(x.get("details") or "{}")
        except (TypeError, ValueError):
            detail = {}
        items = detail.get("priceDetailList") if isinstance(detail, dict) else None
        items = items if isinstance(items, list) else []
        freight = _num(x.get("freight_amount"))
        fuel_charge = _num(x.get("freight_fuel_amount"))
        total = _num(x.get("conversion_amount"))
        unit_total = _num(x.get("unit_conversion_amount"))
        currency = ""
        fees = []
        for it in items:
            if not isinstance(it, dict):
                continue
            fee_name = str(it.get("feeName") or "").strip()
            amt = _num(it.get("amount")) or 0.0
            fuel_amt = _num(it.get("fuelAmount")) or 0.0
            cur = str(it.get("currency") or "")
            if cur and not currency:
                currency = cur
            if fee_name == "运费":
                continue
            if not fee_name and not amt and not fuel_amt:
                continue
            charge = round(amt + fuel_amt, 2)
            remark = ""
            if fuel_amt:
                remark = f"金额 {amt:g} + 燃油 {fuel_amt:g}（燃油率 {it.get('fuelRate') or ''}）"
            fees.append({
                "ardedCode": "",
                "ardedName": fee_name,
                "charge": charge,
                "formula": "",
                "remark": remark,
            })
        other = round(total - (freight or 0.0) - (fuel_charge or 0.0), 2) if total is not None else None
        if other is None:
            other = round(sum(f["charge"] for f in fees), 2)
        remarks = []
        rem = (x.get("channel_remarks") or "").strip()
        if rem:
            remarks.append(rem)
        surcharge_names = (x.get("surcharge_fee_name_list") or "").strip()
        if surcharge_names:
            remarks.append("附加费：" + surcharge_names)
        return {
            "productName": name,
            "productCode": code,
            "productLargeName": tab_group(carrier, name),
            "productCategoryName": carrier,
            "destName": dest_name,
            "chargeUnit": "KG",
            "weig": _num(x.get("weight")),
            "divSize": _num(x.get("volume_divisor")),
            "chargeYf": freight,
            "chargeYfNoFuel": freight,
            "fuelCharge": fuel_charge,
            "fuelRate": _percent(x.get("fuel_rate")),
            "formulaYf": x.get("freight_formula") or "",
            "otherfeeStandard": other,
            "otherfeeList": fees,
            "totalChargeStandard": total,
            "totalChargeUnitSum": unit_total,
            "aging": None,
            "agingText": "",
            "zoneSchemeZoneName": x.get("origin") or "",
            "ruleFlipName": "",
            "quoteGroupName": "",
            "standardCur": currency or "CNY",
            "remarkList": remarks,
            "usableGoodsTypes": "",
            "exception": "",
            # 以下进入 extra
            "origin": x.get("origin") or "",
            "surchargeNames": surcharge_names,
            "unitFreight": _num(x.get("unit_freight")),
        }

    def _apply_tab_filter(self, rows: list[dict], product_large_id=None) -> list[dict]:
        try:
            plid = int(product_large_id) if product_large_id not in (None, "") else None
        except (TypeError, ValueError):
            plid = None
        group = TAB_GROUPS.get(plid)
        if not group:
            return rows
        return [r for r in rows if r.get("productLargeName") == group]
