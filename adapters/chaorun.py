"""超润（chaorun.kingtrans.cn，K5 客服系统 JSP 老站）查价适配器。

从浏览器抓包还原出的流程：
1. 登录：GET {base}/nclient/Logon?action=getIsNeedCaptcha → JSON（当前返回 {}，publickey 为空＝不需要验证码/加密）；
   若返回 publickey（JSEncrypt 用的 RSA 公钥），则把密码 RSA(PKCS#1 v1.5) 加密后 base64 再提交。
   POST {base}/nclient/Logon?action=logon（表单 language=zh_CN、userid、password）→ 302 到
   /nclient/Logon?action=initMenu（后台框架页，含「退出系统」）。会话靠 JSESSIONID cookie。
2. 查价：POST {base}/nclient/CClientPrice?action=getAnalyse&isPage=1&pageflag=1（表单），字段：
   - orgLookup.country=国家代码（如 US，取国家下拉隐藏值）、orgLookup.countryname=国家中文名（如 美国）
   - weight=实重 KG
   - rwtype=材积类型：0 长宽高 / 1 立方米 / 2 除5000 / 3 除6000；len/width/height=长宽高；
     rwvalue=立方米数（rwtype=1 时）
   - goodstype=WPX 包裹 / DOC 文件 / PAK PAK袋；ptypeid=物品类别（空=全部，101=PH 等）
   - city / post=城市/邮编；logisticflag=1；logistic=业务类型（空=全部，10=UPS、16=FEDEX、17=DHL…）
   - 多件时用隐藏数组 cc_analyse_price_rweights / lths / wths / hths / nums（本次按单票总重+总体积提交）
3. 响应是 JSP 渲染的 HTML（约 190KB）：<table class="tablelist"> 表头 15 列
   渠道简写、目的地、结算重量、材积除、重量段、单价、燃油附加、金额、渠道加收、
   预计递送时间、可走物品、燃油费、报价备注、特殊备注、渠道限制。
   每个数据行（15 个 <td>）后面跟若干隐藏行：
   - 特殊备注 / 报价备注（可多段）/ 渠道限制 文本
   - 「渠道加收」明细表（条件、应收费用类别、币别、金额、计算公式）
   - 「渠道限制」表（限制条件、限制提示）
   实测：「金额 = 单价 × 结算重量」（单价已含燃油，页面的「燃油附加」列是燃油系数，如 1.39，仅作展示）；
   「渠道加收」列 = 明细表里有金额的条件性附加费合计（未计入金额，满足条件才会收）。
   结算重量由对方按各渠道自己的材积除数（材积除列）从「实重 + 立方米」算出。
"""
from __future__ import annotations

import base64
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
DEFAULT_BASE_URL = "https://chaorun.kingtrans.cn"
LOGIN_PAGE = "/new_index.jsp"
LOGIN_PATH = "/nclient/Logon?action=logon"
CAPTCHA_PATH = "/nclient/Logon?action=getIsNeedCaptcha"
QUERY_PATH = "/nclient/CClientPrice?action=getAnalyse&isPage=1&pageflag=1"
QUERY_PAGE = "/nclient/CClientPrice?action=getAnalyse"
COUNTRY_PATH = "/nclient/CCOrder?action=countryXml"

# 查询结果表 15 列的列序
COL_NAME, COL_DEST, COL_WEIGHT, COL_DIV, COL_SEGMENT, COL_UNIT, COL_FUEL, COL_AMOUNT, \
    COL_SURCHARGE, COL_AGING, COL_GOODS, COL_FUEL_FEE, COL_NOTE, COL_SPECIAL, COL_LIMIT = range(15)
DATA_COLS = 15


