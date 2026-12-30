"""报价比价系统 测试。

运行：python -m pytest tests -q
实时接口用例（未设置环境变量时自动跳过）：
- kld 实时：需要环境变量 KLD_USERNAME / KLD_PASSWORD
- 祺胜·易抵达 实时：需要环境变量 ITDIDA_USERNAME / ITDIDA_PASSWORD
- 双系统融合实时：以上四个环境变量都要有
- 冠誉 实时：需要 GUANYU_USERNAME / GUANYU_PASSWORD
- 鼎泰达 实时：需要 DTD_USERNAME / DTD_PASSWORD
- 航宇 实时：需要 HANGYU_USERNAME / HANGYU_PASSWORD
- 永恒泰 实时：需要 YHT_USERNAME / YHT_PASSWORD
"""
import base64
import hashlib
import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest
import websocket

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import app as app_module  # noqa: E402
from adapters import create_adapter, normalize_quote, score_quotes, sort_quotes, summarize_exceptions  # noqa: E402
from adapters.base import QuoteError  # noqa: E402
from adapters.generic import GenericHttpAdapter, _dig, _render  # noqa: E402
from adapters.itdida import ItdidaAdapter, _clean_remark, make_digest, tab_group  # noqa: E402

client = TestClient(app_module.app)
US = 225160


def load_systems_cfg():
    return json.loads((ROOT / "config" / "systems.json").read_text(encoding="utf-8"))["systems"]


def get_cfg(system_id):
    return next(s for s in load_systems_cfg() if s["id"] == system_id)


# 通用适配器（generic_http）测试用配置：与 config/systems.example.json 里的模板结构一致
GENERIC_CFG = {
    "id": "generic", "label": "通用系统", "type": "generic_http", "enabled": True,
    "base_url": "https://generic.example.invalid",
    "auth": {"type": "none"},
    "quote": {
        "url": "/api/quotes/query", "method": "POST", "headers": {},
        "body": {"priceType": "sell", "countryCode": "{destCode}", "postcode": "{reZip}", "city": "{reCity}",
                 "province": "{reState}", "fbaCode": "{reWhCode}", "pcs": "{pcs}",
                 "actualWeight": "{actual}", "volumeCbm": "{volcbm}"},
        "list_path": "results", "exception_field": "exception",
        "unavailable_list_path": "unavailable", "unavailable_reason_field": "reason",
        "unavailable_name_field": "channelName",
        "otherfee_mapping": {"ardedName": "name", "charge": "amount", "formula": "typeLabel", "remark": "remark"},
        "tab_filter": {"fields": ["productName", "productCode"],
                       "by_product_large_id": {"1559": ["DHL"], "1560": ["FEDEX", "联邦"],
                                               "1561": ["UPS"], "1469": ["专线"]}},
        "mapping": {
            "productId": "channelId", "productName": "channelName", "productCode": "channelCode",
            "productLargeId": "groupId", "productLargeName": "groupName", "productCategoryId": "providerId",
            "productCategoryName": "providerName", "destName": "$query.countryName",
            "weig": "chargeableWeight", "divSize": "divisor", "formulaYf": "formula",
            "chargeYf": "baseFreight", "otherfeeStandard": "surchargeTotal", "totalChargeStandard": "total",
            "totalChargeUnitSum": "unitPrice", "otherfeeList": "surcharges", "remarkList": "remark",
            "agingText": "transitDays", "zoneSchemeZoneName": "zoneCode", "ruleFlipName": "matchedRule",
            "quoteGroupName": "groupName", "standardCur": "currency",
        },
    },
}


# 合成的 kld 风格原始报价条目（与真实响应字段一致）
def kld_item(**over):
    it = {
        "chargeUnit": "KG", "chargeYf": 913.97, "chargeYfCur": "CNY", "chargeYfNoFuel": 654.0,
        "chargeYfStandard": 913.97, "chargeYfUnitSum": 45.7, "createUserName": "杨敏", "destName": "美国",
        "divSize": 5000, "exch": 1, "formulaYf": "(654)*1.3975", "fuelCharge": 259.97, "fuelRate": 0.3975,
        "hikePlusPrice": 0, "isUsing": "Y", "manageFeeList": [], "managementfeeStandard": 0,
        "otherFeeUnitSum": 55.31,
        "otherfeeList": [
            {"ardedCode": "49", "ardedName": "国际处理费", "charge": 19.0, "formula": " 19",
             "remark": " 目的地 包含 (PR/波多黎各|US/美国) "},
            {"ardedCode": "677", "ardedName": "旺季附加费", "charge": 173.29, "formula": "( 20 * 6.2)*(1+0.3975)",
             "fuelCharge": 49.29, "remark": " 目的地 包含 (US/美国) "},
        ],
        "otherfeeStandard": 192.29, "productCategoryId": 4016, "productCategoryName": "UPS-JK",
        "productCode": "香港UPS进口红单Y22", "productId": 50155, "productLargeId": 1561,
        "productLargeName": "UPS", "productName": "香港UPS进口红单Y22", "quoteGroupName": "同行",
        "quoteId": 114839, "quoteMode": "CUSTOM", "quoteStartDate": 1797410478000,
        "remarkList": [{"isCategory": "N", "productId": 50155, "productRemarkType": "UNIFIED", "remark": "备注：此价格为进口到香港的价格"}],
        "ruleFlipId": 3259, "ruleFlipName": "单件取大累加", "runTime": 398, "standardCur": "CNY",
        "startQuoteMode": "CUSTOM", "systemChannelId": 50155, "totalChargeStandard": 1106.26,
        "totalChargeUnitSum": 55.31, "usableGoodsTypes": "PH,DD,NZDC,PTDC,PI969,PI970",
        "vol": 20.0, "volcbm": 0.1, "weig": 20.0, "zoneSchemeZoneName": "11",
    }
    it.update(over)
    return it


def kld_items():
    """3 条有效 + 2 条异常，模拟 kld 返回。"""
    return [
        kld_item(),
        kld_item(productId=50156, productName="香港UPS进口H1", productCode="香港UPS进口H1",
                 totalChargeStandard=1117.44, totalChargeUnitSum=55.87, chargeYf=925.15, chargeYfUnitSum=46.26),
        kld_item(productId=50157, productName="大陆UPS进口蓝单H7", productCode="大陆UPS进口蓝单H7",
                 totalChargeStandard=1156.57, totalChargeUnitSum=57.83, chargeYf=964.28, chargeYfUnitSum=48.21),
        kld_item(productId=60001, productName="某不可用渠道", exception="目的地未设置分区"),
        kld_item(productId=60002, productName="另一不可用渠道", exception="未找到重量段"),
    ]


# ---------- 归一化 / 评分 / 排序 ----------
def test_normalize_kld_item():
    q = normalize_quote(kld_item(), "kld", "凯利德")
    assert q["system"] == "kld" and q["systemLabel"] == "凯利德"
    assert q["productName"] == "香港UPS进口红单Y22"
    assert q["productLargeName"] == "UPS" and q["productCategoryName"] == "UPS-JK"
    assert q["weig"] == 20.0 and q["volcbm"] == 0.1 and q["divSize"] == 5000
    assert q["totalChargeStandard"] == 1106.26 and q["totalChargeUnitSum"] == 55.31
    assert q["otherfeeStandard"] == 192.29 and len(q["otherfeeList"]) == 2
    assert len(q["remarkList"]) == 1 and q["remarkList"][0]["remark"].startswith("备注")
    assert q["aging"] is None and q["agingText"] == ""
    assert q["exception"] == ""


def test_normalize_generic_item_with_aging_text():
    item = {"productName": "E2E-DHL红单", "totalChargeStandard": 472.0, "totalChargeUnitSum": 23.6,
            "agingText": "3-5个工作日", "remarkList": "渠道备注", "weig": "20", "divSize": "5000"}
    q = normalize_quote(item, "generic", "通用系统")
    assert q["agingText"] == "3-5个工作日" and q["aging"] is None
    assert q["remarkList"] == []  # 非列表一律归一为空列表（字符串由 generic 适配器转成列表）
    assert q["weig"] == 20.0 and q["divSize"] == 5000.0


def test_score_and_flags():
    valid = [normalize_quote(x, "kld", "凯利德") for x in kld_items() if not x.get("exception")]
    agg = score_quotes(valid)
    assert agg["minTotal"] == 1106.26 and agg["minUnit"] == 55.31
    cheapest = [q for q in valid if q["isLowestTotal"]]
    assert len(cheapest) == 1 and cheapest[0]["productId"] == 50155
    assert cheapest[0]["priceScore"] == 100.0
    q = cheapest[0]
    assert q["feeScore"] == 100 and q["agingScore"] == 60
    assert q["score"] == round(100 * 0.8 + 100 * 0.1 + 60 * 0.1, 1)  # 96.0
    assert q["isBestScore"] is True
    for x in valid:
        assert 0 < x["score"] <= 100
        assert x["priceScore"] <= 100


def test_fee_score_without_breakdown():
    items = [kld_item(productId=1, totalChargeStandard=100.0, otherfeeStandard=10.0, otherfeeList=[])]
    q = normalize_quote(items[0], "kld", "凯利德")
    score_quotes([q])
    assert q["feeScore"] == 60
    items2 = [kld_item(productId=2, totalChargeStandard=100.0, otherfeeStandard=0.0, otherfeeList=[])]
    q2 = normalize_quote(items2[0], "kld", "凯利德")
    score_quotes([q2])
    assert q2["feeScore"] == 100


def test_aging_score_when_present():
    a = normalize_quote(kld_item(productId=1, aging=3, totalChargeStandard=100.0), "x", "X")
    b = normalize_quote(kld_item(productId=2, aging=6, totalChargeStandard=100.0), "x", "X")
    score_quotes([a, b])
    assert a["agingScore"] == 100.0 and b["agingScore"] == 50.0


def test_sort_quotes():
    valid = [normalize_quote(x, "kld", "凯利德") for x in kld_items() if not x.get("exception")]
    score_quotes(valid)
    assert sort_quotes(valid, "PRICE")[0]["totalChargeStandard"] == 1106.26
    assert sort_quotes(valid, "SCORE")[0]["score"] == max(q["score"] for q in valid)
    assert sort_quotes(valid, "UNIT")[0]["totalChargeUnitSum"] == 55.31


def test_summarize_exceptions():
    items = kld_items()
    s = summarize_exceptions(items)
    assert {"reason": "目的地未设置分区", "count": 1} in s
    assert {"reason": "未找到重量段", "count": 1} in s
    assert sum(x["count"] for x in s) == 2


# ---------- 通用适配器 ----------
def test_dig_and_render():
    assert _dig({"a": {"b": [{"c": 1}]}}, "a.b.0.c") == 1
    assert _dig({"a": 1}, "x.y", "def") == "def"
    ctx = {"destCode": "US", "actual": "10", "pcs": 2}
    assert _render({"d": "{destCode}", "w": "{actual}", "n": "{pcs}", "x": "a-{destCode}"}, ctx) == {"d": "US", "w": "10", "n": 2, "x": "a-US"}


def test_generic_adapter_shape():
    """模拟一个 HTTP 报价接口的返回结构，验证配置映射、附加费、不可用原因、页签过滤。"""
    cfg = GENERIC_CFG
    fake_resp = {
        "ok": True,
        "query": {"countryCode": "US", "countryName": "美国", "pcs": 1, "actualWeight": 10, "volumeCbm": 0.1},
        "results": [
            {
                "channelId": 1, "channelCode": "E2E-DHL-US", "channelName": "E2E-DHL红单", "channelFullName": "",
                "groupName": "E2E快递", "providerId": 1, "providerName": "E2E服务商", "currency": "RMB",
                "transitDays": "3-5个工作日", "divisor": 5000, "zoneCode": "Z1", "matchedRule": "country",
                "chargeableWeight": 20, "baseFreight": 400, "surchargeTotal": 72, "total": 472, "unitPrice": 23.6,
                "formula": "20×20 + 燃油附加费 18%=72.00 = 472.00", "remark": "",
                "surcharges": [{"id": 1, "type": "fuel", "typeLabel": "燃油附加费", "name": "燃油附加费",
                                "calcModeLabel": "按比例", "value": 0.18, "amount": 72, "remark": ""}],
            }
        ],
        "unavailable": [
            {"channelId": 2, "channelCode": "E2E-UPS-US", "channelName": "E2E-UPS红单", "reason": "未找到该目的地对应的分区"}
        ],
        "summary": {"total": 2, "valid": 1, "invalid": 1},
    }
    fake = mock.Mock()
    fake.json.return_value = fake_resp
    with mock.patch("adapters.generic.requests.Session.request", return_value=fake) as m:
        adapter = GenericHttpAdapter(cfg)
        items = adapter.quote({"productLargeId": None, "destCode": "US", "destName": "美国", "reZip": "", "reCity": "",
                               "reState": "", "reWhCode": "", "pcs": 1, "actual": "10", "volcbm": "0.1"})
        # 校验请求体渲染
        call = m.call_args
        assert call.args[0] == "POST" and call.args[1].endswith("/api/quotes/query")
        assert call.kwargs["json"] == {"priceType": "sell", "countryCode": "US", "postcode": "", "city": "",
                                       "province": "", "fbaCode": "", "pcs": 1, "actualWeight": "10", "volumeCbm": "0.1"}
    assert len(items) == 2
    valid = [x for x in items if not x["exception"]]
    assert len(valid) == 1
    it = valid[0]
    assert it["productName"] == "E2E-DHL红单" and it["productCode"] == "E2E-DHL-US"
    assert it["destName"] == "美国"  # $query.countryName 根路径
    assert it["totalChargeStandard"] == 472.0 and it["totalChargeUnitSum"] == 23.6
    assert it["weig"] == 20.0 and it["divSize"] == 5000.0
    assert it["agingText"] == "3-5个工作日"
    assert it["otherfeeList"] == [{"ardedName": "燃油附加费", "charge": 72, "formula": "燃油附加费", "remark": ""}]
    assert it["remarkList"] == []
    unavailable = [x for x in items if x["exception"]]
    assert unavailable[0]["exception"] == "未找到该目的地对应的分区"
    # 归一化 + 评分
    nq = normalize_quote(it, "generic", "通用系统")
    assert nq["productCategoryName"] == "E2E服务商" and nq["productLargeName"] == "E2E快递"
    assert nq["agingText"] == "3-5个工作日" and nq["aging"] is None
    assert isinstance(nq["otherfeeList"], list) and isinstance(nq["remarkList"], list)


