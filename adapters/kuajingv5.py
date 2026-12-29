"""跨境V5（TMS-SaaS，航宇 120.78.213.250:21000 / 永恒泰 47.115.225.86:21000）查价适配器。

从浏览器抓包还原出的流程（同一套「跨境V5」平台的多家公司共用）：
1. 登录：POST {base}/tms-saas-all/user/oms/login（表单 userNo / password / companyNo / domain）
   - password = base64(密码) 再按 a→- c→# x→^ M→$ 替换（与 kld 的 token 头同样的字符替换）
   - 响应 body.token 即后续请求的 token（UUID）
2. 请求头：
   - token = base64(JSON.stringify({timestamp, nonce, token})) 再按 a→- c→# x→^ M→$ 替换（登录时 token 为 null）
   - sign  = MD5( base64( 按 key 排序的 "k=v&k=v" ) + 同一个密钥 ).upper()
     参与签名的对象 = {timestamp, nonce, version:"1.0", token} + 表单字段（空值不参与）
     —— 与凯利德·跨境Q5（intelink 同系平台）的算法和密钥完全一致
   - 其它头：locale: zhCN、version: 1.0、Content-Type: application/x-www-form-urlencoded;charset=UTF-8
3. 查价：POST {base}/tms-saas-all/oms/bms/quoteObj/list（表单）
   字段：destNo=国家代码、weig=收费重(KG)、packing=包装类型、reZip=邮编、goodsType/hubType/categoryType/
   businessType=筛选条件（留空=全部）、includeNotUsing=0、statTime / statTimeItem=查询时间
   响应 body.list[]：每条一个渠道（name/code/categoryType/hubType/divSize/fuelRate/standardCharge/
   otherStandardFeeSum/standardFeeSum/otherFeeUnitSum/unitPrice/otherFeeList/aging …）
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import threading
import time

import requests

from .base import BaseAdapter, QuoteError
from .itdida import TAB_GROUPS
from .kld import UA, make_nonce, make_sign

TOKEN_REPLACE = (("a", "-"), ("c", "#"), ("x", "^"), ("M", "$"))


def encode_token_text(s: str) -> str:
    """base64 后再做字符替换（a→- c→# x→^ M→$），用于 token 头与登录密码。"""
    out = base64.b64encode(s.encode("utf-8")).decode("ascii")
    for a, b in TOKEN_REPLACE:
        out = out.replace(a, b)
    return out


def make_token_header(ts: int, nonce: str, token: str | None) -> str:
    obj = {"timestamp": ts, "nonce": nonce, "token": token}
    return encode_token_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))


def encode_password(pw: str) -> str:
    return encode_token_text(pw)


def tab_group(category: str, hub: str = "") -> str:
    """按路线分类/路线大类（如 UPS-HK、DHL-HK、FEDEX）把渠道归到 DHL / FEDEX / UPS / 专线 页签。"""
    s = (str(category or "") + " " + str(hub or "")).upper()
    if "DHL" in s:
        return "DHL"
    if "FEDEX" in s or "HKFED" in s or "联邦" in s:
        return "FEDEX"
    if "UPS" in s:
        return "UPS"
    return "专线"


def js_date_string(now: datetime.datetime) -> str:
    """前端 new Date().toString() 的格式：Mon Dec 28 2026 16:08:23 GMT+0800 (中国标准时间)。"""
    wd = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][now.weekday()]
    mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][now.month - 1]
    return f"{wd} {mon} {now.day:02d} {now.year} {now.strftime('%H:%M:%S')} GMT+0800 (中国标准时间)"


