import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

from src.config_manager import ConfigManager


def parse_fiddler_saz_or_json(capture_path: str) -> Dict[str, Any]:
    path = Path(capture_path)
    if not path.exists():
        raise FileNotFoundError(capture_path)
    text = path.read_text(encoding="utf-8", errors="ignore")
    result: Dict[str, Any] = {"headers": {}, "apply_body": {}, "endpoints": {}}

    m = re.search(r"(GET|POST)\s+(/[^\s]+)\s+HTTP", text)
    if m:
        result["endpoints"]["apply"] = m.group(2)

    for line in text.splitlines():
        if ":" in line and not line.strip().startswith("{"):
            parts = line.split(":", 1)
            k = parts[0].strip()
            v = parts[1].strip()
            if k in ("User-Agent", "Accept", "Accept-Language", "Origin", "X-Requested-With",
                     "sec-ch-ua", "sec-ch-ua-mobile", "sec-ch-ua-platform", "deviceType", "versionName", "requestSource"):
                result["headers"][k] = v

    body_match = re.search(r"(\{[\s\S]*?\})\s*HTTP/1\.1\s+200", text)
    if body_match:
        try:
            body = json.loads(body_match.group(1))
            for key in ("planType", "taskType", "optType", "flyType", "spcTop", "spcBottom", "spaces", "uavs", "drivers", "takeoffs", "remarkQjbj", "remarkYjcz"):
                if key in body:
                    result["apply_body"][key] = body[key]
        except Exception:
            pass

    return result


def import_capture(capture_path: str, config_manager: Optional[ConfigManager] = None) -> bool:
    cfg = config_manager or ConfigManager()
    data = parse_fiddler_saz_or_json(capture_path)
    cfg.update_from_capture(data)
    return True