def test_generic_adapter_tab_filter():
    cfg = GENERIC_CFG
    fake = mock.Mock()
    fake.json.return_value = {
        "ok": True, "query": {"countryName": "美国"},
        "results": [
            {"channelId": 1, "channelCode": "E2E-DHL-US", "channelName": "E2E-DHL红单", "groupName": "E2E快递",
             "providerName": "E2E服务商", "chargeableWeight": 20, "baseFreight": 400, "surchargeTotal": 72,
             "total": 472, "unitPrice": 23.6, "formula": "f", "remark": "", "surcharges": [], "divisor": 5000},
            {"channelId": 3, "channelCode": "E2E-UPS-US", "channelName": "E2E-UPS红单", "groupName": "E2E快递",
             "providerName": "E2E服务商", "chargeableWeight": 20, "baseFreight": 500, "surchargeTotal": 90,
             "total": 590, "unitPrice": 29.5, "formula": "f", "remark": "", "surcharges": [], "divisor": 5000},
        ],
        "unavailable": [],
    }
    with mock.patch("adapters.generic.requests.Session.request", return_value=fake):
        adapter = GenericHttpAdapter(cfg)
        req = {"productLargeId": None, "destCode": "US", "pcs": 1, "actual": "10", "volcbm": "0.1"}
        assert len(adapter.quote(req)) == 2  # 全部产品不过滤
        req["productLargeId"] = 1559  # DHL 页签 -> 只保留名称/编码含 DHL 的
        dhl = adapter.quote(req)
        assert len(dhl) == 1 and dhl[0]["productName"] == "E2E-DHL红单"
        req["productLargeId"] = 1560  # FEDEX 页签 -> 无匹配
        assert adapter.quote(req) == []


def test_generic_adapter_error_message():
    """对方接口返回 400 + {error: ...} 时，应把对方的错误文案原样带给用户。"""
    cfg = GENERIC_CFG
    fake = mock.Mock()
    fake.ok = False
    fake.status_code = 400
    fake.json.return_value = {"error": "实重必须大于 0"}
    with mock.patch("adapters.generic.requests.Session.request", return_value=fake):
        adapter = GenericHttpAdapter(cfg)
        with pytest.raises(QuoteError) as ei:
            adapter.quote({"destCode": "US", "pcs": 1, "actual": "0", "volcbm": "0.1"})
    assert "实重必须大于 0" in str(ei.value)


def test_generic_adapter_login_auth():
    cfg = {
        "id": "other", "label": "其他系统", "type": "generic_http", "base_url": "https://example.invalid",
        "auth": {"type": "login", "login_url": "/login", "login_method": "POST",
                 "login_body": {"u": "{username}", "p": "{password}"},
                 "username": "acc", "password": "pw", "login_token_path": "data.token",
                 "header": "Authorization", "prefix": "Bearer "},
        "quote": {"url": "/quote", "method": "POST", "body": {"dest": "{destCode}"},
                  "list_path": "data.list", "exception_field": "err",
                  "mapping": {"productName": "name", "totalChargeStandard": "price.total"}},
    }
    login_resp = mock.Mock()
    login_resp.json.return_value = {"code": 0, "data": {"token": "T123"}}
    quote_resp = mock.Mock()
    quote_resp.json.return_value = {"data": {"list": [{"name": "渠道A", "price": {"total": 100.0}, "err": ""}]}}
    with mock.patch("adapters.generic.requests.Session.request", side_effect=[login_resp, quote_resp]) as m:
        adapter = GenericHttpAdapter(cfg)
        items = adapter.quote({"destCode": "US"})
    assert m.call_count == 2
    assert m.call_args_list[0].args[1].endswith("/login")
    assert m.call_args_list[0].kwargs["json"] == {"u": "acc", "p": "pw"}
    assert m.call_args_list[1].kwargs["headers"]["Authorization"] == "Bearer T123"
    assert items[0]["productName"] == "渠道A" and items[0]["totalChargeStandard"] == 100.0


# ---------- 祺胜·易抵达（itdida）适配器 ----------
ITDIDA_CFG = {
    "id": "itdida", "label": "祺胜·易抵达", "type": "itdida", "enabled": True,
    "base_url": "https://qsh.itdida.com/itdida-api", "subdomain": "qsh",
    "username": "BGGJ", "password": "pw", "wayTypeList": [0, 2],
}
QUERY_PATH = "/itdida-api/flash/price/query"
# 登录成功时易抵达返回的是三段式 JWT
JWT_PREFIX = "eyJhbGciOiJIUzI1NiJ9.eyJ0b2siOiIxIn0."


def itdida_single(**over):
    """合成的易抵达单条报价（queryPriceSingleResult.data，字段与真实推送一致）。"""
    it = {
        "id": "A1", "priceNo": "2612250014", "channelName": "美国联邦-6日达", "priceName": "美国联邦-6日达",
        "carrier": "FEDEX", "channelType": "FEDEX", "countryName": "美国", "departure": "深圳",
        "description": "14：00截单</br>纺织品加1元/KG", "tags": "同行报价",
        "chargeableWeight": 10.0, "volumeDivisor": 1000000, "costTime": 39,
        "freightValue": 600.0, "freightFuelCostsValue": 234.0, "freightFuelCostsRate": 0.39,
        "freightFuelCostsRateLabel": "39.0000%", "freightConversion": 834.0, "freightFormula": "",
        "freightUnitPrice": 60.0, "freightOilBearingUnitPrice": 83.4,
        "totalSurchargeConversion": 79.4, "totalSurchargeStr": "79.4 [RMB]",
        "summaryConversion": 913.4, "summaryConversionUnitPrice": 91.34,
        "moneyTotal": 913.4, "exchange": 1.0, "freightCurrency": "RMB", "area": 1,
        "fees": [{"costName": "运费", "value": 600.0, "fuelValue": 234.0, "total": 834.0},
                 {"costName": "进口处理费", "value": 79.4, "total": 79.4}],
        "surchargeNames": ["进口处理费"], "possibleSurchargeNames": ["偏远费"],
        "success": True, "errorMsg": "", "websocketSessionId": "SID",
    }
    it.update(over)
    return it


class FakeResp:
    def __init__(self, json_data=None, status_code=200, headers=None, text=None):
        self._json = json_data
        self.status_code = status_code
        self.headers = headers or {}
        self.ok = 200 <= status_code < 300
        self.text = text if text is not None else (json.dumps(json_data, ensure_ascii=False) if json_data is not None else "")

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeWS:
    """模拟 websocket-client 连接：recv 依次吐出 messages_fn() 生成的推送，之后超时。"""

    def __init__(self, messages_fn):
        self._messages_fn = messages_fn
        self._messages = None
        self.sent = []
        self.closed = False
        self.timeout = None

    def send(self, s):
        self.sent.append(s)

    def recv(self):
        if self._messages is None:
            self._messages = list(self._messages_fn())
        if self._messages:
            return json.dumps(self._messages.pop(0), ensure_ascii=False)
        raise websocket.WebSocketTimeoutException("timeout")

    def settimeout(self, t):
        self.timeout = t

    def close(self):
        self.closed = True


class ItdidaHarness:
    """把 ItdidaAdapter 的 HTTP / websocket 全部替换成内存假实现，记录请求。"""

    def __init__(self, models, singles, query_responses=None, country=None, login_resp=None):
        self.models = models
        self.singles = singles
        self.query_responses = list(query_responses or [])
        self.country = country if country is not None else [{"code": "US", "id": "C-US", "nameCn": "美国", "nameEn": "United States"}]
        self.login_resp = login_resp
        self.calls = []      # [(url, kwargs)]
        self.ws = None
        self.sid = None
        self.login_count = 0
        self.adapter = ItdidaAdapter(dict(ITDIDA_CFG))
        self.adapter._session.post = self._post
        self.adapter._session.get = self._get
        self._orig_create = websocket.create_connection

    def _post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.endswith("/login"):
            self.login_count += 1
            if self.login_resp is not None:
                return self.login_resp
            tok = JWT_PREFIX + "sig" + str(self.login_count)
            return FakeResp({"data": tok}, headers={"authorization": "Bearer " + tok})
        if url.endswith("/flash/autocomplete/countryFuzzy"):
            return FakeResp({"data": self.country})
        if url.endswith("/flash/price/query/session"):
            self.sid = kwargs["data"]["sessionId"]
            return FakeResp({"data": "CANCEL-1"})
        if url.endswith("/flash/price/query"):
            if self.query_responses:
                return self.query_responses.pop(0)
            return FakeResp({"data": [], "statusCode": 200})
        raise AssertionError("unexpected POST " + url)

    def _get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if url.endswith("/flash/websocket/url"):
            return FakeResp({"data": "wss://tws.example/ws/endpoint/itdida/"})
        raise AssertionError("unexpected GET " + url)

    def _messages(self):
        sid = self.sid
        msgs = [{"channel": "queryPriceBefore", "data": {"priceModels": self.models, "websocketSessionId": sid}}]
        for s in self.singles:
            data = dict(s)
            data["websocketSessionId"] = sid
            msgs.append({"channel": "queryPriceSingleResult", "data": data})
        return msgs

    def __enter__(self):
        self._patches = [
            mock.patch("adapters.itdida.websocket.create_connection", side_effect=self._create_ws),
        ]
        for p in self._patches:
            p.start()
        return self

    def _create_ws(self, url, **kwargs):
        self.ws_url = url
        self.ws_kwargs = kwargs
        self.ws = FakeWS(self._messages)
        return self.ws

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()
        return False

    def query_calls(self):
        return [(u, k) for u, k in self.calls if u.endswith("/flash/price/query")]


def test_itdida_digest_algorithm():
    """d 头算法：md5( md5(body)[2:] + f + md5(body)[2:] + f[3:] + path )，f = md5("/sub|visitor")。"""
    body = '{"a":1,"b":"中文"}'
    visitor = "0123456789abcdef0123456789abcdef"
    u = hashlib.md5(body.encode("utf-8")).hexdigest()
    f = hashlib.md5(("/qsh|" + visitor).encode("utf-8")).hexdigest()
    expect = hashlib.md5((u[2:] + f + u[2:] + f[3:] + QUERY_PATH).encode("utf-8")).hexdigest()
    got = make_digest("qsh", QUERY_PATH, body, visitor)
    assert got == expect and len(got) == 32
    # 任一输入变化，摘要都变化
    assert got != make_digest("qsh", QUERY_PATH, body, "f" * 32)
    assert got != make_digest("qsh", QUERY_PATH, '{"a":2}', visitor)
    assert got != make_digest("qsh", "/itdida-api/flash/other", body, visitor)


def test_itdida_tab_group():
    assert tab_group({"carrier": "DHL", "channelName": "香港DHL"}) == "DHL"
    assert tab_group({"carrier": "FEDEX", "channelName": "美国联邦-6日达"}) == "FEDEX"
    assert tab_group({"carrier": "HKFED", "channelName": "香港联邦"}) == "FEDEX"
    assert tab_group({"carrier": "", "channelName": "深圳联邦-代理全区-IE"}) == "FEDEX"
    assert tab_group({"carrier": "UPS", "channelName": "深圳UPS-6000蓝单-G"}) == "UPS"
    assert tab_group({"carrier": "海运", "channelName": "美森快船海派"}) == "专线"
    assert tab_group({"carrier": "OCS", "channelName": "日本OCS"}) == "专线"


def test_itdida_clean_remark():
    assert _clean_remark("a</br>b<br/>c") == "a\nb\nc"
    assert _clean_remark("") == "" and _clean_remark(None) == ""


def test_itdida_map_single_success():
    row = ItdidaAdapter._map_single(itdida_single())
    assert row["productId"] == "A1" and row["productName"] == "美国联邦-6日达" and row["productCode"] == "2612250014"
    assert row["productLargeName"] == "FEDEX" and row["productCategoryName"] == "FEDEX"
    assert row["destName"] == "美国" and row["chargeUnit"] == "KG"
    assert row["weig"] == 10.0 and row["divSize"] == 1000000
    assert row["chargeYf"] == 834.0 and row["chargeYfNoFuel"] == 600.0
    assert row["fuelCharge"] == 234.0 and row["fuelRate"] == 0.39
    assert row["otherfeeStandard"] == 79.4 and row["totalChargeStandard"] == 913.4
    assert row["totalChargeUnitSum"] == 91.34
    # 附加费明细不含「运费」，只留其他费用
    assert row["otherfeeList"] == [{"ardedName": "进口处理费", "charge": 79.4, "formula": "", "remark": ""}]
    assert row["remarkList"] == [{"remark": "14：00截单\n纺织品加1元/KG"}]
    assert row["zoneSchemeZoneName"] == "1" and row["quoteGroupName"] == "同行报价" and row["standardCur"] == "RMB"
    # costTime 是查询耗时(ms)，不是时效(天)：aging 必须留空
    assert row["aging"] is None and row["agingText"] == ""
    assert row["exception"] == ""


