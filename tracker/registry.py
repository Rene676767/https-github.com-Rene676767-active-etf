"""抓取模組登錄表:自動載入 sources.py 與所有 tracker/src_*.py 裡的 Source 子類別。"""
import importlib
import pkgutil
from pathlib import Path

from . import sources
from .sources import Source

SOURCES = {}
FAILED = {}   # 載入失敗的模組 -> 錯誤訊息


def _register(module):
    for obj in vars(module).values():
        if isinstance(obj, type) and issubclass(obj, Source) and obj is not Source and obj.name:
            SOURCES[obj.name] = obj


_register(sources)
for m in pkgutil.iter_modules([str(Path(__file__).parent)]):
    if m.name.startswith("src_"):
        try:
            _register(importlib.import_module(f"{__package__}.{m.name}"))
        except Exception as e:  # 單一模組壞掉不影響其他投信
            FAILED[m.name] = f"{type(e).__name__}: {e}"


def source_for(etf_name):
    for cls in SOURCES.values():
        if cls.keyword and cls.keyword in etf_name:
            return cls.name
    return None
