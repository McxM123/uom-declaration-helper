import pytest
import tempfile
import os
from src.capture_adapter import parse_fiddler_saz_or_json, import_capture


def test_parse_capture():
    text = """
POST /api/planApply/save HTTP/1.1
User-Agent: Mozilla/5.0
Accept: application/json
Content-Type: application/json

{"planType":"11","taskType":"8","spcTop":120}
HTTP/1.1 200 OK
    """
    fd, path = tempfile.mkstemp(suffix=".txt")
    os.write(fd, text.encode())
    os.close(fd)
    result = parse_fiddler_saz_or_json(path)
    os.unlink(path)
    assert result["endpoints"]["apply"] == "/api/planApply/save"
    assert result["apply_body"]["planType"] == "11"