def test_itdida_map_single_failure():
    row = ItdidaAdapter._map_single(itdida_single(success=False, errorMsg="国家和地区[US]无服务"))
    assert row["exception"] == "国家和地区[US]无服务"
    row2 = ItdidaAdapter._map_single(itdida_single(success=False, errorMsg=""))
    assert row2["exception"] == "无报价"


def test_itdida_quote_flow_mocked():
    """完整走一遍：登录 → 目的地 → 会话 → websocket → 查价请求（含 d/i 头）→ 收推送 → 映射。"""
    models = [
        {"id": "A1", "channelName": "美国联邦-6日达", "code": "2612250014", "name": "美国联邦-6日达", "enableTime": 1},
        {"id": "B2", "channelName": "深圳UPS-6000蓝单-G", "code": "P2", "name": "深圳UPS-6000蓝单-G", "enableTime": 1},
        {"id": "C3", "channelName": "香港DHL红单", "code": "P3", "name": "香港DHL红单", "enableTime": 1},
        {"id": "D4", "channelName": "美森海派专线", "code": "P4", "name": "美森海派专线", "enableTime": 1},
    ]
    singles = [
        itdida_single(),
        itdida_single(id="B2", channelName="深圳UPS-6000蓝单-G", priceName="深圳UPS-6000蓝单-G", priceNo="P2",
                      carrier="UPS", channelType="UPS", summaryConversion=1136.12, summaryConversionUnitPrice=113.61,
                      totalSurchargeConversion=0, fees=[{"costName": "运费", "value": 1136.12, "total": 1136.12}], area=2),
        itdida_single(id="C3", channelName="香港DHL红单", priceName="香港DHL红单", priceNo="P3", carrier="DHL",
                      channelType="DHL", success=False, errorMsg="运费为0", fees=[], summaryConversion=None),
        itdida_single(id="D4", channelName="美森海派专线", priceName="美森海派专线", priceNo="P4", carrier="海运",
                      channelType=None, summaryConversion=700.0, summaryConversionUnitPrice=70.0),
    ]
    with ItdidaHarness(models, singles) as h:
        items = h.adapter.quote({"destCode": "US", "destName": "美国", "pcs": 2, "actual": "10", "volcbm": "0.1",
                                 "packing": "WPX", "productLargeId": None})
        # 1) 按清单顺序输出，共 4 条
        assert [x["productName"] for x in items] == ["美国联邦-6日达", "深圳UPS-6000蓝单-G", "香港DHL红单", "美森海派专线"]
        assert items[2]["exception"] == "运费为0" and items[0]["exception"] == ""
        # 2) 查价请求体：按单件重量/件数、体积 CBM 折算正方体边长（cm）
        qc = h.query_calls()
        assert len(qc) == 1
        url, kw = qc[0]
        assert url == "https://qsh.itdida.com/itdida-api/flash/price/query"
        body_str = kw["data"].decode("utf-8")
        body = json.loads(body_str)
        assert body["weight"] == 5.0 and body["pieceCount"] == 2 and body["packageType"] == 1
        assert body["wayTypeList"] == [0, 2] and body["searchType"] == 2
        side = round((0.1 * 1_000_000 / 2) ** (1 / 3), 2)
        assert body["unitModelList"] == [{"weight": 5.0, "length": side, "width": side, "height": side, "stackable": False}]
        assert body["toCustomer"]["countryCode"] == "US" and body["toCustomer"]["_countryModel"]["code"] == "US"
        assert body["websocketSessionId"] == h.sid and body["cancelToken"] == "CANCEL-1"
        assert body["websocketToken"] == h.adapter._ws_token
        # 3) 摘要头 d/i + 鉴权头 + w 头
        hd = kw["headers"]
        assert hd["d"] == make_digest("qsh", QUERY_PATH, body_str, h.adapter._visitor)
        assert hd["i"] == h.adapter._visitor and hd["w"] == h.adapter._ws_token
        assert hd["Authorization"] == "Bearer " + JWT_PREFIX + "sig1" and hd["Content-Type"] == "application/json"
        # 4) websocket 地址带 w token；连上后发心跳
        assert h.ws_url == "wss://tws.example/ws/endpoint/itdida/" + h.adapter._ws_token
        assert json.loads(h.ws.sent[0]) == {"channel": "heartbeat", "data": h.adapter._ws_token}
        assert h.ws.closed is True
        # 5) 会话请求带 sessionId，登录响应头 authorization 作为 Bearer token
        sess = [k for u, k in h.calls if u.endswith("/flash/price/query/session")][0]
        assert sess["data"] == {"sessionId": h.sid} and len(h.sid) == 32


def test_itdida_quote_missing_single_and_extra_single():
    """清单里有但没推送结果 → 标记超时异常；清单外的单条结果也保留。"""
    models = [{"id": "A1", "channelName": "美国联邦-6日达"}, {"id": "B2", "channelName": "乙"}]
    singles = [
        itdida_single(),
        itdida_single(id="X9", channelName="清单外渠道", summaryConversion=500.0),
    ]
    cfg = dict(ITDIDA_CFG, ws_timeout=0.3)
    with ItdidaHarness(models, singles) as h:
        h.adapter = ItdidaAdapter(cfg)
        h.adapter._session.post = h._post
        h.adapter._session.get = h._get
        items = h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10", "volcbm": "0.1"})
    by_name = {x["productName"]: x for x in items}
    assert set(by_name) == {"美国联邦-6日达", "乙", "清单外渠道"}
    assert by_name["美国联邦-6日达"]["exception"] == ""
    assert by_name["乙"]["exception"] == "未返回报价（超时）"
    assert by_name["清单外渠道"]["totalChargeStandard"] == 500.0


def test_itdida_quote_tab_filter():
    models = [
        {"id": "A1", "channelName": "美国联邦-6日达"},
        {"id": "B2", "channelName": "深圳UPS-6000蓝单-G"},
        {"id": "C3", "channelName": "香港DHL红单"},
        {"id": "D4", "channelName": "美森海派专线"},
    ]
    singles = [
        itdida_single(),
        itdida_single(id="B2", channelName="深圳UPS-6000蓝单-G", carrier="UPS", channelType="UPS"),
        itdida_single(id="C3", channelName="香港DHL红单", carrier="DHL", channelType="DHL"),
        itdida_single(id="D4", channelName="美森海派专线", carrier="海运", channelType=None),
    ]
    for plid, expect in [(None, 4), (1559, ["香港DHL红单"]), (1560, ["美国联邦-6日达"]),
                         (1561, ["深圳UPS-6000蓝单-G"]), (1469, ["美森海派专线"]), (9999, 4)]:
        with ItdidaHarness(models, singles) as h:
            items = h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10", "volcbm": "0.1", "productLargeId": plid})
        if isinstance(expect, int):
            assert len(items) == expect
        else:
            assert [x["productName"] for x in items] == expect


def test_itdida_quote_validations(monkeypatch):
    monkeypatch.delenv("ITDIDA_USERNAME", raising=False)
    monkeypatch.delenv("ITDIDA_PASSWORD", raising=False)
    cfg = dict(ITDIDA_CFG, username="", password="")
    adapter = ItdidaAdapter(cfg)
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "pcs": 1, "actual": "10"})
    assert "未配置易抵达账号" in str(ei.value)

    adapter = ItdidaAdapter(dict(ITDIDA_CFG))
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"pcs": 1, "actual": "10"})
    assert "需要目的地" in str(ei.value)
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "pcs": 1, "actual": "0"})
    assert "实重大于 0" in str(ei.value)


def test_itdida_login_failure_and_country_not_found():
    bad_login = FakeResp({"data": None, "msg": "用户名或密码错误"}, status_code=200)
    with ItdidaHarness([], [], login_resp=bad_login) as h:
        with pytest.raises(QuoteError) as ei:
            h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10"})
    assert "易抵达登录失败" in str(ei.value) and "用户名或密码错误" in str(ei.value)

    # 登录失败时对方在 data 里返回中文错误文案（没有 authorization 头）：不能把它当 token 放进 Authorization 头
    bad_login2 = FakeResp({"data": "用户名或密码错误", "statusCode": 500, "success": False}, status_code=200)
    with ItdidaHarness([], [], login_resp=bad_login2) as h:
        with pytest.raises(QuoteError) as ei:
            h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10"})
        assert h.adapter._token is None
    assert str(ei.value) == "易抵达登录失败：用户名或密码错误"

    # authorization 头存在但不是 JWT 也视为失败
    bad_login3 = FakeResp({"data": "账号已停用"}, status_code=200, headers={"authorization": "账号已停用"})
    with ItdidaHarness([], [], login_resp=bad_login3) as h:
        with pytest.raises(QuoteError) as ei:
            h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10"})
    assert "易抵达登录失败" in str(ei.value)

    with ItdidaHarness([], [], country=[]) as h:
        with pytest.raises(QuoteError) as ei:
            h.adapter.quote({"destCode": "ZZ", "destName": "不存在国", "pcs": 1, "actual": "10"})
    assert "未找到目的地" in str(ei.value)


def test_itdida_403_relogin_and_500_rate_limit_retry():
    models = [{"id": "A1", "channelName": "美国联邦-6日达"}]
    singles = [itdida_single()]
    # 403 → 重新登录 + 换 visitor 重算 d 头，重试成功
    with ItdidaHarness(models, singles, query_responses=[
        FakeResp(status_code=403, text='{"data":"无权访问"}'),
        FakeResp({"data": [], "statusCode": 200}),
    ]) as h:
        old_visitor = h.adapter._visitor
        items = h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10"})
        qc = h.query_calls()
        assert len(qc) == 2 and h.login_count == 2
        assert h.adapter._visitor != old_visitor
        assert qc[0][1]["headers"]["i"] == old_visitor
        assert qc[1][1]["headers"]["i"] == h.adapter._visitor
        assert qc[1][1]["headers"]["d"] == make_digest("qsh", QUERY_PATH, qc[1][1]["data"].decode("utf-8"), h.adapter._visitor)
        assert items[0]["exception"] == ""
    # 500 请求过于频繁 → 等待后重试成功
    with ItdidaHarness(models, singles, query_responses=[
        FakeResp(status_code=500, text='{"statusCode":500,"data":"请求过于频繁，请稍后再试"}'),
        FakeResp({"data": [], "statusCode": 200}),
    ]) as h, mock.patch("adapters.itdida.time.sleep") as sl:
        items = h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10"})
        assert len(h.query_calls()) == 2 and sl.call_count == 1
        assert items[0]["exception"] == ""
    # 其他错误直接抛 QuoteError
    with ItdidaHarness(models, singles, query_responses=[FakeResp(status_code=400, text='{"data":"参数错误"}')]) as h:
        with pytest.raises(QuoteError) as ei:
            h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10"})
    assert "HTTP 400" in str(ei.value) and "参数错误" in str(ei.value)


def test_itdida_normalize_and_score():
    rows = [
        ItdidaAdapter._map_single(itdida_single()),
        ItdidaAdapter._map_single(itdida_single(id="B2", channelName="深圳UPS-6000蓝单-G", carrier="UPS",
                                                 summaryConversion=1136.12, totalSurchargeConversion=0,
                                                 fees=[{"costName": "运费", "value": 1136.12, "total": 1136.12}])),
    ]
    qs = [normalize_quote(r, "itdida", "祺胜·易抵达") for r in rows]
    assert all(q["exception"] == "" for q in qs)
    assert qs[0]["system"] == "itdida" and qs[0]["systemLabel"] == "祺胜·易抵达"
    assert qs[0]["aging"] is None and qs[0]["agingText"] == ""
    agg = score_quotes(qs)
    assert agg["minTotal"] == 913.4 and agg["minAging"] is None
    first = qs[0]
    assert first["isLowestTotal"] is True and first["isBestScore"] is True
    assert first["feeScore"] == 100 and first["agingScore"] == 60 and first["score"] == 96.0
    assert qs[1]["feeScore"] == 100  # 附加费为 0
    assert qs[1]["priceScore"] == round(100 * 913.4 / 1136.12, 1)


# ---------- HTTP 接口 ----------
def test_api_systems():
    r = client.get("/api/systems")
    assert r.status_code == 200
    systems = r.json()["systems"]
    assert [s["id"] for s in systems] == ["kld", "itdida", "guanyu", "lkl", "dtd", "hangyu", "yht", "junhui", "chaorun", "yidai"]
    labels = {s["id"]: s["label"] for s in systems}
    assert labels["kld"] == "凯利德·跨境Q5" and labels["itdida"] == "祺胜·易抵达"
    assert labels["guanyu"] == "冠誉" and labels["lkl"] == "乐凯龙" and labels["dtd"] == "鼎泰达"
    assert labels["hangyu"] == "航宇" and labels["yht"] == "永恒泰" and labels["junhui"] == "均辉"
    assert labels["chaorun"] == "超润" and labels["yidai"] == "一代"
    assert all(s["enabled"] for s in systems)


def test_config_has_no_plaintext_credentials():
    """公开仓库里的 systems.json 不允许出现明文账号密码（凭据只走环境变量或本地 systems.local.json）。"""
    for s in load_systems_cfg():
        assert s.get("username") in ("", None), f"{s['id']} 的 username 不应写进 systems.json"
        assert s.get("password") in ("", None), f"{s['id']} 的 password 不应写进 systems.json"