class KuajingV5Adapter(BaseAdapter):
    """跨境V5 平台适配器（航宇、永恒泰共用，按 base_url 区分）。"""

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.base_url = (cfg.get("base_url") or "http://120.78.213.250:21000").rstrip("/")
        self.api_prefix = (cfg.get("api_prefix") or "/tms-saas-all").rstrip("/")
        self.env_prefix = cfg.get("env_prefix") or self.id.upper()
        self.username = str(cfg.get("username") or os.environ.get(self.env_prefix + "_USERNAME", "") or "").strip()
        self.password = str(cfg.get("password") or os.environ.get(self.env_prefix + "_PASSWORD", "") or "").strip()
        # 跨境V5 查价只收一个「收费重」：体积重按 CBM×1e6÷除数 折算，取实重与体积重的较大值
        self.vol_divisor = float(cfg.get("vol_divisor", 6000))
        self._lock = threading.Lock()
        self._token: str | None = None
        self._token_ts: float = 0.0
        self._user: dict = {}
        self._session = requests.Session()

    # ---------- 底层 ----------
    def _headers(self, params: dict, referer_path: str) -> dict:
        ts = int(time.time() * 1000)
        nonce = make_nonce()
        token = self._token or ""
        sign_params = {"timestamp": ts, "nonce": nonce, "version": "1.0", "token": token}
        sign_params.update(params)
        return {
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "Accept": "application/json, text/plain, */*",
            "locale": "zhCN",
            "version": "1.0",
            "referer": self.base_url + referer_path,
            "user-agent": UA,
            "token": make_token_header(ts, nonce, token or None),
            "sign": make_sign(sign_params),
        }

    def _post_form(self, path: str, params: dict, referer_path: str) -> dict:
        r = self._session.post(self.base_url + self.api_prefix + path, data=params,
                               headers=self._headers(params, referer_path), timeout=30)
        if r.status_code != 200:
            raise QuoteError(f"接口 {path} 返回 HTTP {r.status_code}")
        try:
            j = r.json()
        except ValueError:
            raise QuoteError(f"接口 {path} 返回非 JSON 内容")
        if str(j.get("result_code")) != "0":
            raise QuoteError(f"接口 {path} 失败：{j.get('message') or j.get('solution') or '未知错误'}")
        return j

    # ---------- 登录 ----------
    def _login(self) -> None:
        if not self.username:
            raise QuoteError(f"未配置 {self.label} 账号（config/systems.json → username/password 或环境变量 "
                             f"{self.env_prefix}_USERNAME/{self.env_prefix}_PASSWORD）")
        params = {"userNo": self.username, "password": encode_password(self.password), "companyNo": "", "domain": ""}
        try:
            j = self._post_form("/user/oms/login", params, "/viplogin")
        except QuoteError as e:
            raise QuoteError(f"{self.label}登录失败：{e}")
        body = j.get("body") or {}
        tok = body.get("token")
        if not tok:
            raise QuoteError(f"{self.label}登录失败：{j.get('message') or '未返回 token'}")
        self._token = tok
        self._token_ts = time.time()
        self._user = body.get("userInfo") or {}

    def _ensure_login(self, force: bool = False) -> None:
        with self._lock:
            if not force and self._token and (time.time() - self._token_ts) < 6 * 3600:
                return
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
        dest_code = str(req.get("destCode") or "").strip()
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
        now = datetime.datetime.now()
        params = {
            "statTimeItem": js_date_string(now),
            "destNo": dest_code,
            "weig": ("%g" % weig),
            "packing": packing,
            "goodsType": str(req.get("goodsType") or ""),
            "hubType": "",
            "categoryType": "",
            "includeNotUsing": "0",
            "reZip": str(req.get("reZip") or ""),
            "businessType": "",
            "wareHouseCodes": "",
            "cityCodes": "",
            "countyCodes": "",
            "stateCodes": "",
            "statTime": now.strftime("%Y-%m-%d %H:%M:00"),
        }
        self._ensure_login()
        try:
            j = self._post_form("/oms/bms/quoteObj/list", params, "/finance/quotationinquiry")
        except QuoteError as e:
            if "HTTP 401" in str(e) or "token" in str(e).lower() or "登录" in str(e):
                self._ensure_login(force=True)
                j = self._post_form("/oms/bms/quoteObj/list", params, "/finance/quotationinquiry")
            else:
                raise
        body = j.get("body") or {}
        items = body.get("list") or []
        rows = [self._map_item(x, req.get("destName") or "") for x in items if isinstance(x, dict)]
        return self._apply_tab_filter(rows, req.get("productLargeId"))

    @staticmethod
    def _map_item(x: dict, dest_name: str = "") -> dict:
        fees = []
        for f in x.get("otherFeeList") or []:
            if not isinstance(f, dict):
                continue
            charge = f.get("feestandard")
            if charge is None:
                charge = f.get("fee")
            fees.append({
                "ardedCode": f.get("ardedCode") or "",
                "ardedName": f.get("ardedName") or "",
                "charge": charge,
                "formula": f.get("formula") or "",
                "remark": f.get("descFormula") or "",
            })
        aging = x.get("aging")
        try:
            aging_val = float(aging) if aging not in (None, "") else None
        except (TypeError, ValueError):
            aging_val = None
        category = x.get("categoryType") or ""
        hub = x.get("hubType") or ""
        return {
            "productId": x.get("id"),
            "productName": x.get("name") or x.get("code") or "",
            "productCode": x.get("code") or "",
            "productLargeName": tab_group(category, hub),
            "productCategoryName": hub or category,
            "destName": dest_name,
            "chargeUnit": x.get("weightUnitName") or "KG",
            "weig": x.get("weig"),
            "divSize": x.get("divSize"),
            "chargeYf": x.get("standardCharge"),
            "chargeYfNoFuel": None,
            "fuelCharge": None,
            "fuelRate": x.get("fuelRate"),
            "formulaYf": x.get("formulaView") or "",
            "otherfeeStandard": x.get("otherStandardFeeSum"),
            "otherfeeList": fees,
            "totalChargeStandard": x.get("standardFeeSum"),
            "totalChargeUnitSum": x.get("otherFeeUnitSum"),
            "aging": aging_val,
            "agingText": "" if aging_val is not None else (str(aging or "")),
            "zoneSchemeZoneName": hub,
            "ruleFlipName": "",
            "quoteGroupName": x.get("quoteName") or "",
            "standardCur": x.get("standardCur") or x.get("currency") or "",
            "remarkList": [],
            "usableGoodsTypes": x.get("goodsTypeName") or "",
            "exception": "",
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
