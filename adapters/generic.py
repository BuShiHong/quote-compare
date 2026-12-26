"""通用 HTTP 适配器：通过 config/systems.json 配置接入其他物流系统（实时抓取）。

配置项（见 config/systems.example.json）：
{
  "id": "logistics", "label": "物流报账", "type": "generic_http", "enabled": true,
  "base_url": "http://127.0.0.1:8787",
  "auth": { ... 见下 ... },
  "quote": {
     "url": "/api/quotes/query", "method": "POST",
     "headers": {"X-App-Key": "xxx"},
     "body": {"countryCode": "{destCode}", "actualWeight": "{actual}", "volumeCbm": "{volcbm}", "pcs": "{pcs}"},
     "list_path": "results",                 # 响应里有效报价数组的路径（点号分隔）
     "exception_field": "exception",         # 异常原因字段（没有就留空）
     "unavailable_list_path": "unavailable", # 可选：不可用渠道数组路径
     "unavailable_reason_field": "reason",   # 可选：不可用原因字段
     "unavailable_name_field": "channelName",# 可选：不可用渠道名称字段
     "otherfee_mapping": {"ardedName": "name", "charge": "amount", "formula": "typeLabel", "remark": "remark"},
     "tab_filter": {"fields": ["productName", "productCode"], "by_product_large_id": {"1559": ["DHL"], "1560": ["FEDEX", "联邦"], "1561": ["UPS"], "1469": ["专线"]}},
     "mapping": {                            # 统一字段 <- 源字段路径（"$" 开头表示从整个响应根对象取值，如 "$query.countryName"）
        "productName": "channelName", "productCategoryName": "providerName",
        "totalChargeStandard": "total", "totalChargeUnitSum": "unitPrice", ...
     }
  },
  "meta": {"productLarge": [...], "warehouses": [...], "destinations": [...], "fbaWarehouses": [...], "goodsTypes": [...], "packings": [...]}
}

auth.type 支持：
- "none"        不需要鉴权
- "bearer"      固定 token：auth.token，放 auth.header（默认 Authorization，前缀 auth.prefix 默认 "Bearer "）
- "header"      固定请求头：auth.header + auth.value
- "login"       先调用登录接口：auth.login_url / login_method / login_body（{username} {password} 占位），
                从响应 auth.login_token_path 取值，再按 bearer 方式放到请求头
"""
from __future__ import annotations

import re
from typing import Any

import requests

from .base import BaseAdapter, QuoteError

_PLACEHOLDER = re.compile(r"\{([a-zA-Z0-9_\.]+)\}")


def _dig(obj: Any, path: str | None, default=None):
    """按点号路径取值，如 "data.list" / "data.token" / "query.countryName"。"""
    if not path:
        return obj
    cur = obj
    for part in str(path).split("."):
        if cur is None:
            return default
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            cur = cur[idx] if idx < len(cur) else None
        else:
            return default
    return cur if cur is not None else default