def test_load_config_merges_local_credentials(tmp_path, monkeypatch):
    local = tmp_path / "systems.local.json"
    local.write_text(json.dumps({"systems": [
        {"id": "guanyu", "username": "u1", "password": "p1"},
        {"id": "extra", "label": "新增系统", "type": "itdida", "enabled": True},
    ]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(app_module, "LOCAL_CONFIG_PATH", local)
    cfg = app_module.load_config()
    by_id = {s["id"]: s for s in cfg["systems"]}
    assert by_id["guanyu"]["username"] == "u1" and by_id["guanyu"]["password"] == "p1"
    assert by_id["guanyu"]["label"] == "冠誉" and by_id["guanyu"]["base_url"] == "https://gyqq.itdida.com/itdida-api"
    assert by_id["kld"]["username"] == ""
    # 不在 systems.json 里的 id 被忽略，不会以「无 type 的系统」出现在页面上
    assert "extra" not in by_id and [s["id"] for s in cfg["systems"]] == ["kld", "itdida", "guanyu", "lkl", "dtd", "hangyu", "yht", "junhui", "chaorun", "yidai"]
    # 没有本地文件时与 systems.json 完全一致
    monkeypatch.setattr(app_module, "LOCAL_CONFIG_PATH", tmp_path / "nope.json")
    assert [s["id"] for s in app_module.load_config()["systems"]] == ["kld", "itdida", "guanyu", "lkl", "dtd", "hangyu", "yht", "junhui", "chaorun", "yidai"]


def test_itdida_multi_instance_origin_and_env(monkeypatch):
    """冠誉/乐凯龙复用 itdida 适配器：Origin/Referer 按各自 base_url 推导，账号取 <ID>_USERNAME/<ID>_PASSWORD。"""
    monkeypatch.setenv("GUANYU_USERNAME", "gy_user")
    monkeypatch.setenv("GUANYU_PASSWORD", "gy_pw")
    monkeypatch.delenv("ITDIDA_USERNAME", raising=False)
    cfg = get_cfg("guanyu")
    adapter = create_adapter(cfg)
    assert isinstance(adapter, ItdidaAdapter)
    assert adapter.username == "gy_user" and adapter.password == "gy_pw"
    assert adapter.origin == "https://gyqq.itdida.com" and adapter.subdomain == "gyqq"
    h = adapter._headers()
    assert h["Origin"] == "https://gyqq.itdida.com"
    assert h["Referer"] == "https://gyqq.itdida.com/itdida-flash/desktop/price-query"
    lkl = create_adapter(get_cfg("lkl"))
    assert lkl.base_url == "https://lkl.itdida.com/itdida-api" and lkl.origin == "https://lkl.itdida.com"
    assert lkl.subdomain == "lkl" and lkl.username == ""  # 未设置 LKL_USERNAME 时为空，不串用 ITDIDA_*
    # 原来的祺胜·易抵达行为不变
    qsh = create_adapter(get_cfg("itdida"))
    assert qsh.origin == "https://qsh.itdida.com" and qsh.subdomain == "qsh"
    assert qsh.referer == "https://qsh.itdida.com/itdida-flash/desktop/price-query"


def test_credentials_whitespace_is_trimmed(monkeypatch):
    """环境变量里的用户名/密码若带首尾空格或换行（粘贴 secrets 时常见），登录前自动去掉。"""
    cfg = get_cfg("lkl")
    monkeypatch.setenv("LKL_USERNAME", " 18888880159\n")
    monkeypatch.setenv("LKL_PASSWORD", "LKL123456 \r\n")
    lkl = create_adapter(cfg)
    assert lkl.username == "18888880159" and lkl.password == "LKL123456"
    cfg_yht = get_cfg("yht")
    monkeypatch.setenv("YHT_USERNAME", " BGSZ ")
    monkeypatch.setenv("YHT_PASSWORD", "Wang1992\t")
    yht = create_adapter(cfg_yht)
    assert yht.username == "BGSZ" and yht.password == "Wang1992"


def test_itdida_multi_instance_quote_uses_own_host(monkeypatch):
    monkeypatch.setenv("GUANYU_USERNAME", "gy_user")
    monkeypatch.setenv("GUANYU_PASSWORD", "gy_pw")
    models = [{"id": "A1", "channelName": "美国联邦-6日达"}]
    singles = [itdida_single()]
    h = ItdidaHarness(models, singles)
    h.adapter = create_adapter(get_cfg("guanyu"))
    h.adapter._session.post = h._post
    h.adapter._session.get = h._get
    with mock.patch("adapters.itdida.websocket.create_connection", side_effect=h._create_ws):
        items = h.adapter.quote({"destCode": "US", "pcs": 1, "actual": "10", "volcbm": "0.1"})
    assert items[0]["exception"] == ""
    url, kw = h.query_calls()[0]
    assert url == "https://gyqq.itdida.com/itdida-api/flash/price/query"
    assert kw["headers"]["d"] == make_digest("gyqq", "/itdida-api/flash/price/query", kw["data"].decode("utf-8"),
                                             h.adapter._visitor)
    assert kw["headers"]["Origin"] == "https://gyqq.itdida.com"
    assert h.ws_kwargs["header"][0] == "Origin: https://gyqq.itdida.com"
    login = [k for u, k in h.calls if u.endswith("/login")][0]
    assert login["data"] == {"username": "gy_user", "password": "gy_pw"}


def test_kld_multi_instance_dtd(monkeypatch):
    """鼎泰达复用 kld 适配器：缓存文件按 id 区分、环境变量 DTD_*、目的地/仓库按编码映射到本公司 id。"""
    from adapters.kld import KldAdapter
    monkeypatch.setenv("DTD_USERNAME", "dtd_user")
    monkeypatch.setenv("DTD_PASSWORD", "dtd_pw")
    monkeypatch.delenv("KLD_USERNAME", raising=False)
    adapter = create_adapter(get_cfg("dtd"))
    assert isinstance(adapter, KldAdapter)
    assert adapter.base_url == "https://dtdcn.intelink.net.cn" and adapter.company == "10447"
    assert adapter.company_id == 10447 and adapter.system_code == "MMS.WEB.C"
    assert adapter.username == "dtd_user" and adapter.password == "dtd_pw"
    assert adapter.meta_cache.name == "dtd_meta.json"
    kld_adapter = create_adapter(get_cfg("kld"))
    assert kld_adapter.meta_cache.name == "kld_meta.json"
    assert kld_adapter.username == ""  # 不串用 DTD_*
    # 元数据映射：destCode=US → 鼎泰达的 9001；仓库按名称「福永仓」→ 7001
    fake_meta = {
        "destinations": [{"id": 9001, "destCode": "US", "destName": "美国"}, {"id": 9002, "destCode": "CA", "destName": "加拿大"}],
        "warehouses": [{"id": 7000, "code": "SZ", "name": "深圳仓"}, {"id": 7001, "code": "FY", "name": "福永仓"}],
    }
    adapter._meta_cache = fake_meta
    adapter._meta_ts = 9e18
    assert adapter._resolve_ids({"destId": US, "destCode": "US", "withStatId": 1039, "statCode": "FY", "statName": "福永仓"}) == (9001, 7001)
    assert adapter._resolve_ids({"destId": US, "destCode": "", "withStatId": 1039, "statName": "福永仓"}) == (US, 7001)
    # 本公司没有匹配的仓库时：不能把 kld 的 withStatId(1039) 发给别家公司
    assert adapter._resolve_ids({"destId": US, "destCode": "ZZ", "withStatId": 1039, "statCode": "XX", "statName": "不存在"}) == (US, None)
    # kld 自己找不到时保持原值
    assert kld_adapter._resolve_ids.__self__.id == "kld"
    kld_adapter._meta_cache = fake_meta
    kld_adapter._meta_ts = 9e18
    assert kld_adapter._resolve_ids({"destId": US, "destCode": "ZZ", "withStatId": 1039}) == (US, 1039)


def test_api_index_page():
    r = client.get("/")
    assert r.status_code == 200 and "报价比价系统" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


def test_frontend_proxy_label_and_system_counts():
    """结果表头/明细里的“来源系统”统一叫“代理”；数据来源区按系统记录本次查询数量。"""
    js = client.get("/static/app.js").text
    assert "<th>来源系统</th>" not in js
    assert "来源系统</span>" not in js
    assert "<th>代理</th>" in js
    assert '<span class="k">代理</span>' in js
    # 数据来源区渲染：label 后追加（数量）/（失败），并在结果返回后回写
    assert "sys-count" in js
    assert "state.systemCounts[r.system]" in js
    assert "state.systemCounts[s.id]" in js
    css = client.get("/static/style.css").text
    assert ".systems-row .sys-count" in css


def test_frontend_search_box_and_no_view_toggle():
    """去掉宽松/紧凑切换；结果搜索改为边输入边筛选，支持清空。"""
    js = client.get("/static/app.js").text
    html = client.get("/").text
    css = client.get("/static/style.css").text
    assert "view-toggle" not in html and "renderCompact" not in js and "state.view" not in js
    assert "宽松" not in html and "紧凑" not in html
    assert 'id="keywordClear"' in html
    assert "keywordClear" in js
    assert "state.keyword = $('keywordInput').value.trim()" in js  # input 事件即时筛选
    assert ".search-box" in css
    # 搜索覆盖代理名/产品名/类目/目的地/备注
    assert "[q.systemLabel, q.productName, q.productCode, q.productCategoryName, q.destName, remarkText(q)]" in js
    # 字号整体放大
    assert "font-size: 16px; line-height: 1.6" in css


def test_api_quote_merge_mocked():
    """两个系统同时查询：验证合并、评分、最优标记、异常统计。"""
    adapters = app_module.load_adapters()
    kld_adapter = adapters["kld"]
    itdida_adapter = adapters["itdida"]

    def fake_itdida_quote(req):
        return [
            ItdidaAdapter._map_single(itdida_single()),
            ItdidaAdapter._map_single(itdida_single(id="B2", channelName="深圳UPS-6000蓝单-G", carrier="UPS",
                                                     summaryConversion=1136.12, totalSurchargeConversion=0,
                                                     fees=[{"costName": "运费", "value": 1136.12, "total": 1136.12}])),
            ItdidaAdapter._map_single(itdida_single(id="C3", channelName="香港DHL红单", carrier="DHL",
                                                     success=False, errorMsg="国家和地区[US]无服务")),
        ]

    payload = {"systems": ["kld", "itdida"], "productLargeId": None, "destId": US, "destCode": "US",
               "destName": "美国", "withStatId": 1039, "statCode": "FY", "statName": "福永仓",
               "pcs": 1, "actual": "10", "volcbm": "0.1", "packing": "WPX", "goodsTypes": ["PH"], "sortType": "PRICE"}
    with mock.patch.object(kld_adapter, "quote", return_value=kld_items()), \
            mock.patch.object(itdida_adapter, "quote", side_effect=fake_itdida_quote):
        r = client.post("/api/quote", json=payload)
    assert r.status_code == 200
    d = r.json()
    assert d["aggregate"]["validCount"] == 5 and d["aggregate"]["totalChannels"] == 8
    assert d["aggregate"]["minTotal"] == 913.4
    by_sys = {x["system"]: x for x in d["results"]}
    assert by_sys["kld"]["ok"] is True and by_sys["kld"]["label"] == "凯利德·跨境Q5"
    assert by_sys["kld"]["validCount"] == 3 and by_sys["kld"]["totalChannels"] == 5
    assert by_sys["itdida"]["ok"] is True and by_sys["itdida"]["label"] == "祺胜·易抵达"
    assert by_sys["itdida"]["validCount"] == 2 and by_sys["itdida"]["totalChannels"] == 3
    assert by_sys["itdida"]["exceptionSummary"] == [{"reason": "国家和地区[US]无服务", "count": 1}]
    # 合并后按总价升序：易抵达 913.4 最便宜，成为总价最低 & 综合最优
    first = d["quotes"][0]
    assert first["system"] == "itdida" and first["totalChargeStandard"] == 913.4
    assert first["isLowestTotal"] is True and first["isBestScore"] is True
    assert first["systemLabel"] == "祺胜·易抵达" and first["agingText"] == ""
    assert first["score"] == 96.0
    # 两条 kld 与另一条易抵达按总价穿插排序
    totals = [q["totalChargeStandard"] for q in d["quotes"]]
    assert totals == sorted(totals) == [913.4, 1106.26, 1117.44, 1136.12, 1156.57]
    assert {q["system"] for q in d["quotes"]} == {"kld", "itdida"}
    assert all(0 < q["score"] <= 100 for q in d["quotes"])


def test_api_quote_unknown_system():
    r = client.post("/api/quote", json={"systems": ["nope"], "destId": US, "pcs": 1, "actual": "10", "volcbm": "0.1"})
    assert r.status_code == 200
    d = r.json()
    assert d["results"][0]["ok"] is False and "未知" in d["results"][0]["error"]
    assert d["aggregate"]["validCount"] == 0


# ---------- 实时接口（不满足条件自动跳过） ----------
HAS_KLD = bool(os.environ.get("KLD_USERNAME") and os.environ.get("KLD_PASSWORD"))
HAS_ITDIDA = bool(os.environ.get("ITDIDA_USERNAME") and os.environ.get("ITDIDA_PASSWORD"))


@pytest.mark.skipif(not HAS_KLD, reason="未设置 KLD_USERNAME / KLD_PASSWORD，跳过 kld 实时测试")
def test_kld_live_quote():
    adapter = create_adapter(get_cfg("kld"))
    items = adapter.quote({"productLargeId": None, "destId": US, "withStatId": 1039, "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX", "goodsTypes": ["PH"], "sortType": "PRICE"})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) == 303 and len(valid) == 58
    assert valid[0]["productName"] == "香港UPS进口红单Y22"


@pytest.mark.skipif(not HAS_ITDIDA, reason="未设置 ITDIDA_USERNAME / ITDIDA_PASSWORD，跳过易抵达实时测试")
def test_itdida_live_quote():
    adapter = create_adapter(get_cfg("itdida"))
    items = adapter.quote({"productLargeId": None, "destCode": "US", "destName": "美国", "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX", "goodsTypes": ["PH"]})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) >= 50, f"渠道数异常：{len(items)}"
    assert len(valid) >= 10, f"有效报价数异常：{len(valid)}"
    for x in valid:
        assert x["totalChargeStandard"] > 0 and x["totalChargeUnitSum"] > 0 and x["weig"] > 0
        assert x["productLargeName"] in {"DHL", "FEDEX", "UPS", "专线"}
        assert x["aging"] is None and x["agingText"] == ""
    cheapest = min(valid, key=lambda x: x["totalChargeStandard"])
    print("\n[易抵达实时] 渠道", len(items), "有效", len(valid), "最低总价", cheapest["totalChargeStandard"],
          cheapest["productName"])


@pytest.mark.skipif(not (HAS_KLD and HAS_ITDIDA),
                    reason="需要 KLD_USERNAME/KLD_PASSWORD 与 ITDIDA_USERNAME/ITDIDA_PASSWORD，跳过双系统融合实时测试")
def test_two_systems_live_merge():
    payload = {"systems": ["kld", "itdida"], "productLargeId": None, "destId": US, "destCode": "US",
               "destName": "美国", "withStatId": 1039, "statCode": "FY", "statName": "福永仓",
               "pcs": 1, "actual": "10", "volcbm": "0.1", "packing": "WPX", "goodsTypes": ["PH"], "sortType": "PRICE"}
    r = client.post("/api/quote", json=payload)
    assert r.status_code == 200
    d = r.json()
    by_sys = {x["system"]: x for x in d["results"]}
    assert by_sys["kld"]["ok"] is True and by_sys["kld"]["validCount"] == 58
    assert by_sys["itdida"]["ok"] is True and by_sys["itdida"]["validCount"] >= 10
    assert d["aggregate"]["validCount"] == by_sys["kld"]["validCount"] + by_sys["itdida"]["validCount"]
    # 合并结果同时包含两个系统的报价，且统一排序、统一评分
    systems_in_quotes = {q["system"] for q in d["quotes"]}
    assert systems_in_quotes == {"kld", "itdida"}
    totals = [q["totalChargeStandard"] for q in d["quotes"]]
    assert totals == sorted(totals)
    assert any(q["isLowestTotal"] for q in d["quotes"])
    assert any(q["isBestScore"] for q in d["quotes"])
    print("\n[融合结果] 有效报价", d["aggregate"]["validCount"], "最低总价", d["aggregate"]["minTotal"],
          "最优:", [(q["systemLabel"], q["productName"], q["totalChargeStandard"], q["score"]) for q in d["quotes"][:3]])


HAS_GUANYU = bool(os.environ.get("GUANYU_USERNAME") and os.environ.get("GUANYU_PASSWORD"))
HAS_DTD = bool(os.environ.get("DTD_USERNAME") and os.environ.get("DTD_PASSWORD"))


@pytest.mark.skipif(not HAS_GUANYU, reason="未设置 GUANYU_USERNAME / GUANYU_PASSWORD，跳过冠誉实时测试")
def test_guanyu_live_quote():
    adapter = create_adapter(get_cfg("guanyu"))
    items = adapter.quote({"productLargeId": None, "destCode": "US", "destName": "美国", "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX"})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) >= 50, f"渠道数异常：{len(items)}"
    assert len(valid) >= 5, f"有效报价数异常：{len(valid)}"
    for x in valid:
        assert x["totalChargeStandard"] > 0 and x["productLargeName"] in {"DHL", "FEDEX", "UPS", "专线"}
    cheapest = min(valid, key=lambda x: x["totalChargeStandard"])
    print("\n[冠誉实时] 渠道", len(items), "有效", len(valid), "最低总价", cheapest["totalChargeStandard"], cheapest["productName"])


