"""均辉（www.hecny.cc，JSP 老站）查价适配器。

从浏览器抓包还原出的流程：
1. 登录：POST {base}/operlogin（表单 name=用户代码、pwd=密码）→ 返回后台框架页（含 iframe /welcome.htm）；
   会话靠 JSESSIONID cookie，失败时返回的仍是登录页（含 loginForm / name="pwd"）。
2. 查价：POST {base}/straight/straightBestPrice/list.action（表单，Referer 为 /straight/PriceList.shtml）
   字段：countCode=国家代码（如 US）、hawbTypeId=2 包裹 / 1 文件、type=ALL 所有渠道 / OTH 快递 / PST 小包 / SPL 专线、
        wt=重量 KG
3. 响应是 JSP 渲染的 HTML 表格（不是 JSON）：
   <table class="table ..."> 表头 12 列：
     序列、渠道代码、渠道名称、是否换发票、国家、重量、单价、挂号费、燃油率%、排仓费、旺季/紧急附加费、费用(含燃油)
   每个数据行 <tr class="text-c" ...> 有 12 个 <td>，紧跟一个 <tr class="text-l" style="display:none">
   （<td colspan="11">说明：…</td>）是渠道备注。
   实测（US、20KG）：费用(含燃油) ≈ 单价×重量 + 挂号费 + 排仓费 + 旺季/紧急附加费（误差 < 0.1 元，四舍五入），
   即「单价」本身已含燃油（燃油率% 仅作展示）。
   页面只收一个「重量 KG」：收费重按 max(实重, 体积 CBM×1e6÷vol_divisor) 近似（vol_divisor 默认 6000，可配置）。
"""
from __future__ import annotations

import html as html_lib
import os
import re
import threading
import time
from html.parser import HTMLParser

import requests

from .base import BaseAdapter, QuoteError
from .itdida import TAB_GROUPS
from .kuajingv5 import tab_group

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36")
DEFAULT_BASE_URL = "https://www.hecny.cc"
LOGIN_PATH = "/operlogin"
QUERY_PATH = "/straight/straightBestPrice/list.action"
QUERY_PAGE = "/straight/PriceList.shtml"

# 数据行 12 列的列序
COL_SEQ, COL_CODE, COL_NAME, COL_INVOICE, COL_COUNTRY, COL_WEIGHT, COL_UNIT, \
    COL_REG, COL_FUEL_RATE, COL_STORAGE, COL_PEAK, COL_TOTAL = range(12)
DATA_COLS = 12