def _render(value: Any, ctx: dict):
    """把配置里的 {placeholder} 替换成请求参数；支持整值替换（保留数字/列表类型）。"""
    if isinstance(value, str):
        m = _PLACEHOLDER.fullmatch(value)
        if m:
            return ctx.get(m.group(1))
        return _PLACEHOLDER.sub(lambda mm: "" if ctx.get(mm.group(1)) is None else str(ctx.get(mm.group(1))), value)
    if isinstance(value, dict):
        return {k: _render(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [_render(v, ctx) for v in value]
    return value


class GenericHttpAdapter(BaseAdapter):
    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.base_url = (cfg.get("base_url") or "").rstrip("/")
        self._session = requests.Session()
        self._token: str | None = None

    # ---------- 鉴权 ----------
    def _auth_headers(self) -> dict:
        auth = self.cfg.get("auth") or {}
        typ = auth.get("type", "none")
        headers: dict = {}
        if typ == "none":
            return headers
        if typ in ("bearer", "header"):
            if typ == "bearer":
                if self._token is None:
                    self._token = auth.get("token", "")
                headers[auth.get("header", "Authorization")] = auth.get("prefix", "Bearer ") + (self._token or "")
            else:
                headers[auth.get("header", "X-Api-Key")] = auth.get("value", "")
            return headers
        if typ == "login":
            if self._token is None:
                url = self.base_url + auth.get("login_url", "/login")
                method = (auth.get("login_method") or "POST").upper()
                ctx = {"username": auth.get("username", ""), "password": auth.get("password", "")}
                body = _render(auth.get("login_body") or {}, ctx)
                try:
                    r = self._session.request(method, url, json=body, headers=auth.get("login_headers") or {}, timeout=30)
                    j = r.json()
                except Exception as e:  # noqa: BLE001
                    raise QuoteError(f"{self.label} 登录接口调用失败：{e}")
                token = _dig(j, auth.get("login_token_path", "data.token"))
                if not token:
                    raise QuoteError(f"{self.label} 登录失败：未取到 token（{j.get('msg') or j.get('message') or '未知'}）")
                self._token = str(token)
            headers[auth.get("header", "Authorization")] = auth.get("prefix", "Bearer ") + self._token
            return headers
        return headers

    # ---------- 元数据 ----------
    def meta(self) -> dict:
        m = self.cfg.get("meta") or {}
        return {
            "productLarge": m.get("productLarge") or [],
            "warehouses": m.get("warehouses") or [],
            "destinations": m.get("destinations") or [],
            "fbaWarehouses": m.get("fbaWarehouses") or [],
            "goodsTypes": m.get("goodsTypes") or [{"code": "PH", "name": "普货"}],
            "packings": m.get("packings") or [{"code": "WPX", "name": "WPX"}],
        }

    # ---------- 查价 ----------
    def _map_item(self, it: dict, mapping: dict, root: dict) -> dict:
        row: dict = {}
        for our_key, src_path in mapping.items():
            if isinstance(src_path, str) and src_path.startswith("$"):
                row[our_key] = _dig(root, src_path[1:])
            else:
                row[our_key] = _dig(it, src_path)
        return row

    def _apply_tab_filter(self, rows: list[dict], req: dict) -> list[dict]:
        tf = (self.cfg.get("quote") or {}).get("tab_filter") or {}
        by_id = tf.get("by_product_large_id") or {}
        plid = req.get("productLargeId")
        if plid is None or not by_id:
            return rows
        keywords = by_id.get(str(plid))
        if not keywords:
            return rows
        fields = tf.get("fields") or ["productName", "productCode", "productLargeName"]
        kws = [str(k).lower() for k in keywords]
        out = []
        for r in rows:
            text = " ".join(str(r.get(f) or "") for f in fields).lower()
            if any(k in text for k in kws):
                out.append(r)
        return out

    def quote(self, req: dict) -> list[dict]:
        q = self.cfg.get("quote") or {}
        url = self.base_url + (q.get("url") or "/quote")
        method = (q.get("method") or "POST").upper()
        ctx = dict(req)
        ctx["goodsType"] = (req.get("goodsTypes") or ["PH"])[0]
        ctx["goodsTypes0"] = ctx["goodsType"]
        ctx["productLargeId"] = req.get("productLargeId")
        headers = {"Content-Type": "application/json"}
        headers.update(q.get("headers") or {})
        headers.update(self._auth_headers())
        body = _render(q.get("body") or {}, ctx)
        try:
            if method == "GET":
                r = self._session.get(url, params=body, headers=headers, timeout=30)
            else:
                r = self._session.request(method, url, json=body, headers=headers, timeout=30)
            try:
                j = r.json()
            except ValueError:
                j = None
        except Exception as e:  # noqa: BLE001
            raise QuoteError(f"{self.label} 查价接口调用失败：{e}")
        if isinstance(j, dict) and (j.get("ok") is False or (not getattr(r, "ok", True) and (j.get("error") or j.get("message")))):
            raise QuoteError(f"{self.label} 查价失败：{j.get('error') or j.get('message') or '未知错误'}")
        if j is None:
            raise QuoteError(f"{self.label} 查价失败：接口返回非 JSON（HTTP {getattr(r, 'status_code', '?')}）")
        if not getattr(r, "ok", True):
            raise QuoteError(f"{self.label} 查价失败：HTTP {r.status_code} {str(j)[:200]}")
        items = _dig(j, q.get("list_path", "data"))
        if not isinstance(items, list):
            raise QuoteError(f"{self.label} 返回格式不符合预期：{str(j)[:200]}")
        mapping: dict = q.get("mapping") or {}
        otherfee_mapping: dict = q.get("otherfee_mapping") or {}
        exc_field = q.get("exception_field", "exception")
        out = []
        for it in items:
            row = self._map_item(it, mapping, j)
            if exc_field:
                row["exception"] = _dig(it, exc_field, "") or ""
            else:
                row["exception"] = ""
            # 附加费明细字段映射（如 surcharges -> ardedName/charge/formula/remark）
            if otherfee_mapping and isinstance(row.get("otherfeeList"), list):
                mapped_list = []
                for fee in row["otherfeeList"]:
                    if isinstance(fee, dict):
                        mapped_list.append({k: _dig(fee, v) for k, v in otherfee_mapping.items()})
                    else:
                        mapped_list.append(fee)
                row["otherfeeList"] = mapped_list
            # 备注字符串 -> remarkList 结构
            if isinstance(row.get("remarkList"), str):
                s = row["remarkList"].strip()
                row["remarkList"] = [{"remark": s}] if s else []
            out.append(row)
        # 不可用渠道（折叠为异常条目，便于统计原因分布）
        un_path = q.get("unavailable_list_path")
        if un_path:
            unavailable = _dig(j, un_path) or []
            reason_field = q.get("unavailable_reason_field", "reason")
            name_field = q.get("unavailable_name_field", "channelName")
            for it in unavailable if isinstance(unavailable, list) else []:
                if not isinstance(it, dict):
                    continue
                out.append({
                    "productName": _dig(it, name_field, ""),
                    "exception": _dig(it, reason_field, "") or "不可用",
                })
        out = self._apply_tab_filter(out, req)
        return out