@pytest.mark.skipif(not HAS_DTD, reason="未设置 DTD_USERNAME / DTD_PASSWORD，跳过鼎泰达实时测试")
def test_dtd_live_quote():
    adapter = create_adapter(get_cfg("dtd"))
    items = adapter.quote({"productLargeId": None, "destId": US, "destCode": "US", "destName": "美国",
                           "withStatId": 1039, "statCode": "FY", "statName": "福永仓", "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX", "goodsTypes": ["PH"], "sortType": "PRICE"})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) >= 50, f"渠道数异常：{len(items)}"
    assert len(valid) >= 5, f"有效报价数异常：{len(valid)}"
    cheapest = min(valid, key=lambda x: x["totalChargeStandard"])
    print("\n[鼎泰达实时] 渠道", len(items), "有效", len(valid), "最低总价", cheapest["totalChargeStandard"], cheapest["productName"])


# ---------- 跨境V5（航宇 / 永恒泰，type = kuajingv5）适配器 ----------
from adapters.kuajingv5 import (  # noqa: E402
    KuajingV5Adapter, encode_password, encode_token_text, js_date_string, make_token_header, tab_group,
)
from adapters.kld import make_sign  # noqa: E402


def v5_item(**over):
    """合成的跨境V5报价条目（字段与真实响应一致，取自航宇 US 10KG 的抓包）。"""
    it = {
        "accountDl": "", "aging": "", "agio": 1.0, "businessType": "301", "businessTypeName": "快递业务",
        "categoryType": "UPS", "code": "UPS进口到香港红单特惠价（5000）", "currency": "CNY",
        "custStandardFeeSum": 0, "divSize": 5000.0, "endDate": 2025273599000, "exch": 1,
        "formulaView": "544", "fuelRate": 0.39, "goodsTypeName": "", "hubId": 148, "hubIsUsing": 1,
        "hubOutRemark": "", "hubType": "UPS-HK", "id": 148, "name": "UPS进口到香港红单特惠价（5000）",
        "otherFeeList": [{"ardedCode": "05", "ardedName": "进口处理费", "currency": "CNY", "descFormula": "18",
                          "exch": 1, "fee": 18.0, "feestandard": 18.0, "formula": "18", "fuelRate": 0.39,
                          "saleFee": 0.0, "saleFeestandard": 0.0, "saleFormula": "(0)*1", "standardCur": "CNY",
                          "startDate": 1757152800000}],
        "otherFeeUnitSum": 56.2, "otherStandardFeeSum": 18.0, "packing": "WPX", "quoteFee": 544.0,
        "quoteHubId": 6646, "quoteName": "VIP客户", "quoteType": "1", "standardCharge": 544.0,
        "standardCur": "CNY", "standardFeeSum": 562.0, "standardUnitCharge": 54.4, "startDate": 1790125200000,
        "unitPrice": 54.4, "weig": 10, "weightUnitName": "KG",
    }
    it.update(over)
    return it


def test_v5_encode_password_and_token_header():
    # 抓包：密码 123456 → $TIzNDU2（base64 后 M→$）
    assert encode_password("123456") == "$TIzNDU2"
    assert encode_token_text("123456") == "$TIzNDU2"
    # 抓包的登录 token 头解码后是 {"timestamp":1798445144276,"nonce":"5SmInzUS","token":null}
    h = make_token_header(1798445144276, "5SmInzUS", None)
    back = h.replace("-", "a").replace("#", "c").replace("^", "x").replace("$", "M")
    back += "=" * (-len(back) % 4)
    assert json.loads(base64.b64decode(back)) == {"timestamp": 1798445144276, "nonce": "5SmInzUS", "token": None}
    assert h == "eyJ0-W1l#3RhbXAiOjE3OTg0NDU^NDQyNzYsIm5vbmNlIjoiNVNtSW56VV$iLCJ0b2tlbiI6bnVsbH0="


def test_v5_sign_matches_captured_requests():
    """跨境V5 的 sign 与凯利德同一个算法/密钥：用抓包到的 timestamp/nonce/表单复现登录与查价的 sign。"""
    login = {"timestamp": 1798445144276, "nonce": "5SmInzUS", "version": "1.0", "token": "",
             "userNo": "BGGJ", "password": "$TIzNDU2", "companyNo": "", "domain": ""}
    assert make_sign(login) == "5EDB6F89E0F00CBC7D83BFE7A927E4A0"
    quote = {"timestamp": 1798445303672, "nonce": "3tmpI752", "version": "1.0",
             "token": "4d321444-28e3-48fb-8f9b-3fcaae68b077",
             "statTimeItem": "Mon Dec 28 2026 16:08:23 GMT+0800 (中国标准时间)", "destNo": "US", "weig": "10",
             "packing": "WPX", "goodsType": "", "hubType": "", "categoryType": "", "includeNotUsing": "0",
             "reZip": "", "businessType": "", "wareHouseCodes": "", "cityCodes": "", "countyCodes": "",
             "stateCodes": "", "statTime": "2026-12-28 16:08:00"}
    assert make_sign(quote) == "8B690EC53846DF90F031B8C339CEDEE5"


def test_v5_tab_group_and_date():
    assert tab_group("UPS", "UPS-HK") == "UPS" and tab_group("DHL", "DHL-HK") == "DHL"
    assert tab_group("FEDEX", "FEDEX-CN") == "FEDEX" and tab_group("专线", "专线") == "专线"
    assert tab_group("", "") == "专线"
    import datetime
    assert js_date_string(datetime.datetime(2026, 12, 28, 16, 8, 23)) == "Mon Dec 28 2026 16:08:23 GMT+0800 (中国标准时间)"


def test_v5_map_item():
    row = KuajingV5Adapter._map_item(v5_item(), "美国")
    assert row["productId"] == 148 and row["productName"] == "UPS进口到香港红单特惠价（5000）"
    assert row["productLargeName"] == "UPS" and row["productCategoryName"] == "UPS-HK"
    assert row["destName"] == "美国" and row["chargeUnit"] == "KG"
    assert row["weig"] == 10 and row["divSize"] == 5000.0 and row["fuelRate"] == 0.39
    assert row["chargeYf"] == 544.0 and row["otherfeeStandard"] == 18.0
    assert row["totalChargeStandard"] == 562.0 and row["totalChargeUnitSum"] == 56.2
    assert row["otherfeeList"] == [{"ardedCode": "05", "ardedName": "进口处理费", "charge": 18.0,
                                    "formula": "18", "remark": "18"}]
    assert row["aging"] is None and row["agingText"] == ""
    assert row["quoteGroupName"] == "VIP客户" and row["standardCur"] == "CNY" and row["exception"] == ""
    # 有 aging 数字时按时效映射
    row2 = KuajingV5Adapter._map_item(v5_item(aging="3"))
    assert row2["aging"] == 3.0 and row2["agingText"] == ""


def test_v5_quote_flow_mocked(monkeypatch):
    monkeypatch.setenv("HANGYU_USERNAME", "BGGJ")
    monkeypatch.setenv("HANGYU_PASSWORD", "123456")
    cfg = get_cfg("hangyu")
    adapter = create_adapter(cfg)
    assert isinstance(adapter, KuajingV5Adapter)
    assert adapter.base_url == "http://120.78.213.250:21000" and adapter.username == "BGGJ"
    assert create_adapter(get_cfg("yht")).base_url == "http://47.115.225.86:21000"
    calls = []

    def fake_post(url, data=None, headers=None, timeout=None):
        calls.append((url, data, headers))
        if url.endswith("/user/oms/login"):
            return FakeResp({"body": {"token": "TOK-1", "userInfo": {"id": 110}}, "result_code": 0, "message": "请求成功"})
        return FakeResp({"body": {"total": 3, "list": [
            v5_item(),
            v5_item(id=155, name="HKDHL代理价（欧洲最低申报180USD）", code="HKDHL代理价", categoryType="DHL",
                    hubType="DHL-HK", standardFeeSum=773.0, otherFeeUnitSum=77.3, standardCharge=773.0),
            v5_item(id=9, name="美森海派专线", code="MS", categoryType="专线", hubType="专线", standardFeeSum=600.0,
                    otherFeeUnitSum=60.0),
        ]}, "result_code": 0, "message": "请求成功"})

    adapter._session.post = fake_post
    items = adapter.quote({"destCode": "US", "destName": "美国", "pcs": 1, "actual": "10", "volcbm": "0.1",
                           "packing": "WPX", "productLargeId": None})
    assert len(items) == 3
    login_url, login_data, login_hd = calls[0]
    assert login_url == "http://120.78.213.250:21000/tms-saas-all/user/oms/login"
    assert login_data == {"userNo": "BGGJ", "password": "$TIzNDU2", "companyNo": "", "domain": ""}
    assert len(login_hd["sign"]) == 32 and login_hd["locale"] == "zhCN" and login_hd["version"] == "1.0"
    # 登录请求的 token 头里 token 为 null
    lt = login_hd["token"].replace("-", "a").replace("#", "c").replace("^", "x").replace("$", "M")
    lt += "=" * (-len(lt) % 4)
    lhdr = json.loads(base64.b64decode(lt))
    assert lhdr["token"] is None and set(lhdr) == {"timestamp", "nonce", "token"}
    q_url, q_data, q_hd = calls[1]
    assert q_url == "http://120.78.213.250:21000/tms-saas-all/oms/bms/quoteObj/list"
    # 收费重 = max(实重 10, 体积重 0.1CBM×1e6/6000=16.67)
    assert q_data["destNo"] == "US" and q_data["weig"] == "16.67" and q_data["packing"] == "WPX"
    assert q_data["includeNotUsing"] == "0" and q_data["statTime"].endswith(":00")
    # 查价请求的 token 头里带上了登录拿到的 token
    tk = q_hd["token"].replace("-", "a").replace("#", "c").replace("^", "x").replace("$", "M")
    tk += "=" * (-len(tk) % 4)
    hdr = json.loads(base64.b64decode(tk))
    assert hdr["token"] == "TOK-1" and set(hdr) == {"timestamp", "nonce", "token"}
    # 页签过滤
    for plid, expect in [(1559, ["HKDHL代理价（欧洲最低申报180USD）"]),
                         (1561, ["UPS进口到香港红单特惠价（5000）"]), (1469, ["美森海派专线"]), (1560, [])]:
        got = adapter._apply_tab_filter(items, plid)
        assert [x["productName"] for x in got] == expect


