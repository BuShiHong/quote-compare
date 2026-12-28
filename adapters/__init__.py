"""适配器注册与工厂。"""
from __future__ import annotations

from .base import BaseAdapter, QuoteError, normalize_quote, score_quotes, sort_quotes, summarize_exceptions
from .kld import KldAdapter
from .generic import GenericHttpAdapter
from .itdida import ItdidaAdapter
from .kuajingv5 import KuajingV5Adapter
from .junhui import JunhuiAdapter
from .chaorun import ChaorunAdapter
from .yidai import YidaiAdapter

ADAPTER_TYPES = {
    "kld": KldAdapter,
    "generic_http": GenericHttpAdapter,
    "itdida": ItdidaAdapter,
    "kuajingv5": KuajingV5Adapter,
    "junhui": JunhuiAdapter,
    "chaorun": ChaorunAdapter,
    "yidai": YidaiAdapter,
}


def create_adapter(cfg: dict) -> BaseAdapter:
    typ = cfg.get("type", "")
    cls = ADAPTER_TYPES.get(typ)
    if not cls:
        raise QuoteError(f"未知的系统类型：{typ}")
    return cls(cfg)
