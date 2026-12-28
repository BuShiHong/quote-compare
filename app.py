"""报价比价系统 - FastAPI 后端

启动：python -m uvicorn app:app --host 127.0.0.1 --port 8010
（每个系统的账号密码取环境变量 <ID>_USERNAME / <ID>_PASSWORD，如 KLD_*、ITDIDA_*、GUANYU_*、LKL_*、DTD_*，
  或写在本地 config/systems.local.json（不提交到仓库）；云平台部署时监听平台注入的 PORT 环境变量）
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from adapters import create_adapter, normalize_quote, score_quotes, sort_quotes, summarize_exceptions
from adapters.base import QuoteError

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "systems.json"
# 本地凭据文件（不提交到仓库，.gitignore 已忽略）：按系统 id 覆盖 systems.json 里已有系统的
# username/password 等字段；id 不在 systems.json 里的条目会被忽略（系统清单以 systems.json 为准）。
LOCAL_CONFIG_PATH = ROOT / "config" / "systems.local.json"
STATIC_DIR = ROOT / "static"

app = FastAPI(title="报价比价系统", version="1.0.0")

_adapters: dict[str, Any] = {}
_adapters_loaded = False


def load_config() -> dict:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    systems = list(cfg.get("systems", []))
    if LOCAL_CONFIG_PATH.exists():
        try:
            local = json.loads(LOCAL_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            print(f"[warn] 读取 {LOCAL_CONFIG_PATH.name} 失败：{e}")
            local = {}
        by_id = {s.get("id"): s for s in systems}
        for ls in local.get("systems", []) or []:
            sid = ls.get("id")
            if sid and sid in by_id:
                by_id[sid].update(ls)
    cfg["systems"] = systems
    return cfg


def load_adapters(force: bool = False) -> dict[str, Any]:
    global _adapters, _adapters_loaded
    if _adapters_loaded and not force:
        return _adapters
    cfg = load_config()
    adapters = {}
    for s in cfg.get("systems", []):
        try:
            adapters[s["id"]] = create_adapter(s)
        except Exception as e:  # noqa: BLE001
            print(f"[warn] 系统 {s.get('id')} 初始化失败：{e}")
    _adapters = adapters
    _adapters_loaded = True
    return _adapters


def get_adapter(system_id: str):
    adapters = load_adapters()
    if system_id not in adapters:
        raise HTTPException(status_code=404, detail=f"未知的系统：{system_id}")
    return adapters[system_id]


class QuoteRequest(BaseModel):
    systems: list[str] = Field(default_factory=list)
    productLargeId: int | None = None
    destId: int | None = None
    destCode: str = ""
    destName: str = ""
    withStatId: int | None = None
    statCode: str = ""
    statName: str = ""
    pcs: Any = 1
    actual: Any = None
    volcbm: Any = None
    packing: str = "WPX"
    goodsTypes: list[str] = Field(default_factory=lambda: ["PH"])
    reWhCode: str = ""
    reZip: str = ""
    reCity: str = ""
    reState: str = ""
    reAddr: str = ""
    sortType: str = "PRICE"
    pcsList: list = Field(default_factory=list)


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/systems")
def api_systems():
    cfg = load_config()
    out = []
    for s in cfg.get("systems", []):
        out.append({
            "id": s["id"],
            "label": s.get("label") or s["id"],
            "type": s.get("type"),
            "enabled": bool(s.get("enabled", True)),
        })
    return {"systems": out}


@app.get("/api/meta")
def api_meta(system: str = "kld"):
    adapter = get_adapter(system)
    try:
        return adapter.meta()
    except QuoteError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"获取元数据失败：{e}")


@app.post("/api/quote")
def api_quote(req: QuoteRequest):
    adapters = load_adapters()
    req_dict = req.model_dump()

    results = []
    all_quotes: list[dict] = []
    for sid in req.systems:
        if sid not in adapters:
            results.append({"system": sid, "label": sid, "ok": False, "error": "未知的系统",
                            "totalChannels": 0, "validCount": 0, "exceptionSummary": [], "quotes": []})
            continue
        adapter = adapters[sid]
        try:
            raw_items = adapter.quote(req_dict)
            valid = []
            for it in raw_items:
                nq = normalize_quote(it, sid, adapter.label)
                if not nq["exception"]:
                    valid.append(nq)
            all_quotes.extend(valid)
            results.append({
                "system": sid,
                "label": adapter.label,
                "ok": True,
                "error": None,
                "totalChannels": len(raw_items),
                "validCount": len(valid),
                "exceptionSummary": summarize_exceptions(raw_items),
                "quotes": valid,
            })
        except QuoteError as e:
            results.append({"system": sid, "label": adapter.label, "ok": False, "error": str(e),
                            "totalChannels": 0, "validCount": 0, "exceptionSummary": [], "quotes": []})
        except Exception as e:  # noqa: BLE001
            results.append({"system": sid, "label": adapter.label, "ok": False,
                            "error": f"查价异常：{e}", "totalChannels": 0, "validCount": 0,
                            "exceptionSummary": [], "quotes": []})

    agg = score_quotes(all_quotes)
    sorted_quotes = sort_quotes(all_quotes, req.sortType)

    return {
        "query": req_dict,
        "results": results,
        "quotes": sorted_quotes,
        "aggregate": {
            "validCount": len(all_quotes),
            "totalChannels": sum(r["totalChannels"] for r in results),
            **agg,
        },
    }


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8010, reload=False)