def test_v5_login_failure_and_missing_dest(monkeypatch):
    monkeypatch.setenv("YHT_USERNAME", "u")
    monkeypatch.setenv("YHT_PASSWORD", "p")
    adapter = create_adapter(get_cfg("yht"))
    adapter._session.post = lambda *a, **k: FakeResp({"body": None, "result_code": 1, "message": "用户名或密码错误"})
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "10", "volcbm": "0.1"})
    assert "永恒泰登录失败" in str(ei.value) and "用户名或密码错误" in str(ei.value)
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "", "actual": "10"})
    assert "需要目的地" in str(ei.value)
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "0", "volcbm": "0"})
    assert "实重或体积" in str(ei.value)


def test_v5_missing_credentials(monkeypatch):
    monkeypatch.delenv("HANGYU_USERNAME", raising=False)
    monkeypatch.delenv("HANGYU_PASSWORD", raising=False)
    adapter = KuajingV5Adapter(dict(get_cfg("hangyu")))
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "10", "volcbm": "0.1"})
    assert "未配置 航宇 账号" in str(ei.value) and "HANGYU_USERNAME" in str(ei.value)


HAS_HANGYU = bool(os.environ.get("HANGYU_USERNAME") and os.environ.get("HANGYU_PASSWORD"))
HAS_YHT = bool(os.environ.get("YHT_USERNAME") and os.environ.get("YHT_PASSWORD"))


@pytest.mark.skipif(not HAS_HANGYU, reason="未设置 HANGYU_USERNAME / HANGYU_PASSWORD，跳过航宇实时测试")
def test_hangyu_live_quote():
    adapter = create_adapter(get_cfg("hangyu"))
    items = adapter.quote({"productLargeId": None, "destCode": "US", "destName": "美国", "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX"})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) >= 10 and len(valid) >= 10
    for x in valid:
        assert x["totalChargeStandard"] > 0 and x["productLargeName"] in {"DHL", "FEDEX", "UPS", "专线"}
    cheapest = min(valid, key=lambda x: x["totalChargeStandard"])
    print("\n[航宇实时] 渠道", len(items), "有效", len(valid), "最低总价", cheapest["totalChargeStandard"], cheapest["productName"])


@pytest.mark.skipif(not HAS_YHT, reason="未设置 YHT_USERNAME / YHT_PASSWORD，跳过永恒泰实时测试")
def test_yht_live_quote():
    adapter = create_adapter(get_cfg("yht"))
    items = adapter.quote({"productLargeId": None, "destCode": "US", "destName": "美国", "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX"})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) >= 10 and len(valid) >= 10
    cheapest = min(valid, key=lambda x: x["totalChargeStandard"])
    print("\n[永恒泰实时] 渠道", len(items), "有效", len(valid), "最低总价", cheapest["totalChargeStandard"], cheapest["productName"])


# ---------- 均辉（hecny.cc，type = junhui）适配器 ----------
from adapters.junhui import JunhuiAdapter, looks_logged_in, parse_quotes_html  # noqa: E402

JUNHUI_TABLE_HTML = """<!DOCTYPE HTML><html><head><meta charset="utf-8"></head><body>
<form id="awbList" method="post" action="/straight/straightBestPrice/list.action">
<div class="mt-20"><table class="table table-border table-bordered table-bg table-sort">
<thead><tr class="text-c">
<th width="25">序列</th><th width="70">渠道代码</th><th width="50">渠道名称</th><th width="50">是否换发票</th>
<th width="50">国家</th><th width="50">重量</th><th width="50">单价</th><th width="50">挂号费</th>
<th width="50">燃油率%</th><th width="50">排仓费</th><th width="80">旺季/紧急附加费</th><th width="80">费用(含燃油)</th>
</tr></thead>
<tbody>
<tr class="text-c" style="background-color: #e1e1e1;">
<td>1</td><td>FEDI</td><td>(美西) 香港联邦代理FEDI(IE)报价</td><td>否</td><td>US</td><td>20.0</td>
<td >55.94</td><td >0.0</td><td >38.25</td><td >0.0</td><td >251.76</td><td >1370.62</td>
</tr>
<tr class="text-l" style="display:none"><td colspan="11">说明：
1、以上价格不包括燃油附加费；&amp; 备注</td></tr>
<tr class="text-c" style="background-color: #e1e1e1;">
<td>2</td><td>UPSH</td><td>HK UPSH代理价</td><td>否</td><td>US</td><td>20.0</td>
<td >141.22</td><td >5.5</td><td >39.0</td><td >1.0</td><td >444.34</td><td >3275.18</td>
</tr>
<tr class="text-l" style="display:none"><td colspan="11">特别说明：UPS 渠道</td></tr>
</tbody></table></div></form>
<script>document.getElementById("countryPrice").value = "US";</script>
</body></html>"""

JUNHUI_LOGIN_OK = """<html><body><section class="Hui-article-box"><div id="iframe_box"><iframe src="/welcome.htm"></iframe>
<input type="hidden" id="business" value="$business"></div></section></body></html>"""
JUNHUI_LOGIN_PAGE = """<html><body><form action="operlogin" method="post" name="loginForm">
<input name="name" type="text"><input name="pwd" type="password"></form></body></html>"""


def test_junhui_parse_quotes_html():
    rows = parse_quotes_html(JUNHUI_TABLE_HTML)
    assert len(rows) == 2
    r = rows[0]
    assert r["seq"] == 1 and r["code"] == "FEDI" and r["name"] == "(美西) 香港联邦代理FEDI(IE)报价"
    assert r["invoice"] == "否" and r["country"] == "US" and r["weight"] == 20.0
    assert r["unitPrice"] == 55.94 and r["regFee"] == 0.0 and r["fuelRate"] == 38.25
    assert r["storageFee"] == 0.0 and r["peakFee"] == 251.76 and r["total"] == 1370.62
    assert r["remark"].startswith("说明：\n1、以上价格不包括燃油附加费；& 备注")
    r2 = rows[1]
    assert r2["code"] == "UPSH" and r2["regFee"] == 5.5 and r2["storageFee"] == 1.0 and r2["peakFee"] == 444.34
    assert r2["total"] == 3275.18 and r2["remark"] == "特别说明：UPS 渠道"
    # 无数据（表头只有 th）→ 空列表
    empty = JUNHUI_TABLE_HTML.split("<tbody>")[0] + "<tbody>\n</tbody></table></body></html>"
    assert parse_quotes_html(empty) == []
    assert parse_quotes_html("") == []


def test_junhui_looks_logged_in():
    assert looks_logged_in(JUNHUI_LOGIN_OK) is True
    assert looks_logged_in(JUNHUI_LOGIN_PAGE) is False
    assert looks_logged_in("") is False


def test_junhui_map_row():
    row = JunhuiAdapter._map_row(parse_quotes_html(JUNHUI_TABLE_HTML)[0], "美国", "包裹")
    assert row["productId"] == 1 and row["productCode"] == "FEDI"
    assert row["productLargeName"] == "FEDEX" and row["productCategoryName"] == "FEDI"
    assert row["destName"] == "US" and row["chargeUnit"] == "KG" and row["weig"] == 20.0
    # 单价已含燃油：运费 = 55.94 × 20 = 1118.8；附加费 = 旺季 251.76；总费用取页面值
    assert row["chargeYf"] == 1118.8 and row["fuelRate"] == 38.25 and row["fuelCharge"] is None
    assert row["otherfeeStandard"] == 251.76
    assert row["otherfeeList"] == [{"ardedCode": "PEAK", "ardedName": "旺季/紧急附加费", "charge": 251.76,
                                    "formula": "", "remark": ""}]
    assert row["totalChargeStandard"] == 1370.62 and row["totalChargeUnitSum"] == 68.53
    assert row["standardCur"] == "RMB" and row["usableGoodsTypes"] == "包裹"
    assert row["remarkList"] and row["remarkList"][0].startswith("说明：")
    assert row["exception"] == "" and row["invoiceSwap"] == "否"
    row2 = JunhuiAdapter._map_row(parse_quotes_html(JUNHUI_TABLE_HTML)[1], "美国", "包裹")
    assert row2["productLargeName"] == "UPS"
    assert row2["otherfeeStandard"] == 5.5 + 1.0 + 444.34
    assert [f["ardedName"] for f in row2["otherfeeList"]] == ["挂号费", "排仓费", "旺季/紧急附加费"]
    # 归一化后可直接参与评分
    nq = normalize_quote(row, "junhui", "均辉")
    score_quotes([nq])
    assert nq["systemLabel"] == "均辉" and nq["totalChargeStandard"] == 1370.62 and nq["score"] is not None


def test_junhui_quote_flow_mocked(monkeypatch):
    monkeypatch.setenv("JUNHUI_USERNAME", "SZBG_VIP")
    monkeypatch.setenv("JUNHUI_PASSWORD", "pw")
    cfg = get_cfg("junhui")
    adapter = create_adapter(cfg)
    assert isinstance(adapter, JunhuiAdapter)
    assert adapter.base_url == "https://www.hecny.cc" and adapter.username == "SZBG_VIP"
    calls = []

    def fake_post(url, data=None, headers=None, timeout=None, allow_redirects=True):
        calls.append((url, data, headers))
        if url.endswith("/operlogin"):
            return FakeResp(text=JUNHUI_LOGIN_OK)
        return FakeResp(text=JUNHUI_TABLE_HTML)

    adapter._session.post = fake_post
    # 1 件 10KG 0.1CBM：收费重 = max(10, 0.1×1e6/6000=16.67) = 16.67
    items = adapter.quote({"destCode": "us", "destName": "美国", "pcs": 1, "actual": "10", "volcbm": "0.1",
                           "packing": "WPX", "productLargeId": None})
    assert len(items) == 2
    login_url, login_data, login_hd = calls[0]
    assert login_url == "https://www.hecny.cc/operlogin"
    assert login_data == {"name": "SZBG_VIP", "pwd": "pw"}
    q_url, q_data, q_hd = calls[1]
    assert q_url == "https://www.hecny.cc/straight/straightBestPrice/list.action"
    assert q_data == {"countCode": "US", "hawbTypeId": "2", "type": "ALL", "wt": "16.67"}
    assert q_hd["Referer"] == "https://www.hecny.cc/straight/PriceList.shtml"
    # 页签过滤
    for plid, expect in [(1560, ["(美西) 香港联邦代理FEDI(IE)报价"]), (1561, ["HK UPSH代理价"]),
                         (1559, []), (1469, [])]:
        got = adapter._apply_tab_filter(items, plid)
        assert [x["productName"] for x in got] == expect
    # 文件件 → hawbTypeId=1；已登录不重复登录
    calls.clear()
    adapter.quote({"destCode": "US", "actual": "5", "volcbm": "0", "packing": "DOC"})
    assert len(calls) == 1 and calls[0][1] == {"countCode": "US", "hawbTypeId": "1", "type": "ALL", "wt": "5"}


def test_junhui_relogin_and_failures(monkeypatch):
    monkeypatch.setenv("JUNHUI_USERNAME", "u")
    monkeypatch.setenv("JUNHUI_PASSWORD", "p")
    adapter = create_adapter(get_cfg("junhui"))
    seq = []

    def fake_post(url, data=None, headers=None, timeout=None, allow_redirects=True):
        seq.append(url.rsplit("/", 1)[-1])
        if url.endswith("/operlogin"):
            return FakeResp(text=JUNHUI_LOGIN_OK)
        # 第一次查价返回登录页（会话过期）→ 重登后第二次正常
        if seq.count("list.action") == 1:
            return FakeResp(text=JUNHUI_LOGIN_PAGE)
        return FakeResp(text=JUNHUI_TABLE_HTML)

    adapter._session.post = fake_post
    items = adapter.quote({"destCode": "US", "actual": "20", "volcbm": "0", "packing": "WPX"})
    assert len(items) == 2
    assert seq == ["operlogin", "list.action", "operlogin", "list.action"]

    # 登录失败：登录接口返回的仍是登录页
    adapter2 = create_adapter(get_cfg("junhui"))
    adapter2._session.post = lambda *a, **k: FakeResp(text=JUNHUI_LOGIN_PAGE)
    with pytest.raises(QuoteError) as ei:
        adapter2.quote({"destCode": "US", "actual": "10"})
    assert "均辉登录失败" in str(ei.value)

    # 参数校验
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "", "actual": "10"})
    assert "需要目的地" in str(ei.value)
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "0", "volcbm": "0"})
    assert "实重或体积" in str(ei.value)


def test_junhui_missing_credentials(monkeypatch):
    monkeypatch.delenv("JUNHUI_USERNAME", raising=False)
    monkeypatch.delenv("JUNHUI_PASSWORD", raising=False)
    adapter = JunhuiAdapter(dict(get_cfg("junhui")))
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "10"})
    assert "未配置 均辉 账号" in str(ei.value) and "JUNHUI_USERNAME" in str(ei.value)


HAS_JUNHUI = bool(os.environ.get("JUNHUI_USERNAME") and os.environ.get("JUNHUI_PASSWORD"))