def _num(text):
    """从单元格文本取数字（去掉千分位逗号、货币符号等），取不到返回 None。"""
    if text is None:
        return None
    s = str(text).replace(",", "").replace("，", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def _clean_text(text: str) -> str:
    """多行文本规整：把页面里没转义的 </p> 当换行，压缩空行，去掉首尾空白。"""
    if not text:
        return ""
    s = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    s = re.sub(r"</p\s*>|<br\s*/?>|</br\s*>", "\n", s, flags=re.I)
    lines = [ln.strip() for ln in s.split("\n")]
    out: list[str] = []
    for ln in lines:
        if ln == "" and (not out or out[-1] == ""):
            continue
        out.append(ln)
    return "\n".join(out).strip()


class _TableParser(HTMLParser):
    """只收集 <table class="tablelist"> 内的所有 <tr>（含嵌套表），每行记单元格文本。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.in_table = False
        self.table_depth = None
        self.rows: list[dict] = []
        self._row: dict | None = None
        self._cell: list[str] | None = None
        self._div_id = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        t = tag.lower()
        if t == "table":
            self.depth += 1
            if not self.in_table and "tablelist" in (a.get("class") or ""):
                self.in_table = True
                self.table_depth = self.depth
        if not self.in_table:
            return
        if t == "tr":
            self._row = {"cells": [], "div": ""}
            self._cell = None
        elif t in ("td", "th") and self._row is not None:
            self._cell = []
        elif t == "br" and self._cell is not None:
            self._cell.append("\n")
        elif t == "div":
            self._div_id = a.get("id") or ""
            if self._row is not None and self._div_id and not self._row.get("div"):
                self._row["div"] = self._div_id

    def handle_endtag(self, tag):
        t = tag.lower()
        if not self.in_table:
            if t == "table":
                self.depth -= 1
            return
        if t in ("td", "th") and self._row is not None and self._cell is not None:
            self._row["cells"].append(html_lib.unescape("".join(self._cell)))
            self._cell = None
        elif t == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
            self._cell = None
        elif t == "table":
            if self.depth == self.table_depth:
                self.in_table = False
            self.depth -= 1

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def parse_quotes_html(page: str) -> list[dict]:
    """解析 getAnalyse 返回的 HTML，返回渠道列表（含加收明细、备注、限制）。"""
    p = _TableParser()
    p.feed(page or "")
    p.close()

    blocks: list[dict] = []
    cur: dict | None = None
    section = ""          # "" / "fees" / "limits"
    for r in p.rows:
        # div id 能直接区分区块（tr_table1_p_div_0 特殊备注、_div1_0 报价备注、_div2_0 加收、_div3_0 限制）
        div = (r.get("div") or "").split("_")
        cells = [c.strip() for c in r["cells"]]
        text = " ".join(cells).strip()

        if len(cells) >= DATA_COLS and cells[COL_NAME] and not re.fullmatch(r"渠道简写", cells[COL_NAME]):
            cur = {
                "name": _clean_text(cells[COL_NAME]),
                "dest": cells[COL_DEST],
                "weight": _num(cells[COL_WEIGHT]),
                "divSize": _num(cells[COL_DIV]),
                "weightSegment": _clean_text(cells[COL_SEGMENT]),
                "unitPrice": _num(cells[COL_UNIT]),
                "fuelText": cells[COL_FUEL],
                "fuelRate": _num(cells[COL_FUEL]),
                "amount": _num(cells[COL_AMOUNT]),
                "surcharge": _num(cells[COL_SURCHARGE]) or 0.0,
                "agingText": _clean_text(cells[COL_AGING]),
                "goods": _clean_text(cells[COL_GOODS]),
                "fuelFee": _num(cells[COL_FUEL_FEE]),
                "notes": [],
                "fees": [],
                "limits": [],
            }
            blocks.append(cur)
            section = ""
            continue
        if cur is None:
            continue

        # 加收明细表 / 限制表
        if len(cells) == 6 and cells[1] == "条件":
            section = "fees"
            continue
        if len(cells) == 3 and cells[1] == "限制条件":
            section = "limits"
            continue
        if section == "fees" and len(cells) == 6:
            cur["fees"].append({
                "condition": _clean_text(cells[1]),
                "name": _clean_text(cells[2]),
                "currency": _clean_text(cells[3]),
                "amount": _num(cells[4]),
                "formula": _clean_text(cells[5]),
            })
            continue
        if section == "limits" and len(cells) == 3:
            cur["limits"].append({"condition": _clean_text(cells[1]), "message": _clean_text(cells[2])})
            continue

        # 备注行：以「特殊备注:」「报价备注:」「渠道限制:」开头的单格文本
        if len(cells) == 1 and text:
            m = re.match(r"^(特殊备注|报价备注|渠道限制|备注)\s*[:：]\s*(.*)$", text, flags=re.S)
            if m:
                body = _clean_text(m.group(2))
                if body:
                    cur["notes"].append({"type": m.group(1), "text": body})
    return blocks


def looks_logged_in(page: str, url: str = "") -> bool:
    if url and "action=initMenu" in url:
        return True
    if not page:
        return False
    if "n_login_form" in page or "请输入用户名" in page:
        return False
    return ("退出系统" in page) or ("action=left" in page) or ("action=main" in page)


def _rsa_encrypt(public_key: str, password: str) -> str:
    """按 JSEncrypt 的方式用公钥（PKCS#1 v1.5）加密密码，返回 base64。"""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import padding
    except Exception as e:  # noqa: BLE001
        raise QuoteError(f"超润登录需要 RSA 加密密码，但当前环境缺少 cryptography 库：{e}")
    key_text = public_key.strip()
    if "BEGIN" not in key_text:
        key_text = "-----BEGIN PUBLIC KEY-----\n" + key_text + "\n-----END PUBLIC KEY-----"
    try:
        key = serialization.load_pem_public_key(key_text.encode("utf-8"))
        cipher = key.encrypt(password.encode("utf-8"), padding.PKCS1v15())
    except Exception as e:  # noqa: BLE001
        raise QuoteError(f"超润登录失败：RSA 加密密码出错（{e}）")
    return base64.b64encode(cipher).decode("ascii")


class ChaorunAdapter(BaseAdapter):
    """超润（K5 客服系统）适配器：表单登录 + HTML 表格解析。"""

    def __init__(self, cfg: dict):
        super().__init__(cfg)
        self.base_url = (cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.env_prefix = cfg.get("env_prefix") or self.id.upper()
        self.username = str(cfg.get("username") or os.environ.get(self.env_prefix + "_USERNAME", "") or "").strip()
        self.password = str(cfg.get("password") or os.environ.get(self.env_prefix + "_PASSWORD", "") or "").strip()
        self.goods_type_id = str(cfg.get("ptypeid") or "")       # 物品类别，空=全部
        self.logistic = str(cfg.get("logistic") or "")           # 业务类型，空=全部
        self.analyse_remote = bool(cfg.get("analyse_remote", False))
        self._lock = threading.Lock()
        self._logged_in = False
        self._login_ts = 0.0
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})

    # ---------- 登录 ----------
    def _login(self) -> None:
        if not self.username:
            raise QuoteError(f"未配置 {self.label} 账号（config/systems.json → username/password 或环境变量 "
                             f"{self.env_prefix}_USERNAME/{self.env_prefix}_PASSWORD）")
        password = self.password
        try:
            g = self._session.get(self.base_url + CAPTCHA_PATH, timeout=20,
                                  headers={"Referer": self.base_url + LOGIN_PAGE})
            j = g.json()
            pk = (j or {}).get("publickey") or ""
            if pk:
                password = _rsa_encrypt(pk, password)
        except QuoteError:
            raise
        except Exception:  # noqa: BLE001 —— 取不到公钥时按明文提交（当前站点 publickey 为空）
            pass
        try:
            r = self._session.post(self.base_url + LOGIN_PATH,
                                   data={"language": "zh_CN", "userid": self.username, "password": password},
                                   headers={"Referer": self.base_url + LOGIN_PAGE},
                                   timeout=30, allow_redirects=True)
        except requests.RequestException as e:
            raise QuoteError(f"{self.label}登录失败：{e}")
        if r.status_code != 200 or not looks_logged_in(r.text, getattr(r, "url", "") or ""):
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
    def _query(self, data: dict) -> str:
        r = self._session.post(self.base_url + QUERY_PATH, data=data,
                               headers={"Referer": self.base_url + QUERY_PAGE,
                                        "Content-Type": "application/x-www-form-urlencoded"},
                               timeout=60)
        if r.status_code != 200:
            raise QuoteError(f"{self.label}查价接口返回 HTTP {r.status_code}")
        if not getattr(r, "encoding", None) or r.encoding.lower() in ("iso-8859-1", "latin-1"):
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
        weight = actual if actual > 0 else round(volcbm * 1_000_000.0 / 6000.0, 2)
        packing = str(req.get("packing") or "WPX").upper()
        if packing not in ("WPX", "DOC", "PAK"):
            packing = "WPX"
        if volcbm > 0:
            rwtype, rwvalue, lwh = "1", ("%g" % volcbm), {"len": "", "width": "", "height": ""}
        else:
            rwtype, rwvalue, lwh = "0", "", {"len": "", "width": "", "height": ""}
        data = {
            "orgLookup.country": dest_code,
            "orgLookup.countryname": str(req.get("destName") or dest_code),
            "weight": ("%g" % weight),
            "rwtype": rwtype,
            **lwh,
            "cc_analyse_price_rweights": "",
            "cc_analyse_price_lths": "",
            "cc_analyse_price_wths": "",
            "cc_analyse_price_hths": "",
            "cc_analyse_price_nums": "",
            "rwvalue": rwvalue,
            "goodstype": packing,
            "showDataType": "1",
            "ptypeid": self.goods_type_id,
            "city": str(req.get("reCity") or ""),
            "logisticflag": "1",
            "logistic": self.logistic,
            "post": str(req.get("reZip") or ""),
        }
        if self.analyse_remote and (req.get("reZip") or req.get("reCity")):
            data["isAnalyseRas"] = "1"

        self._ensure_login()
        page = self._query(data)
        if "n_login_form" in page or "请输入用户名" in page:
            self._ensure_login(force=True)
            page = self._query(data)
        blocks = parse_quotes_html(page)
        dest_name = req.get("destName") or ""
        rows = [self._map_block(x, dest_name) for x in blocks]
        return self._apply_tab_filter(rows, req.get("productLargeId"))

    @staticmethod
    def _map_block(x: dict, dest_name: str = "") -> dict:
        name = x.get("name") or ""
        weight = x.get("weight")
        amount = x.get("amount")
        unit = x.get("unitPrice")
        fees = []
        for f in x.get("fees") or []:
            if f.get("amount") is None:
                continue
            fees.append({
                "ardedCode": "",
                "ardedName": f.get("name") or "",
                "charge": f.get("amount"),
                "formula": f.get("formula") or "",
                "remark": ("条件：" + f.get("condition")) if f.get("condition") else "",
            })
        notes = []
        for n in x.get("notes") or []:
            notes.append(f"{n.get('type')}：{n.get('text')}")
        for lim in x.get("limits") or []:
            msg = lim.get("message") or ""
            if msg:
                notes.append(f"渠道限制：{msg}")
        if x.get("surcharge"):
            notes.insert(0, f"渠道加收（条件性附加费合计，未计入金额）：{x['surcharge']:.2f}")
        fuel_text = str(x.get("fuelText") or "").strip()
        unit_total = round(amount / weight, 2) if (amount is not None and weight) else None
        return {
            "productName": name,
            "productCode": name,
            "productLargeName": tab_group(name, ""),
            "productCategoryName": tab_group(name, ""),
            "destName": x.get("dest") or dest_name,
            "chargeUnit": "KG",
            "weig": weight,
            "divSize": x.get("divSize"),
            "chargeYf": amount,
            "chargeYfNoFuel": None,
            "fuelCharge": None,              # 单价已含燃油，页面不单列燃油金额
            "fuelRate": x.get("fuelRate"),
            "formulaYf": (f"单价 {unit} × 结算重量 {weight}" if unit is not None else ""),
            "otherfeeStandard": x.get("surcharge") or 0.0,
            "otherfeeList": fees,
            "totalChargeStandard": amount,
            "totalChargeUnitSum": unit_total,
            "aging": None,
            "agingText": x.get("agingText") or "",
            "zoneSchemeZoneName": "",
            "ruleFlipName": "",
            "quoteGroupName": "",
            "standardCur": "RMB",
            "remarkList": notes,
            "usableGoodsTypes": x.get("goods") or "",
            "exception": "",
            # 以下进入 extra
            "weightSegment": x.get("weightSegment") or "",
            "fuelText": fuel_text,
            "fuelIncludedInUnitPrice": True,
            "channelSurcharge": x.get("surcharge") or 0.0,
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
