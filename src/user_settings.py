"""用户参数持久化（飞行高度、选中的空域、批量日期跨度、批量时段、单次时段等）。"""
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional


class UserSettings:
    """持久化用户偏好设置到本地 JSON 文件。

    启动时加载，修改时调 save() 写回磁盘。
    不保存"开始/结束日期"——日期永远从 today+2 动态计算（用户要求）。
    """

    DEFAULTS: Dict[str, Any] = {
        "spc_top": 120,                # 最大飞行高度（米）
        "selected_space_id": "",       # 上次选中的空域 spcId
        "batch_date_span": 6,          # 一键申报日期跨度（天数；min_d ~ min_d+span-1）
        "batch_begin_hour": 8,         # 批量开始 时
        "batch_begin_min": 0,          # 批量开始 分
        "batch_end_hour": 20,          # 批量结束 时
        "batch_end_min": 0,            # 批量结束 分
        "single_begin_hour": 8,        # 单次开始 时
        "single_begin_min": 0,
        "single_end_hour": 20,         # 单次结束 时
        "single_end_min": 0,
    }

    def __init__(self, path: Optional[str] = None):
        # 默认存到 uom_auto/data/settings.json
        if path is None:
            base = Path(__file__).resolve().parent.parent / "data"
            base.mkdir(parents=True, exist_ok=True)
            path = str(base / "settings.json")
        self.path = path
        self._data: Dict[str, Any] = dict(self.DEFAULTS)
        self.load()

    def load(self) -> Dict[str, Any]:
        """从磁盘加载，缺失字段用默认值补齐。"""
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    # 合并：默认值 + 文件值（文件值优先）
                    merged = dict(self.DEFAULTS)
                    merged.update({k: v for k, v in raw.items() if k in self.DEFAULTS})
                    self._data = merged
            except Exception:
                # 文件损坏时回退默认值
                self._data = dict(self.DEFAULTS)
        else:
            self._data = dict(self.DEFAULTS)
        return self._data

    def save(self) -> None:
        """写回磁盘（异常时不抛错，避免阻塞关闭流程）。"""
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """设置一个字段并立即写盘（GUI 操作时调用）。"""
        if key in self.DEFAULTS:
            self._data[key] = value
            self.save()

    def update(self, values: Dict[str, Any]) -> None:
        """批量更新并写盘。"""
        changed = False
        for k, v in values.items():
            if k in self.DEFAULTS and self._data.get(k) != v:
                self._data[k] = v
                changed = True
        if changed:
            self.save()

    @property
    def data(self) -> Dict[str, Any]:
        return dict(self._data)