@pytest.mark.skipif(not HAS_JUNHUI, reason="未设置 JUNHUI_USERNAME / JUNHUI_PASSWORD，跳过均辉实时测试")
def test_junhui_live_quote():
    adapter = create_adapter(get_cfg("junhui"))
    items = adapter.quote({"productLargeId": None, "destCode": "US", "destName": "美国", "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX"})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) >= 10 and len(valid) >= 10
    for x in valid:
        assert x["totalChargeStandard"] > 0 and x["productLargeName"] in {"DHL", "FEDEX", "UPS", "专线"}
    cheapest = min(valid, key=lambda x: x["totalChargeStandard"])
    print("\n[均辉实时] 渠道", len(items), "有效", len(valid), "最低总价", cheapest["totalChargeStandard"], cheapest["productName"])


# ---------- 超润（chaorun.kingtrans.cn，type = chaorun）适配器 ----------
from adapters.chaorun import (  # noqa: E402
    ChaorunAdapter, looks_logged_in as chaorun_logged_in, parse_quotes_html as parse_chaorun_html,
)

CHAORUN_HTML = """<!DOCTYPE html><html><head><meta http-equiv="Content-Type" content="text/html; charset=utf-8" /></head><body>
<form id="searchForm" method="post" action="/nclient/CClientPrice?action=getAnalyse&isPage=1&pageflag=1"></form>
<table class="tablelist">
<thead><tr>
<th>渠道简写</th><th>目的地</th><th>结算重量</th><th>材积除</th><th>重量段</th><th>单价</th><th>燃油附加</th>
<th>金额</th><th>渠道加收</th><th>预计递送时间</th><th>可走物品</th><th>燃油费</th><th>报价备注</th><th>特殊备注</th><th>渠道限制</th>
</tr></thead>
<tbody>
<tr >
<td>大陆UPS红单7000</td><td>美国</td><td>14.5</td><td>7000</td><td>14.500-14.500</td><td>76.07</td><td>1.39</td>
<td style='color:red'>1103.02</td>
<td><a title="点击查看渠道加收" onclick="price_showDiv('note','tr_table1_p_div2_0')">818.040</a></td>
<td></td><td></td><td></td>
<td><a title="点击查看报价备注" onclick="price_showDiv('note','tr_table1_p_div1_0')">查看备注</a></td>
<td><a title="点击查看特殊备注" onclick="price_showDiv('note','tr_table1_p_div_0')">特殊备注</a></td>
<td><a title="点击查看渠道限制" onclick="price_showDiv('note','tr_table1_p_div3_0')">查看渠道限制</a></td>
</tr>
<tr style='height:0px;'><td colspan="20"><div id="tr_table1_p_div_0" style="display:none">
特殊备注:</div></td></tr>
<tr style='height:0px;'><td colspan="20"><div id="tr_table1_p_div1_0" style="display:none">
报价备注:1.截单时间：周一至周五 13:30。&lt;/p&gt;2.带电需提前告知。</div></td></tr>
<tr style='height:0px;'><td colspan="20"><div id="tr_table1_p_div_quotenote_channel_0" style="display:none">
报价备注:渠道级备注</div></td></tr>
<tr style='height:0px;'><td colspan="20"><div id="tr_table1_p_div2_0" style="display:none">
<table><tr><td></td><td>条件</td><td>应收费用类别</td><td>币别</td><td>金额</td><td>计算公式</td></tr>
<tr><td></td><td>[单票材积>20]</td><td>实重不足货件</td><td>人民币</td><td></td><td>CASE WHEN 件数>=1 THEN 1000*燃油费 END</td></tr>
<tr><td></td><td>[单件实重>=65]</td><td>超大型货件费</td><td>人民币</td><td>589.8</td><td>CASE WHEN 实重>=0 THEN 589.8*件数 END</td></tr>
<tr><td></td><td>[单件实重>24]</td><td>超长超重费</td><td>人民币</td><td>228.24</td><td>CASE WHEN 结算重>0 THEN 164.2*燃油费*件数 END</td></tr>
</table></div></td></tr>
<tr style='height:0px;'><td colspan="20"><div id="tr_table1_p_div3_0" style="display:none">
<table><tr><td></td><td>限制条件</td><td>限制提示</td></tr>
<tr><td></td><td>[最长>=260]</td><td>UPS拒收最长边超260CM的货物</td></tr>
</table></div></td></tr>
<tr >
<td>大陆联邦美国包税IP5000</td><td>美国</td><td>20</td><td>5000</td><td>20.000-20.000</td><td>115.62</td><td>含燃油</td>
<td style='color:red'>2312.3</td><td></td><td>3-5天</td><td>【普货】</td><td></td>
<td>查看备注</td><td>特殊备注</td><td>查看渠道限制</td>
</tr>
<tr style='height:0px;'><td colspan="20"><div id="tr_table1_p_div1_1" style="display:none">报价备注:联邦渠道备注</div></td></tr>
</tbody></table></body></html>"""

CHAORUN_LOGIN_OK = """<html><body><table><tr><td><a href="javascript:;">｜ 退出系统 ｜</a></td></tr></table>
<iframe src="/nclient/Logon?action=head"></iframe></body></html>"""
CHAORUN_LOGIN_PAGE = """<html><body><form name="formLogin" id="n_login_form"><input id="userid"><input id="password">
<input type="button" value="登 录/Login" onclick="sub();"></form></body></html>"""


def test_chaorun_parse_quotes_html():
    rows = parse_chaorun_html(CHAORUN_HTML)
    assert len(rows) == 2
    r = rows[0]
    assert r["name"] == "大陆UPS红单7000" and r["dest"] == "美国"
    assert r["weight"] == 14.5 and r["divSize"] == 7000.0 and r["weightSegment"] == "14.500-14.500"
    assert r["unitPrice"] == 76.07 and r["fuelRate"] == 1.39 and r["amount"] == 1103.02
    assert r["surcharge"] == 818.04
    assert [f["name"] for f in r["fees"]] == ["实重不足货件", "超大型货件费", "超长超重费"]
    assert r["fees"][1]["amount"] == 589.8 and r["fees"][0]["amount"] is None
    assert r["limits"] == [{"condition": "[最长>=260]", "message": "UPS拒收最长边超260CM的货物"}]
    notes = [n["type"] + ":" + n["text"] for n in r["notes"]]
    assert "报价备注:1.截单时间：周一至周五 13:30。\n2.带电需提前告知。" in notes
    assert "报价备注:渠道级备注" in notes
    r2 = rows[1]
    assert r2["name"] == "大陆联邦美国包税IP5000" and r2["fuelText"] == "含燃油" and r2["fuelRate"] is None
    assert r2["agingText"] == "3-5天" and r2["goods"] == "【普货】" and r2["surcharge"] == 0.0
    assert r2["fees"] == [] and r2["limits"] == []
    # 无记录页面 / 空页面
    assert parse_chaorun_html("<html><body><table class='tablelist'><tr><td>无记录</td></tr></table></body></html>") == []
    assert parse_chaorun_html("") == []


def test_chaorun_looks_logged_in():
    assert chaorun_logged_in(CHAORUN_LOGIN_OK, "https://chaorun.kingtrans.cn/nclient/Logon?action=initMenu") is True
    assert chaorun_logged_in(CHAORUN_LOGIN_OK) is True
    assert chaorun_logged_in(CHAORUN_LOGIN_PAGE, "https://chaorun.kingtrans.cn/new_index.jsp") is False
    assert chaorun_logged_in("") is False


def test_chaorun_map_block():
    row = ChaorunAdapter._map_block(parse_chaorun_html(CHAORUN_HTML)[0], "美国")
    assert row["productName"] == "大陆UPS红单7000" and row["productCode"] == "大陆UPS红单7000"
    assert row["productLargeName"] == "UPS" and row["productCategoryName"] == "UPS"
    assert row["destName"] == "美国" and row["chargeUnit"] == "KG" and row["weig"] == 14.5
    assert row["divSize"] == 7000.0
    # 金额 = 单价 × 结算重量（单价已含燃油），totalChargeUnitSum = 金额 / 结算重量
    assert row["chargeYf"] == 1103.02 and row["fuelRate"] == 1.39 and row["fuelCharge"] is None
    assert row["otherfeeStandard"] == 818.04
    assert [f["ardedName"] for f in row["otherfeeList"]] == ["超大型货件费", "超长超重费"]
    assert row["otherfeeList"][0]["charge"] == 589.8 and row["otherfeeList"][0]["remark"].startswith("条件：")
    assert row["totalChargeStandard"] == 1103.02 and row["totalChargeUnitSum"] == 76.07
    assert row["standardCur"] == "RMB" and row["exception"] == ""
    assert any(n.startswith("渠道加收") for n in row["remarkList"])
    assert any(n.startswith("报价备注") for n in row["remarkList"])
    assert any(n.startswith("渠道限制") for n in row["remarkList"])
    row2 = ChaorunAdapter._map_block(parse_chaorun_html(CHAORUN_HTML)[1], "美国")
    assert row2["productLargeName"] == "FEDEX" and row2["totalChargeUnitSum"] == round(2312.3 / 20, 2)
    assert row2["agingText"] == "3-5天" and row2["usableGoodsTypes"] == "【普货】"
    assert row2["otherfeeStandard"] == 0.0 and row2["otherfeeList"] == []
    nq = normalize_quote(row, "chaorun", "超润")
    score_quotes([nq])
    assert nq["systemLabel"] == "超润" and nq["score"] is not None


def test_chaorun_quote_flow_mocked(monkeypatch):
    monkeypatch.setenv("CHAORUN_USERNAME", "13028815799")
    monkeypatch.setenv("CHAORUN_PASSWORD", "pw")
    adapter = create_adapter(get_cfg("chaorun"))
    assert isinstance(adapter, ChaorunAdapter)
    assert adapter.base_url == "https://chaorun.kingtrans.cn" and adapter.username == "13028815799"
    calls = []

    def fake_get(url, headers=None, timeout=None):
        calls.append(("GET", url, None, headers))
        return FakeResp({})

    def fake_post(url, data=None, headers=None, timeout=None, allow_redirects=True):
        calls.append(("POST", url, data, headers))
        if "action=logon" in url:
            return FakeResp(text=CHAORUN_LOGIN_OK, headers={}, status_code=200)
        return FakeResp(text=CHAORUN_HTML)

    adapter._session.get = fake_get
    adapter._session.post = fake_post
    # 抓包字段：weight=实重、rwtype=1 立方米、rwvalue=体积
    items = adapter.quote({"destCode": "us", "destName": "美国", "pcs": 1, "actual": "10", "volcbm": "0.1",
                           "packing": "WPX", "productLargeId": None})
    assert len(items) == 2
    method, url, data, hd = calls[0]
    assert method == "GET" and url.endswith("/nclient/Logon?action=getIsNeedCaptcha")
    method, url, data, hd = calls[1]
    assert method == "POST" and url.endswith("/nclient/Logon?action=logon")
    assert data == {"language": "zh_CN", "userid": "13028815799", "password": "pw"}
    method, url, data, hd = calls[2]
    assert url.endswith("/nclient/CClientPrice?action=getAnalyse&isPage=1&pageflag=1")
    assert data["orgLookup.country"] == "US" and data["orgLookup.countryname"] == "美国"
    assert data["weight"] == "10" and data["rwtype"] == "1" and data["rwvalue"] == "0.1"
    assert data["goodstype"] == "WPX" and data["showDataType"] == "1" and data["logisticflag"] == "1"
    assert hd["Referer"].endswith("/nclient/CClientPrice?action=getAnalyse")
    # 页签过滤
    for plid, expect in [(1561, ["大陆UPS红单7000"]), (1560, ["大陆联邦美国包税IP5000"]), (1559, []), (1469, [])]:
        got = adapter._apply_tab_filter(items, plid)
        assert [x["productName"] for x in got] == expect
    # 无体积 → rwtype=0；已登录不重复登录
    calls.clear()
    adapter.quote({"destCode": "US", "actual": "5", "volcbm": "0", "packing": "DOC"})
    assert len(calls) == 1 and calls[0][2]["rwtype"] == "0" and calls[0][2]["rwvalue"] == ""
    assert calls[0][2]["weight"] == "5" and calls[0][2]["goodstype"] == "DOC"


def test_chaorun_relogin_and_failures(monkeypatch):
    monkeypatch.setenv("CHAORUN_USERNAME", "u")
    monkeypatch.setenv("CHAORUN_PASSWORD", "p")
    adapter = create_adapter(get_cfg("chaorun"))
    seq = []

    def fake_get(url, headers=None, timeout=None):
        return FakeResp({})

    def fake_post(url, data=None, headers=None, timeout=None, allow_redirects=True):
        if "action=logon" in url:
            seq.append("login")
            return FakeResp(text=CHAORUN_LOGIN_OK)
        seq.append("query")
        # 第一次查价返回登录页（会话过期）→ 重登后第二次正常
        if seq.count("query") == 1:
            return FakeResp(text=CHAORUN_LOGIN_PAGE)
        return FakeResp(text=CHAORUN_HTML)

    adapter._session.get = fake_get
    adapter._session.post = fake_post
    items = adapter.quote({"destCode": "US", "actual": "10", "volcbm": "0.1", "packing": "WPX"})
    assert len(items) == 2
    assert seq == ["login", "query", "login", "query"]

    # 登录失败：登录接口返回的仍是登录页
    adapter2 = create_adapter(get_cfg("chaorun"))
    adapter2._session.get = fake_get
    adapter2._session.post = lambda *a, **k: FakeResp(text=CHAORUN_LOGIN_PAGE)
    with pytest.raises(QuoteError) as ei:
        adapter2.quote({"destCode": "US", "actual": "10"})
    assert "超润登录失败" in str(ei.value)

    # 参数校验
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "", "actual": "10"})
    assert "需要目的地" in str(ei.value)
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "0", "volcbm": "0"})
    assert "实重或体积" in str(ei.value)


