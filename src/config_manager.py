import json
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "config.json"


class ConfigManager:
    def __init__(self, config_path: Optional[str] = None):
        self.config_path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        self._data: Dict[str, Any] = {}
        self.load()

    def load(self):
        with open(self.config_path, "r", encoding="utf-8") as f:
            self._data = json.load(f)

    def save(self):
        backup = self.config_path.with_suffix(".json.bak")
        if self.config_path.exists():
            shutil.copy2(self.config_path, backup)
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)

    def get(self, key: str, default: Any = None) -> Any:
        keys = key.split(".")
        d = self._data
        for k in keys:
            if isinstance(d, dict) and k in d:
                d = d[k]
            else:
                return default
        return d

    def set(self, key: str, value: Any):
        keys = key.split(".")
        d = self._data
        for k in keys[:-1]:
            if k not in d:
                d[k] = {}
            d = d[k]
        d[keys[-1]] = value

    @property
    def base_url(self) -> str:
        return self._data.get("base_url", "")

    @property
    def endpoints(self) -> Dict[str, str]:
        return self._data.get("endpoints", {})

    @property
    def headers_template(self) -> Dict[str, str]:
        return self._data.get("headers_template", {})

    @property
    def apply_template(self) -> Dict[str, Any]:
        return self._data.get("apply_template", {})

    @property
    def network(self) -> Dict[str, Any]:
        return self._data.get("network", {})

    def update_from_capture(self, capture_data: Dict[str, Any]):
        if "headers" in capture_data:
            self._data["headers_template"].update(capture_data["headers"])
        if "apply_body" in capture_data:
            self._data["apply_template"].update(capture_data["apply_body"])
        if "endpoints" in capture_data:
            self._data["endpoints"].update(capture_data["endpoints"])
        self.save()
