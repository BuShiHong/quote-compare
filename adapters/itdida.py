"""祺胜·易抵达（qsh.itdida.com / itdida-flash）查价适配器。

从原站前端 JS 还原出的流程：
1. 登录：POST {base}/login（表单 username/password）→ 响应头 authorization 即 JWT
2. 每个请求带请求头 w = 客户端随机 32 位 token（同时作为 websocket 路径令牌）
3. 连 websocket：GET {base}/flash/websocket/url 取 wss 地址，再拼上 /<token>；
   发送 {"channel":"heartbeat","data":token} 保活
4. 查价是「异步推送」模式：
   POST {base}/flash/price/query/session（表单 sessionId=<32位hex>）→ data 即 cancelToken
   POST {base}/flash/price/query（JSON，带 websocketSessionId / websocketToken / cancelToken）
   结果通过 websocket 推送：channel=queryPriceBefore（渠道清单 priceModels）
   和 channel=queryPriceSingleResult（每个渠道一条报价，success=false 时 errorMsg 为原因）
5. /flash/price/query 需要防篡改摘要头（前端 checksum 拦截器，MD5）：
   d = md5( md5(body)[2:] + md5("/<subdomain>|<visitor>") + md5(body)[2:] + md5("/<subdomain>|<visitor>")[3:] + path )
   i = visitor（32 位 hex）
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from urllib.parse import urlparse

import requests
import websocket

from .base import BaseAdapter, QuoteError

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")
# 同一个「易抵达跨境物流系统」被多家货代使用（qsh / gyqq / lkl …），
# Origin / Referer / 接口根路径都从 base_url 推导，账号密码按系统 id 取环境变量 <ID>_USERNAME / <ID>_PASSWORD。
DEFAULT_BASE_URL = "https://qsh.itdida.com/itdida-api"
REFERER_PATH = "/itdida-flash/desktop/price-query"

# 包裹类型：DOC=0, WPX=1, PAK=2（来自字典接口 /flash/dictionary/type/0/18）
PACKAGE_TYPES = {"DOC": 0, "WPX": 1, "PAK": 2}
# 物流方式：快递=0, 专线=2（默认两项都查）
DEFAULT_WAY_TYPES = [0, 2]
# 产品大类页签（与 kld 的 productLargeId 对齐）
TAB_GROUPS = {1559: "DHL", 1560: "FEDEX", 1561: "UPS", 1469: "专线"}


def md5_hex(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def is_jwt(tok: str) -> bool:
    """登录成功时 token 是三段 base64url 的 JWT；登录失败时对方 data 里是中文错误文案。"""
    return bool(re.fullmatch(r"[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+", tok or ""))


def make_digest(subdomain: str, path: str, body_str: str, visitor: str) -> str:
    """前端 checksum 拦截器的摘要算法（d 头）。"""
    u = md5_hex(body_str)
    f = md5_hex("/" + subdomain + "|" + visitor)
    p = u[2:] + f + u[2:] + f[3:] + path
    return md5_hex(p)


def tab_group(item: dict) -> str:
    """按承运商/渠道名把渠道归到 DHL / FEDEX / UPS / 专线 页签。"""
    carrier = str(item.get("carrier") or "").upper()
    name = str(item.get("channelName") or "").upper()
    if carrier == "DHL" or "DHL" in name:
        return "DHL"
    if carrier in ("FEDEX", "HKFED") or "FEDEX" in name or "联邦" in name:
        return "FEDEX"
    if carrier == "UPS" or "UPS" in name:
        return "UPS"
    return "专线"


def _clean_remark(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"<br\s*/?>|</br\s*>", "\n", text, flags=re.I)
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


class ItdidaAdapter(BaseAdapter):
    """实时调用祺胜·易抵达查价接口的适配器。"""

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.base_url = (cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        u = urlparse(self.base_url)
        host = u.hostname or ""
        self.origin = f"{u.scheme}://{u.netloc}"
        self.referer = self.origin + (cfg.get("referer_path") or REFERER_PATH)
        self.subdomain = cfg.get("subdomain") or host.split(".")[0]
        self.base_path = u.path.rstrip("/")
        self.env_prefix = cfg.get("env_prefix") or self.id.upper()
        self.username = str(cfg.get("username") or os.environ.get(self.env_prefix + "_USERNAME", "") or "").strip()
        self.password = str(cfg.get("password") or os.environ.get(self.env_prefix + "_PASSWORD", "") or "").strip()
        self.ws_timeout = float(cfg.get("ws_timeout", 25))
        self._lock = threading.Lock()
        self._token: str | None = None
        self._token_ts: float = 0.0
        self._ws_token = uuid.uuid4().hex          # 相当于前端的 sessionStorage "wt"
        self._visitor = md5_hex(uuid.uuid4().hex)   # 相当于前端的 visitorId（i 头）
        self._countries: dict[str, dict] = {}
        self._session = requests.Session()

    # ---------- 底层 ----------
    def _headers(self, extra: dict | None = None) -> dict:
        h = {
            "User-Agent": UA,
            "Referer": self.referer,
            "Origin": self.origin,
            "Accept": "application/json, text/plain, */*",
            "w": self._ws_token,
        }
        if self._token:
            h["Authorization"] = "Bearer " + self._token
        if extra:
            h.update(extra)
        return h

    def _login(self) -> None:
        if not self.username:
            raise QuoteError(f"未配置易抵达账号（config/systems.json → username/password 或环境变量 "
                             f"{self.env_prefix}_USERNAME/{self.env_prefix}_PASSWORD）")
        try:
            r = self._session.post(self.base_url + "/login", data={"username": self.username, "password": self.password},
                                   headers=self._headers(), timeout=30)
        except Exception as e:  # noqa: BLE001
            raise QuoteError(f"易抵达登录接口调用失败：{e}")
        tok = (r.headers.get("authorization") or "").strip()
        if tok.lower().startswith("bearer "):
            tok = tok[7:].strip()
        if not is_jwt(tok):
            try:
                j = r.json()
            except ValueError:
                j = {}
            data = j.get("data")
            cand = data.strip() if isinstance(data, str) else ""
            if is_jwt(cand):
                tok = cand
            else:
                # 登录失败时对方返回 {"data": "用户名或密码错误", ...}，不能把错误文案当成 token 放进 Authorization 头
                msg = j.get("msg") or j.get("message") or cand or (str(j) if j else None) or ("HTTP " + str(r.status_code))
                raise QuoteError(f"易抵达登录失败：{msg}")
        self._token = tok
        self._token_ts = time.time()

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

    # ---------- 目的地 ----------
    def _find_country(self, dest_code: str, dest_name: str) -> dict:
        key = (dest_code or dest_name).upper()
        if key in self._countries:
            return self._countries[key]
        self._ensure_login()
        data = []
        for query in [dest_code, dest_name]:
            if not query:
                continue
            try:
                r = self._session.post(self.base_url + "/flash/autocomplete/countryFuzzy", json={"query": query},
                                       headers=self._headers({"Content-Type": "application/json"}), timeout=30)
                j = r.json()
            except Exception as e:  # noqa: BLE001
                raise QuoteError(f"易抵达目的地查询失败：{e}")
            data = j.get("data") or []
            for c in data:
                if isinstance(c, dict) and str(c.get("code") or "").upper() == str(dest_code or "").upper():
                    self._countries[key] = c
                    return c
            for c in data:
                if isinstance(c, dict) and dest_name and c.get("nameCn") == dest_name:
                    self._countries[key] = c
                    return c
        raise QuoteError(f"易抵达未找到目的地：{dest_code or dest_name or '（空）'}")

    # ---------- websocket ----------
    def _ws_endpoint(self) -> str:
        try:
            r = self._session.get(self.base_url + "/flash/websocket/url", headers=self._headers(), timeout=30)
            j = r.json()
        except Exception as e:  # noqa: BLE001
            raise QuoteError(f"易抵达 websocket 地址获取失败：{e}")
        ep = j.get("data")
        if not isinstance(ep, str) or not ep:
            raise QuoteError(f"易抵达 websocket 地址获取失败：{j.get('msg') or j.get('data') or '无返回'}")
        return ep.rstrip("/") + "/" + self._ws_token

    def _open_ws(self):
        url = self._ws_endpoint()
        try:
            ws = websocket.create_connection(url, timeout=10, header=["Origin: " + self.origin, "User-Agent: " + UA])
        except Exception as e:  # noqa: BLE001
            raise QuoteError(f"易抵达查价服务（websocket）连接失败：{e}")
        try:
            ws.send(json.dumps({"channel": "heartbeat", "data": self._ws_token}))
        except Exception:  # noqa: BLE001
            pass
        return ws

    # ---------- 查价 ----------
    def quote(self, req: dict) -> list[dict]:
        dest_code = str(req.get("destCode") or "").strip()
        dest_name = str(req.get("destName") or "").strip()
        if not dest_code and not dest_name:
            raise QuoteError("易抵达查价需要目的地（destCode/destName）")
        try:
            pcs = int(float(req.get("pcs") or 1))
        except (TypeError, ValueError):
            pcs = 1
        pcs = max(pcs, 1)
        try:
            actual = float(req.get("actual") or 0)
        except (TypeError, ValueError):
            actual = 0.0
        try:
            volcbm = float(req.get("volcbm") or 0)
        except (TypeError, ValueError):
            volcbm = 0.0
        if actual <= 0:
            raise QuoteError("易抵达查价需要实重大于 0")
        packing = str(req.get("packing") or "WPX").upper()
        package_type = PACKAGE_TYPES.get(packing, 1)

        self._ensure_login()
        country = self._find_country(dest_code, dest_name)

        # 易抵达按「单件」填重量和长宽高：实重/体积 除以件数；体积 CBM 换算成正方体边长（cm）
        per_weight = round(actual / pcs, 3)
        unit_model_list = []
        if volcbm > 0:
            per_vol_cm3 = volcbm * 1_000_000.0 / pcs
            side = round(per_vol_cm3 ** (1.0 / 3.0), 2)
            unit_model_list = [{"weight": per_weight, "length": side, "width": side, "height": side, "stackable": False}]

        sid = uuid.uuid4().hex
        # 1) 创建查价会话 → cancelToken
        try:
            r = self._session.post(self.base_url + "/flash/price/query/session", data={"sessionId": sid},
                                   headers=self._headers({"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"}),
                                   timeout=30)
            j = r.json()
        except Exception as e:  # noqa: BLE001
            raise QuoteError(f"易抵达查价会话创建失败：{e}")
        cancel = j.get("data")
        if not isinstance(cancel, str) or not cancel:
            raise QuoteError(f"易抵达查价会话创建失败：{j.get('msg') or j.get('data') or ('HTTP ' + str(r.status_code))}")

        body = {
            "searchType": 2, "priceZoneType": 0, "weight": per_weight, "weightType": 0,
            "packageType": package_type, "pieceCount": pcs, "wayTypeList": self.cfg.get("wayTypeList") or DEFAULT_WAY_TYPES,
            "containerType": 1, "unitModelList": unit_model_list, "kapaiPriceType": 0,
            "toCustomer": {"extraService": [], "residential": False, "_countryModel": country,
                           "countryCode": country.get("code") or dest_code},
            "fromCustomer": {"extraService": [], "residential": False},
            "declaredValue": None,
            "websocketSessionId": sid, "websocketToken": self._ws_token, "cancelToken": cancel,
        }
        body_str = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        query_path = self.base_path + "/flash/price/query"
        digest = make_digest(self.subdomain, query_path, body_str, self._visitor)

        # 2) 先连 websocket，再发查价请求
        ws = self._open_ws()
        try:
            last_err = ""
            for attempt in range(3):
                try:
                    r = self._session.post(self.base_url + "/flash/price/query", data=body_str.encode("utf-8"),
                                           headers=self._headers({"Content-Type": "application/json", "d": digest, "i": self._visitor}),
                                           timeout=30)
                except Exception as e:  # noqa: BLE001
                    raise QuoteError(f"易抵达查价接口调用失败：{e}")
                if r.status_code == 200:
                    last_err = ""
                    break
                text = r.text[:300]
                if r.status_code in (401, 403):
                    # token 过期或校验失败：重新登录后重试一次
                    last_err = f"HTTP {r.status_code} {text}"
                    self._ensure_login(force=True)
                    self._visitor = md5_hex(uuid.uuid4().hex)
                    digest = make_digest(self.subdomain, query_path, body_str, self._visitor)
                    continue
                if r.status_code == 500 and "频繁" in text:
                    last_err = text
                    time.sleep(4 + attempt * 2)
                    continue
                raise QuoteError(f"易抵达查价失败：HTTP {r.status_code} {text}")
            if last_err:
                raise QuoteError(f"易抵达查价失败：{last_err}")
            return self._collect(ws, sid, req.get("productLargeId"))
        finally:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass

    def _collect(self, ws, sid: str, product_large_id=None) -> list[dict]:
        """接收 websocket 推送：queryPriceBefore（渠道清单）+ queryPriceSingleResult（每条报价）。"""
        models: list[dict] | None = None
        singles: dict[str, dict] = {}
        order: list[str] = []
        deadline = time.time() + self.ws_timeout
        while time.time() < deadline:
            remaining = deadline - time.time()
            ws.settimeout(max(0.5, min(2.0, remaining)))
            try:
                raw = ws.recv()
            except websocket.WebSocketTimeoutException:
                if models is not None and len(singles) >= len(models):
                    break
                continue
            except Exception:  # noqa: BLE001
                break
            if not raw:
                continue
            try:
                j = json.loads(raw)
            except ValueError:
                continue
            ch = j.get("channel")
            data = j.get("data") or {}
            if not isinstance(data, dict) or data.get("websocketSessionId") != sid:
                continue
            if ch == "queryPriceBefore":
                models = data.get("priceModels") or []
                order = [str(m.get("id")) for m in models if isinstance(m, dict) and m.get("id")]
                if not models:
                    break
            elif ch == "queryPriceSingleResult":
                key = str(data.get("id") or data.get("sessionId") or "")
                if key:
                    singles[key] = data
                if models is not None and len(singles) >= len(models):
                    break

        rows: list[dict] = []
        if models:
            for m in models:
                mid = str(m.get("id") or "")
                if mid in singles:
                    rows.append(self._map_single(singles[mid]))
                else:
                    rows.append({"productId": mid, "productName": m.get("channelName") or m.get("name") or "",
                                 "productCode": m.get("code") or "", "exception": "未返回报价（超时）"})
            # 清单之外的单条结果也保留
            known = set(order)
            for k, v in singles.items():
                if k not in known:
                    rows.append(self._map_single(v))
        else:
            rows = [self._map_single(v) for v in singles.values()]
        return self._apply_tab_filter(rows, product_large_id)

    @staticmethod
    def _map_single(x: dict) -> dict:
        success = bool(x.get("success"))
        fees = x.get("fees") or []
        other_fees = []
        for f in fees:
            if not isinstance(f, dict):
                continue
            name = f.get("costName") or ""
            if name == "运费":
                continue
            other_fees.append({
                "ardedName": name,
                "charge": f.get("total") if f.get("total") is not None else f.get("value"),
                "formula": "",
                "remark": "",
            })
        desc = _clean_remark(x.get("description") or "")
        # 注意：易抵达返回的 costTime 是“该渠道本次查询耗时(毫秒)”，不是参考时效(天)，
        # 接口未返回运输时效字段，因此 aging 留空（评分时时效分按“未知”计 60 分）。
        carrier = x.get("carrier") or ""
        row = {
            "productId": x.get("id"),
            "productName": x.get("channelName") or x.get("priceName") or "",
            "productCode": x.get("priceNo") or "",
            "productLargeName": tab_group(x),
            "productCategoryName": carrier or x.get("channelType") or "",
            "destName": x.get("countryName") or "",
            "chargeUnit": "KG",
            "weig": x.get("chargeableWeight"),
            "divSize": x.get("volumeDivisor"),
            "chargeYf": x.get("freightConversion"),
            "chargeYfNoFuel": x.get("freightValue"),
            "fuelCharge": x.get("freightFuelCostsValue"),
            "fuelRate": x.get("freightFuelCostsRate"),
            "formulaYf": x.get("freightFormula") or "",
            "otherfeeStandard": x.get("totalSurchargeConversion"),
            "otherfeeList": other_fees,
            "totalChargeStandard": x.get("summaryConversion"),
            "totalChargeUnitSum": x.get("summaryConversionUnitPrice"),
            "aging": None,
            "agingText": "",
            "zoneSchemeZoneName": (str(x.get("area")) if x.get("area") is not None else ""),
            "ruleFlipName": "",
            "quoteGroupName": x.get("tags") or "",
            "standardCur": x.get("freightCurrency") or "",
            "remarkList": ([{"remark": desc}] if desc else []),
            "usableGoodsTypes": "",
            "exception": "" if success else (x.get("errorMsg") or "无报价"),
        }
        return row

    def _apply_tab_filter(self, rows: list[dict], product_large_id=None) -> list[dict]:
        try:
            plid = int(product_large_id) if product_large_id not in (None, "") else None
        except (TypeError, ValueError):
            plid = None
        group = TAB_GROUPS.get(plid)
        if not group:
            return rows
        return [r for r in rows if r.get("productLargeName") == group]