def test_chaorun_missing_credentials(monkeypatch):
    monkeypatch.delenv("CHAORUN_USERNAME", raising=False)
    monkeypatch.delenv("CHAORUN_PASSWORD", raising=False)
    adapter = ChaorunAdapter(dict(get_cfg("chaorun")))
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "10"})
    assert "未配置 超润 账号" in str(ei.value) and "CHAORUN_USERNAME" in str(ei.value)


HAS_CHAORUN = bool(os.environ.get("CHAORUN_USERNAME") and os.environ.get("CHAORUN_PASSWORD"))


@pytest.mark.skipif(not HAS_CHAORUN, reason="未设置 CHAORUN_USERNAME / CHAORUN_PASSWORD，跳过超润实时测试")
def test_chaorun_live_quote():
    adapter = create_adapter(get_cfg("chaorun"))
    items = adapter.quote({"productLargeId": None, "destCode": "US", "destName": "美国", "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX"})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) >= 5 and len(valid) >= 5
    for x in valid:
        assert x["totalChargeStandard"] > 0 and x["productLargeName"] in {"DHL", "FEDEX", "UPS", "专线"}
    cheapest = min(valid, key=lambda x: x["totalChargeStandard"])
    print("\n[超润实时] 渠道", len(items), "有效", len(valid), "最低总价", cheapest["totalChargeStandard"], cheapest["productName"])


# ---------- 一代（erp.1st56.com OMS，type = yidai）适配器 ----------
from adapters.yidai import YidaiAdapter, _jwt_payload, _percent  # noqa: E402


def yidai_row(**over):
    """合成的一代报价行（字段与真实 fetch-rows 响应一致，取自 US 10KG 抓包）。"""
    it = {
        "channel_name": "香港联邦美国小货价", "query_price_id": "2137480841943773184",
        "freight_formula": "497.20000", "unit_freight": "49.72", "unit_conversion_amount": "88.71",
        "origin": "中国香港", "surcharge_fee_name_list": "旺季附加费;进口处理费", "weight": "10.000",
        "channel_code": "FHK14-ICP", "carrier": "FedEx", "conversion_amount": "887.05",
        "freight_amount": "497.20", "quicker_order": "1902920800646168576", "fuel_rate": "38.25%",
        "details": json.dumps({"priceDetailList": [
            {"amount": 497.2, "feeName": "运费", "currency": "CNY", "fuelRate": "38.25%", "fuelAmount": 190.18,
             "chargeableWeight": 10.0},
            {"amount": 139.0, "feeName": "旺季附加费", "currency": "CNY", "fuelRate": "38.25%", "fuelAmount": 53.17,
             "chargeableWeight": 10.0},
            {"amount": 7.5, "feeName": "进口处理费", "currency": "CNY", "fuelRate": "0.00%", "fuelAmount": 0,
             "chargeableWeight": 10.0},
        ]}, ensure_ascii=False),
        "volume_divisor": "5000", "id": "2137480841943773185", "freight_fuel_amount": "190.18",
        "channel_remarks": "FHK14-ICP备注：\n1.渠道名称：FHK14-ICP\n2.材积除数：材积/5000",
    }
    it.update(over)
    return it


def test_yidai_percent_and_jwt_payload():
    assert _percent("38.25%") == 0.3825 and _percent("0.00%") == 0.0 and _percent("1.39") == 1.39
    assert _percent(None) is None and _percent("abc%") is None
    # JWT 第二段是 base64url 的 JSON，取 org
    payload = base64.urlsafe_b64encode(json.dumps({"org": "01", "sub": "x", "exp": 1}).encode()).decode().rstrip("=")
    assert _jwt_payload("aaa." + payload + ".sig")["org"] == "01"
    assert _jwt_payload("not-a-jwt") == {}


def test_yidai_map_row():
    row = YidaiAdapter._map_row(yidai_row(), "美国")
    assert row["productName"] == "香港联邦美国小货价" and row["productCode"] == "FHK14-ICP"
    assert row["productLargeName"] == "FEDEX" and row["productCategoryName"] == "FedEx"
    assert row["weig"] == 10.0 and row["divSize"] == 5000.0 and row["chargeUnit"] == "KG"
    assert row["chargeYf"] == 497.2 and row["chargeYfNoFuel"] == 497.2
    assert row["fuelCharge"] == 190.18 and row["fuelRate"] == 0.3825
    # 附加费 = 旺季(139+燃油53.17) + 进口处理费 7.5 = 199.67
    assert row["otherfeeStandard"] == 199.67
    assert [(f["ardedName"], f["charge"]) for f in row["otherfeeList"]] == [("旺季附加费", 192.17), ("进口处理费", 7.5)]
    assert "燃油 53.17" in row["otherfeeList"][0]["remark"]
    assert row["totalChargeStandard"] == 887.05 and row["totalChargeUnitSum"] == 88.71
    assert row["standardCur"] == "CNY" and row["exception"] == ""
    assert row["remarkList"][0].startswith("FHK14-ICP备注") and row["remarkList"][1] == "附加费：旺季附加费;进口处理费"
    assert row["zoneSchemeZoneName"] == "中国香港"
    # 专线页签（3PE 等非三大快递）
    r2 = YidaiAdapter._map_row(yidai_row(carrier="3PE", channel_name="3PE Express 快递5000",
                                          channel_code="3PE", conversion_amount="1036.00",
                                          freight_amount="1036.00", freight_fuel_amount="0.00", fuel_rate="0.00%",
                                          details=json.dumps({"priceDetailList": [
                                              {"amount": 1036.0, "feeName": "运费", "currency": "CNY",
                                               "fuelAmount": 0}]})), "美国")
    assert r2["productLargeName"] == "专线" and r2["otherfeeStandard"] == 0.0 and r2["otherfeeList"] == []
    nq = normalize_quote(row, "yidai", "一代")
    score_quotes([nq])
    assert nq["systemLabel"] == "一代" and nq["score"] is not None


def test_yidai_quote_flow_mocked(monkeypatch):
    monkeypatch.setenv("YIDAI_USERNAME", "0100090")
    monkeypatch.setenv("YIDAI_PASSWORD", "pw")
    adapter = create_adapter(get_cfg("yidai"))
    assert isinstance(adapter, YidaiAdapter)
    assert adapter.base_url == "https://erp.1st56.com" and adapter.username == "0100090"
    payload = base64.urlsafe_b64encode(json.dumps({"org": "01", "sub": "x"}).encode()).decode().rstrip("=")
    token = "eyJhbGciOiJIUzUxMiJ9." + payload + ".sig"
    calls = []

    def fake_post(url, data=None, headers=None, timeout=None):
        calls.append((url, data, headers))
        if url.endswith("/api/admin/login"):
            return FakeResp({"code": 200, "msg": "操作成功", "data": token})
        if url.endswith("/api/client-server/queryPrice/search"):
            return FakeResp({"code": 200, "data": {"query_price_id": "Q-1"}})
        return FakeResp({"code": 200, "data": {"data": [yidai_row(), yidai_row(
            channel_name="香港DHL代理美国", channel_code="DHK01-US促销", carrier="DHL",
            conversion_amount="778.00", unit_conversion_amount="77.80", freight_amount="581.00",
            freight_fuel_amount="0.00", fuel_rate="0.00%", volume_divisor="5000",
            details=json.dumps({"priceDetailList": [
                {"amount": 581.0, "feeName": "运费", "currency": "CNY", "fuelAmount": 0},
                {"amount": 197.0, "feeName": "旺季附加费", "currency": "CNY", "fuelAmount": 0}]}))],
            "rowCount": 2}})

    adapter._session.post = fake_post
    items = adapter.quote({"destCode": "us", "destName": "美国", "pcs": 1, "actual": "10", "volcbm": "0.1",
                           "packing": "WPX", "productLargeId": None})
    assert len(items) == 2
    url, data, hd = calls[0]
    assert url == "https://erp.1st56.com/api/admin/login"
    assert data == {"username": "0100090", "password": "pw"}
    url, body, hd = calls[1]
    assert url == "https://erp.1st56.com/api/client-server/queryPrice/search"
    sent = json.loads(body.decode("utf-8"))
    # 收费重 = max(实重 10, 0.1CBM×1e6/6000=16.67)
    assert sent["countryCode"] == "US" and sent["weight"] == 16.67 and sent["countWeightType"] == "0"
    assert sent["pagType"] == "1" and sent["quantity"] == 1 and sent["quotationType"] == "0"
    assert sent["bussinessTypeList"] == ["0", "1", "2"] and sent["returnErrorFreight"] == 0
    assert hd["authorization"] == token and hd["currentorg"] == "01" and hd["currentsys"] == "oms"
    url, body, hd = calls[2]
    assert url == "https://erp.1st56.com/api/itable/fetch-rows"
    sent = json.loads(body.decode("utf-8"))
    assert sent["tableId"] == "clientQueryprice" and sent["startRow"] == 0 and sent["endRow"] == 1000
    assert sent["filterModel"]["query_price_id"]["values"] == ["Q-1"]
    # 页签过滤
    for plid, expect in [(1560, ["香港联邦美国小货价"]), (1559, ["香港DHL代理美国"]), (1561, []), (1469, [])]:
        got = adapter._apply_tab_filter(items, plid)
        assert [x["productName"] for x in got] == expect
    # 文件 → pagType=0；已登录不重复登录
    calls.clear()
    adapter.quote({"destCode": "US", "actual": "5", "volcbm": "0", "packing": "DOC"})
    assert len(calls) == 2 and json.loads(calls[0][1].decode("utf-8"))["pagType"] == "0"
    assert json.loads(calls[0][1].decode("utf-8"))["weight"] == 5


def test_yidai_relogin_and_failures(monkeypatch):
    monkeypatch.setenv("YIDAI_USERNAME", "u")
    monkeypatch.setenv("YIDAI_PASSWORD", "p")
    adapter = create_adapter(get_cfg("yidai"))
    payload = base64.urlsafe_b64encode(json.dumps({"org": "01"}).encode()).decode().rstrip("=")
    token = "h." + payload + ".s"
    seq = []

    def fake_post(url, data=None, headers=None, timeout=None):
        if url.endswith("/api/admin/login"):
            seq.append("login")
            return FakeResp({"code": 200, "data": token})
        if url.endswith("/queryPrice/search"):
            seq.append("search")
            # 第一次查价返回 code=401（登录失效）→ 重登后第二次正常
            if seq.count("search") == 1:
                return FakeResp({"code": 401, "msg": "未登录"})
            return FakeResp({"code": 200, "data": {"query_price_id": "Q-2"}})
        seq.append("rows")
        return FakeResp({"code": 200, "data": {"data": [yidai_row()], "rowCount": 1}})

    adapter._session.post = fake_post
    items = adapter.quote({"destCode": "US", "actual": "10", "volcbm": "0", "packing": "WPX"})
    assert len(items) == 1
    assert seq == ["login", "search", "login", "search", "rows"]

    # 登录失败
    adapter2 = create_adapter(get_cfg("yidai"))
    adapter2._session.post = lambda *a, **k: FakeResp({"code": 500, "msg": "用户名或密码错误"})
    with pytest.raises(QuoteError) as ei:
        adapter2.quote({"destCode": "US", "actual": "10"})
    assert "一代登录失败" in str(ei.value) and "用户名或密码错误" in str(ei.value)

    # 查价失败（无可用渠道）
    adapter3 = create_adapter(get_cfg("yidai"))
    adapter3._token = token
    adapter3._token_ts = 9e18
    adapter3._session.post = lambda *a, **k: FakeResp({"code": 500, "msg": "无可用渠道！"})
    with pytest.raises(QuoteError) as ei:
        adapter3.quote({"destCode": "US", "actual": "10"})
    assert "一代查价失败" in str(ei.value) and "无可用渠道" in str(ei.value)

    # 参数校验
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "", "actual": "10"})
    assert "需要目的地" in str(ei.value)
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "0", "volcbm": "0"})
    assert "实重或体积" in str(ei.value)


def test_yidai_missing_credentials(monkeypatch):
    monkeypatch.delenv("YIDAI_USERNAME", raising=False)
    monkeypatch.delenv("YIDAI_PASSWORD", raising=False)
    adapter = YidaiAdapter(dict(get_cfg("yidai")))
    with pytest.raises(QuoteError) as ei:
        adapter.quote({"destCode": "US", "actual": "10"})
    assert "未配置 一代 账号" in str(ei.value) and "YIDAI_USERNAME" in str(ei.value)


HAS_YIDAI = bool(os.environ.get("YIDAI_USERNAME") and os.environ.get("YIDAI_PASSWORD"))


@pytest.mark.skipif(not HAS_YIDAI, reason="未设置 YIDAI_USERNAME / YIDAI_PASSWORD，跳过一代实时测试")
def test_yidai_live_quote():
    adapter = create_adapter(get_cfg("yidai"))
    items = adapter.quote({"productLargeId": None, "destCode": "US", "destName": "美国", "pcs": 1,
                           "actual": "10", "volcbm": "0.1", "packing": "WPX"})
    valid = [x for x in items if not (x.get("exception") or "").strip()]
    assert len(items) >= 5 and len(valid) >= 5
    for x in valid:
        assert x["totalChargeStandard"] > 0 and x["productLargeName"] in {"DHL", "FEDEX", "UPS", "专线"}
    cheapest = min(valid, key=lambda x: x["totalChargeStandard"])
    print("\n[一代实时] 渠道", len(items), "有效", len(valid), "最低总价", cheapest["totalChargeStandard"], cheapest["productName"])
