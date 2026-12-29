"""凯利德·跨境Q5（kld.intelink.net.cn）适配器。

已还原的鉴权算法（来自前端 bundle）：
- nonce: 8 位随机字母数字
- sign = MD5( base64( 按 key 排序的 "k=v&k=v" ) + "I1j0l9n4DF3Aac|spP03DGqd4msbb" ).upper()
  参与签名的对象 = {timestamp, nonce, version:"1.0", token} + 请求体字段
- token 头 = base64(JSON.stringify({timestamp, nonce, token, companyId}))，再替换 a→- c→# x→^ M→$
- 登录：POST /usr/user/login/passwd（passwd 为 base64(密码)）→ 取 data.token、data.userInfo.id
        POST /mms/member/login（带 token）→ 取会员信息（membershipId / salesUserId / saleStatId）
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import string
import threading
import time
from pathlib import Path

import requests

from .base import BaseAdapter, QuoteError

SIGN_SALT = "I1j0l9n4DF3Aac|spP03DGqd4msbb"
NONCE_CHARS = string.ascii_letters + string.digits
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")

ROOT = Path(__file__).resolve().parent.parent
META_DIR = ROOT / "data" / "meta"
META_TTL_SECONDS = 12 * 3600


def _b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def make_nonce(n: int = 8) -> str:
    return "".join(random.choice(NONCE_CHARS) for _ in range(n))


def make_sign(params: dict) -> str:
    parts = []
    for k in sorted(params.keys()):
        v = params[k]
        if v or v == 0:
            parts.append(f"{k}={v}")
    raw = "&".join(parts)
    if not raw:
        return ""
    return hashlib.md5((_b64(raw) + SIGN_SALT).encode("utf-8")).hexdigest().upper()


def make_token_header(ts: int, nonce: str, token: str, company_id: int) -> str:
    obj = {"timestamp": ts, "nonce": nonce, "token": token, "companyId": company_id}
    s = _b64(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))
    return s.replace("a", "-").replace("c", "#").replace("x", "^").replace("M", "$")


class KldAdapter(BaseAdapter):
    """实时调用跨境Q5接口的适配器（纯 Python requests 实现）。"""

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.base_url = cfg.get("base_url", "https://kld.intelink.net.cn").rstrip("/")
        self.company = str(cfg.get("company", "10494"))
        self.company_id = int(cfg.get("company_id", self.company))
        self.system_code = cfg.get("system_code", "MMS.WEB.C")
        # 同一套「跨境Q5」平台被多家货代使用（kld / dtdcn …）：元数据缓存按系统 id 分文件，
        # 账号密码按系统 id 取环境变量 <ID>_USERNAME / <ID>_PASSWORD（kld → KLD_*）。
        self.env_prefix = cfg.get("env_prefix") or self.id.upper()
        self.meta_cache = META_DIR / f"{self.id}_meta.json"
        # 账号密码优先读配置；配置文件里留空时从环境变量读取（避免把凭据写进文件）
        self.username = str(cfg.get("username") or os.environ.get(self.env_prefix + "_USERNAME", "") or "").strip()
        self.password = str(cfg.get("password") or os.environ.get(self.env_prefix + "_PASSWORD", "") or "").strip()
        self._lock = threading.Lock()
        self._token: str | None = None
        self._token_ts: float = 0.0
        self._member: dict = {}
        self._meta_cache: dict | None = None
        self._meta_ts: float = 0.0

    # ---------- 底层请求 ----------
    def _headers(self, body: dict | None = None, with_sign: bool = False) -> dict:
        ts = int(time.time() * 1000)
        nonce = make_nonce()
        token = self._token or ""
        h = {
            "Content-Type": "application/json;charset=UTF-8" if body is not None else "application/json;charset=UTF-8",
            "version": "1.0",
            "token": make_token_header(ts, nonce, token, self.company_id),
            "locale": "zh-CN",
            "referer": f"{self.base_url}/oms/",
            "user-agent": UA,
        }
        if with_sign:
            u = {"timestamp": ts, "nonce": nonce, "version": "1.0", "token": token}
            u.update(body or {})
            h["sign"] = make_sign(u)
        return h

    def _post(self, path: str, body: dict, with_sign: bool = True) -> dict:
        r = requests.post(self.base_url + path, json=body,
                          headers=self._headers(body, with_sign=with_sign), timeout=30)
        if r.status_code != 200:
            raise QuoteError(f"接口 {path} 返回 HTTP {r.status_code}")
        try:
            j = r.json()
        except ValueError:
            raise QuoteError(f"接口 {path} 返回非 JSON 内容")
        return j

    def _get(self, path: str, params: dict | None = None) -> dict:
        r = requests.get(self.base_url + path, params=params,
                         headers=self._headers(None, with_sign=False), timeout=30)
        if r.status_code != 200:
            raise QuoteError(f"接口 {path} 返回 HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError:
            raise QuoteError(f"接口 {path} 返回非 JSON 内容")

    # ---------- 登录 ----------
    def _ensure_login(self, force: bool = False) -> None:
        with self._lock:
            if not force and self._token and (time.time() - self._token_ts) < 6 * 3600:
                return
            if not self.username:
                raise QuoteError(f"未配置 {self.id} 账号（config/systems.json → username/password 或环境变量 "
                                 f"{self.env_prefix}_USERNAME/{self.env_prefix}_PASSWORD）")
            passwd_b64 = base64.b64encode(self.password.encode("utf-8")).decode("ascii")
            j = self._post("/usr/user/login/passwd", {
                "company": self.company,
                "systemCode": self.system_code,
                "userNo": self.username,
                "passwd": passwd_b64,
            })
            if str(j.get("code")) != "0" or not (j.get("data") or {}).get("token"):
                raise QuoteError(f"登录失败：{j.get('msg') or '未知错误'}")
            data = j["data"]
            self._token = data["token"]
            self._token_ts = time.time()
            user_id = (data.get("userInfo") or {}).get("id")
            # 会员登录
            j2 = self._post("/mms/member/login", {
                "company": self.company,
                "membershipSource": "ONLINE",
                "userId": user_id,
            })
            if str(j2.get("code")) == "0" and isinstance(j2.get("data"), dict):
                self._member = j2["data"]
            else:
                self._member = {}

    # ---------- 元数据 ----------
    def meta(self) -> dict:
        if self._meta_cache and (time.time() - self._meta_ts) < META_TTL_SECONDS:
            return self._meta_cache
        # 先读本地缓存
        if self.meta_cache.exists():
            try:
                cached = json.loads(self.meta_cache.read_text(encoding="utf-8"))
                if cached and (time.time() - self.meta_cache.stat().st_mtime) < META_TTL_SECONDS:
                    self._meta_cache = cached
                    self._meta_ts = time.time()
                    return cached
            except Exception:
                pass
        try:
            meta = self._fetch_meta_remote()
            self.meta_cache.parent.mkdir(parents=True, exist_ok=True)
            self.meta_cache.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            self._meta_cache = meta
            self._meta_ts = time.time()
            return meta
        except Exception:
            if self.meta_cache.exists():
                cached = json.loads(self.meta_cache.read_text(encoding="utf-8"))
                self._meta_cache = cached
                self._meta_ts = time.time()
                return cached
            raise

    def _fetch_meta_remote(self) -> dict:
        self._ensure_login()
        pl = self._get("/prd/productLarge/guest/limit", {"company": self.company, "n": 18})
        product_large = [{"id": x.get("id"), "name": x.get("productLargeName")}
                         for x in (pl.get("data") or []) if x.get("productLargeName")]
        det = self._get(f"/prd/productLarge/guest/0/noisolate/details",
                        {"id": 0, "company": self.company})
        d = det.get("data") or {}
        dest = [{"id": x.get("id"), "destCode": x.get("destCode", ""), "destName": x.get("destName", "")}
                for x in (d.get("destEsDTOS") or []) if x.get("destCode")]
        fba = [{"id": x.get("id"), "destId": x.get("destId"), "destCode": x.get("destCode", ""),
                "destName": x.get("destName", ""), "whCode": x.get("whCode", ""), "whName": x.get("whName", "")}
               for x in (d.get("fbaWhEsDTOS") or []) if x.get("whCode")]
        try:
            st = self._get("/org/stat/calltable")
            warehouses = [{"id": x.get("id"), "code": x.get("statCode", ""), "name": x.get("statName", "")}
                          for x in (st.get("data") or []) if x.get("statType") == "ZYC"]
        except QuoteError:
            # 个别公司（如鼎泰达）该接口校验不同；仓库列表可由配置提供，不影响目的地/产品大类
            warehouses = self.cfg.get("warehouses") or []
        goods = self.cfg.get("goodsTypes") or [
            {"code": "PH", "name": "普货"}, {"code": "DD", "name": "带电"},
            {"code": "NZDC", "name": "内置电池(NZDC)"}, {"code": "PTDC", "name": "配套电池(PTDC)"},
            {"code": "PI969", "name": "PI969"}, {"code": "PI970", "name": "PI970"},
        ]
        packings = [{"code": "WPX", "name": "WPX(纸箱)"}, {"code": "DOC", "name": "DOC(文件)"},
                    {"code": "PAK", "name": "PAK(包裹)"}]
        return {
            "productLarge": product_large,
            "warehouses": warehouses,
            "destinations": dest,
            "fbaWarehouses": fba,
            "goodsTypes": goods,
            "packings": packings,
            "companyId": self.company_id,
        }

    # ---------- 查价 ----------
    def _resolve_ids(self, req: dict) -> tuple:
        """不同公司（kld / dtdcn …）的目的地 id、仓库 id 各自独立：
        前端传来的 destId/withStatId 是 kld 的编号，这里按 destCode / statCode / statName
        在各自公司的元数据里重新映射；映射不到就沿用请求里的值。"""
        dest_id = req.get("destId")
        stat_id = req.get("withStatId")
        dest_code = str(req.get("destCode") or "").strip().upper()
        stat_code = str(req.get("statCode") or "").strip().upper()
        stat_name = str(req.get("statName") or "").strip()
        try:
            meta = self.meta()
        except Exception:  # noqa: BLE001
            return dest_id, stat_id
        if dest_code:
            for d in meta.get("destinations") or []:
                if str(d.get("destCode") or "").strip().upper() == dest_code and d.get("id") is not None:
                    dest_id = d["id"]
                    break
        for w in meta.get("warehouses") or []:
            w_code = str(w.get("code") or "").strip().upper()
            w_name = str(w.get("name") or "").strip()
            if (stat_code and w_code == stat_code) or (stat_name and w_name == stat_name):
                if w.get("id") is not None:
                    stat_id = w["id"]
                break
        else:
            # 本公司没有这个仓库（例如鼎泰达只有「总部/打单客户」）：不能用别家公司的 withStatId
            if self.id != "kld":
                stat_id = self.cfg.get("default_warehouse_id")
        return dest_id, stat_id

    def quote(self, req: dict) -> list[dict]:
        self._ensure_login()
        dest_id, stat_id = self._resolve_ids(req)
        # kld 账号的会员/业务员默认值只对 kld 生效；其他公司以 /mms/member/login 返回为准
        is_kld = self.id == "kld"
        body = {
            "pcs": req.get("pcs", 1),
            "volcbm": str(req.get("volcbm", "")),
            "actual": str(req.get("actual", "")),
            "goodsTypes": req.get("goodsTypes") or ["PH"],
            "productCategoryIds": req.get("productCategoryIds"),
            "destId": dest_id,
            "reWhCode": req.get("reWhCode") or "",
            "packing": req.get("packing") or "WPX",
            "productLargeId": req.get("productLargeId"),
            "productIds": [],
            "withStatId": stat_id,
            "quoteScene": "GENERAL",
            "standardCur": "CNY",
            "pcsList": req.get("pcsList") or [],
            "originalPcsList": [],
            "membershipId": self._member.get("id") or self.cfg.get("membership_id", 165383 if is_kld else None),
            "sortType": req.get("sortType") or "PRICE",
            "saleStatId": self._member.get("saleStatId") or self.cfg.get("sale_stat_id", stat_id),
            "salesUserId": self._member.get("maintenanceUserId") or self.cfg.get("sales_user_id", 24324 if is_kld else None),
            "systemCode": self.system_code,
            "reZip": req.get("reZip") or "",
            "reCity": req.get("reCity") or "",
            "reState": req.get("reState") or "",
            "reAddr": req.get("reAddr") or "",
        }
        j = self._post("/prd/quote/v2/product", body, with_sign=True)
        if str(j.get("code")) != "0":
            # token 可能过期，强制重新登录后重试一次
            self._ensure_login(force=True)
            j = self._post("/prd/quote/v2/product", body, with_sign=True)
        if str(j.get("code")) != "0":
            raise QuoteError(f"查价失败：{j.get('msg') or '未知错误'}")
        return j.get("data") or []