def _num(text: str):
    """从单元格文本里取数字（去掉千分位逗号、货币符号等）。"""
    if text is None:
        return None
    s = str(text).replace(",", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _clean_text(text: str) -> str:
    """多行文本规整：去掉行尾空白、压缩空行、去掉首尾空白。"""
    if not text:
        return ""
    s = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = [ln.strip() for ln in s.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln == "" and (not out or out[-1] == ""):
            continue
        out.append(ln)
    return "\n".join(out).strip()


class _TableParser(HTMLParser):
    """收集页面里所有 <tr> 的 class 和单元格文本（td/th），<br> 记为换行。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self._row: dict | None = None
        self._cell: list[str] | None = None
        self._cell_is_td = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "tr":
            self._row = {"cls": (dict(attrs).get("class") or ""), "cells": [], "td_count": 0}
            self._cell = None
        elif t in ("td", "th") and self._row is not None:
            self._cell = []
            self._cell_is_td = (t == "td")
        elif t == "br" and self._cell is not None:
            self._cell.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("td", "th") and self._row is not None and self._cell is not None:
            text = html_lib.unescape("".join(self._cell))
            self._row["cells"].append(text)
            if self._cell_is_td:
                self._row["td_count"] += 1
            self._cell = None
        elif t == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
            self._cell = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def parse_quotes_html(page: str) -> list[dict]:
    """解析 list.action 返回的 HTML 表格，返回渠道列表（含 remark）。"""
    p = _TableParser()
    p.feed(page or "")
    p.close()
    out: list[dict] = []
    rows = p.rows
    i = 0
    while i < len(rows):
        r = rows[i]
        cells = [c.strip() for c in r["cells"]]
        # 数据行：12 个 td（表头行是 th，td_count == 0；备注行只有 1 个 td）
        if r.get("td_count", 0) >= DATA_COLS and len(cells) >= DATA_COLS and re.fullmatch(r"\d+", cells[COL_SEQ] or ""):
            remark = ""
            if i + 1 < len(rows) and "text-l" in (rows[i + 1].get("cls") or "") and rows[i + 1]["cells"]:
                remark = _clean_text(rows[i + 1]["cells"][0])
                i += 1
            out.append({
                "seq": int(cells[COL_SEQ]),
                "code": cells[COL_CODE],
                "name": _clean_text(cells[COL_NAME]),
                "invoice": cells[COL_INVOICE],
                "country": cells[COL_COUNTRY].upper(),
                "weight": _num(cells[COL_WEIGHT]),
                "unitPrice": _num(cells[COL_UNIT]),
                "regFee": _num(cells[COL_REG]) or 0.0,
                "fuelRate": _num(cells[COL_FUEL_RATE]),
                "storageFee": _num(cells[COL_STORAGE]) or 0.0,
                "peakFee": _num(cells[COL_PEAK]) or 0.0,
                "total": _num(cells[COL_TOTAL]),
                "remark": remark,
            })
        i += 1
    return out


def looks_logged_in(page: str) -> bool:
    """登录成功后的框架页含 welcome.htm iframe；登录页含 loginForm / name="pwd"。"""
    if not page:
        return False
    low = page
    if 'name="pwd"' in low or "loginForm" in low:
        return False
    return ("welcome.htm" in low) or ("Hui-article-box" in low) or ("我的桌面" in low)


class JunhuiAdapter(BaseAdapter):
    """均辉速递（hecny.cc）适配器：表单登录 + HTML 表格解析。"""

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.base_url = (cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.env_prefix = cfg.get("env_prefix") or self.id.upper()
        self.username = str(cfg.get("username") or os.environ.get(self.env_prefix + "_USERNAME", "") or "").strip()
        self.password = str(cfg.get("password") or os.environ.get(self.env_prefix + "_PASSWORD", "") or "").strip()
        # 页面只收一个「重量 KG」：体积重按 CBM×1e6÷除数 折算，取实重与体积重的较大值
        self.vol_divisor = float(cfg.get("vol_divisor", 6000))
        self.channel_type = cfg.get("channel_type") or "ALL"
        self._lock = threading.Lock()
        self._logged_in = False
        self._login_ts = 0.0
        self._session = requests.Session()

    # ---------- 底层 ----------
    def _base_headers(self) -> dict:
        return {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Origin": self.base_url,
        }

    # ---------- 登录 ----------
    def _login(self) -> None:
        if not self.username:
            raise QuoteError(f"未配置 {self.label} 账号（config/systems.json → username/password 或环境变量 "
                             f"{self.env_prefix}_USERNAME/{self.env_prefix}_PASSWORD）")
        try:
            r = self._session.post(self.base_url + LOGIN_PATH,
                                   data={"name": self.username, "pwd": self.password},
                                   headers={**self._base_headers(), "Referer": self.base_url + "/"},
                                   timeout=30, allow_redirects=True)
        except requests.RequestException as e:
            raise QuoteError(f"{self.label}登录失败：{e}")
        if r.status_code != 200:
            raise QuoteError(f"{self.label}登录失败：登录接口返回 HTTP {r.status_code}")
        if not looks_logged_in(r.text):
            raise QuoteError(f"{self.label}登录失败：账号或密码错误（请检查 {self.env_prefix}_USERNAME/"
                             f"{self.env_prefix}_PASSWORD 或 config/systems.local.json）")
        self._logged_in = True
        self._login_ts = time.time()

    def _ensure_login(self, force: bool = False) -> None:
        with self._lock:
            if not force and self._logged_in and (time.time() - self._login_ts) < 6 * 3600:
                return
            self._logged_in = False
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

    def _query(self, dest_code: str, hawb_type_id: str, wt: float) -> str:
        data = {
            "countCode": dest_code,
            "hawbTypeId": hawb_type_id,
            "type": self.channel_type,
            "wt": ("%g" % wt),
        }
        headers = {**self._base_headers(), "Referer": self.base_url + QUERY_PAGE,
                   "Content-Type": "application/x-www-form-urlencoded"}
        r = self._session.post(self.base_url + QUERY_PATH, data=data, headers=headers, timeout=40)
        if r.status_code != 200:
            raise QuoteError(f"{self.label}查价接口返回 HTTP {r.status_code}")
        if not getattr(r, "encoding", None):
            r.encoding = "utf-8"
        return r.text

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
        hawb_type_id = str(self.cfg.get("hawb_type_id") or ("1" if packing == "DOC" else "2"))
        hawb_label = "文件" if hawb_type_id == "1" else "包裹"

        self._ensure_login()
        page = self._query(dest_code, hawb_type_id, weig)
        if 'name="pwd"' in page and "loginForm" in page:
            # 会话过期：重登后再查一次
            self._ensure_login(force=True)
            page = self._query(dest_code, hawb_type_id, weig)
            if 'name="pwd"' in page and "loginForm" in page:
                raise QuoteError(f"{self.label}查价失败：登录状态失效（请检查账号是否被限制）")
        rows = parse_quotes_html(page)
        dest_name = req.get("destName") or ""
        mapped = [self._map_row(x, dest_name, hawb_label) for x in rows]
        return self._apply_tab_filter(mapped, req.get("productLargeId"))

    @staticmethod
    def _map_row(x: dict, dest_name: str = "", hawb_label: str = "包裹") -> dict:
        code = x.get("code") or ""
        name = x.get("name") or code
        wt = x.get("weight")
        unit = x.get("unitPrice")
        total = x.get("total")
        reg = x.get("regFee") or 0.0
        storage = x.get("storageFee") or 0.0
        peak = x.get("peakFee") or 0.0
        # 单价已含燃油：运费 = 单价 × 重量；总费用 = 运费 + 挂号费 + 排仓费 + 旺季/紧急附加费（页面数值）
        yf = round(unit * wt, 2) if (unit is not None and wt is not None) else None
        other = round(reg + storage + peak, 2)
        fees = []
        if reg:
            fees.append({"ardedCode": "REG", "ardedName": "挂号费", "charge": reg, "formula": "", "remark": ""})
        if storage:
            fees.append({"ardedCode": "STORAGE", "ardedName": "排仓费", "charge": storage, "formula": "", "remark": ""})
        if peak:
            fees.append({"ardedCode": "PEAK", "ardedName": "旺季/紧急附加费", "charge": peak, "formula": "", "remark": ""})
        unit_total = round(total / wt, 2) if (total is not None and wt) else None
        remark = x.get("remark") or ""
        return {
            "productId": x.get("seq"),
            "productName": name,
            "productCode": code,
            "productLargeName": tab_group(code, name),
            "productCategoryName": code,
            "destName": x.get("country") or dest_name,
            "chargeUnit": "KG",
            "weig": wt,
            "divSize": None,
            "chargeYf": yf,
            "chargeYfNoFuel": yf,
            "fuelCharge": None,          # 单价已含燃油，页面不单列燃油金额
            "fuelRate": x.get("fuelRate"),
            "formulaYf": (f"单价 {unit} × 重量 {wt}（单价已含燃油）" if unit is not None else ""),
            "otherfeeStandard": other,
            "otherfeeList": fees,
            "totalChargeStandard": total,
            "totalChargeUnitSum": unit_total,
            "aging": None,
            "agingText": "",
            "zoneSchemeZoneName": "",
            "ruleFlipName": "",
            "quoteGroupName": code,
            "standardCur": "RMB",
            "remarkList": [remark] if remark else [],
            "usableGoodsTypes": hawb_label,
            "exception": "",
            # 以下字段进入 extra，方便前端/排查
            "invoiceSwap": x.get("invoice") or "",
            "fuelIncludedInUnitPrice": True,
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
