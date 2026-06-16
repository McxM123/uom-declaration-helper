import time
import json
import base64
from typing import Any, Dict, Optional, Tuple, List
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src.config_manager import ConfigManager


class UoMClient:
    def __init__(self, config: Optional[ConfigManager] = None, verify_ssl: Optional[bool] = None):
        self.cfg = config or ConfigManager()
        self.session = requests.Session()
        if verify_ssl is None:
            verify_ssl = self.cfg.network.get("verify_ssl", False)
        self.session.verify = verify_ssl
        self.session.trust_env = False
        retries = Retry(
            total=self.cfg.network.get("max_retries", 3),
            backoff_factor=self.cfg.network.get("retry_delay", 1.0),
            status_forcelist=[500, 502, 503, 504],
        )
        self.session.mount("https://", HTTPAdapter(max_retries=retries))
        self.session.mount("http://", HTTPAdapter(max_retries=retries))
        self._token: Optional[str] = None
        self._username: Optional[str] = None
        self._user_id: Optional[str] = None
        self._ticket: Optional[str] = None

    def set_user_context(self, username: str = "", user_id: str = ""):
        self._username = username
        self._user_id = user_id

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        h = dict(self.cfg.headers_template)
        if self._token:
            h["Authorization"] = f"Bearer {self._token}"
            h["Cookie"] = f"userName={self._username or ''}; PUB-Token={self._token}"
            if self._user_id:
                h["uniId"] = self._user_id
            if self._username:
                h["pubUserName"] = self._username
            if self._ticket:
                h["ticket"] = self._ticket
        if extra:
            h.update(extra)
        return h

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        url = f"{self.cfg.base_url}{path}"
        timeout = self.cfg.network.get("timeout", 10)
        kwargs.setdefault("timeout", timeout)
        kwargs.setdefault("headers", self._headers())
        resp = self.session.request(method, url, **kwargs)
        resp.raise_for_status()
        return resp

    def _anon_headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        h = {
            "Host": "uom.caac.gov.cn",
            "User-Agent": "Android",
            "requestSource": "Android",
            "versionName": "1.4.3",
            "Accept-Encoding": "gzip",
        }
        if extra:
            h.update(extra)
        return h

    def get_captcha(self) -> Tuple[bytes, str]:
        path = self.cfg.endpoints.get("captcha", "/api/captcha/anon/captchaImage")
        headers = self._anon_headers({
            "Accept": "application/json",
            "Connection": "close",
        })
        resp = self._request("GET", path, headers=headers)
        data = resp.json()
        img_b64 = data.get("img", "")
        uuid_val = data.get("uuid", "")
        if not uuid_val:
            import uuid
            uuid_val = str(uuid.uuid4()).replace("-", "")
        self._last_uuid = uuid_val
        img_bytes = base64.b64decode(img_b64)
        return img_bytes, uuid_val

    def send_sms(self, mobile: str, icode: str, uuid_val: str, scene: str = "1") -> Tuple[bool, str]:
        path = self.cfg.endpoints.get("sms", "/api/home/anon/sendSmsCode")
        payload = {"icode": icode, "mobileNum": mobile, "uuid": uuid_val, "scene": scene}
        body_str = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
        body = body_str.encode("utf-8")
        headers = self._anon_headers({
            "Content-Type": "application/json; charset=utf-8",
            "Connection": "close",
            "Content-Length": str(len(body)),
        })
        try:
            resp = self._request("POST", path, data=body, headers=headers)
            data = resp.json()
            code = data.get("code", -1)
            msg = data.get("msg", "未知响应")
            return code == 0, msg
        except requests.HTTPError as e:
            err_msg = str(e)
            if e.response is not None:
                try:
                    err_data = e.response.json()
                    err_msg = err_data.get("msg", err_msg)
                except Exception:
                    pass
            return False, err_msg

    def login(self, telephone_enc: str, dcode: str) -> Tuple[bool, Dict[str, Any]]:
        path = self.cfg.endpoints.get("login", "/api/home/anon/login")
        payload = {
            "encrypted": "true",
            "loginType": "APP",
            "telephone": telephone_enc,
            "dcode": dcode,
            "tenant": "__default_tenant__",
            "username": "",
        }
        body_str = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
        body = body_str.encode("utf-8")
        headers = self._anon_headers({
            "Content-Type": "application/json; charset=utf-8",
            "Connection": "close",
            "Content-Length": str(len(body)),
        })
        try:
            resp = self._request("POST", path, data=body, headers=headers)
            result = resp.json()
            ok = result.get("code") == 0
            if ok:
                self._token = result.get("token", "")
            return ok, result
        except requests.HTTPError as e:
            err_msg = str(e)
            if e.response is not None:
                try:
                    result = e.response.json()
                    err_msg = result.get("msg", err_msg)
                except Exception:
                    pass
            return False, {"msg": err_msg, "code": -1}

    def get_user_info(self) -> Dict[str, Any]:
        path = self.cfg.endpoints.get("user_info", "/api/persionalInformation/getPersonalInformationDetail")
        body = b"{}"
        headers = self._anon_headers({
            "Content-Type": "application/json; charset=utf-8",
            "Connection": "close",
            "Content-Length": str(len(body)),
        })
        if self._token:
            headers["Authorization"] = self._token
        resp = self._request("POST", path, data=body, headers=headers)
        return resp.json().get("data", {})

    def set_token(self, token: str):
        self._token = token

    def get_ticket(self) -> str:
        path = self.cfg.endpoints.get("ticket", "/api/common/esauth/auth/ticket/YXXT")
        headers = self._anon_headers({
            "Authorization": self._token or "",
            "Connection": "close",
        })
        resp = self._request("GET", path, headers=headers)
        data = resp.json()
        ticket = data.get("data", "")
        if ticket:
            self._ticket = ticket
            self._sso_exchange(ticket)
        return ticket

    def _sso_exchange(self, ticket: str):
        url = f"{self.cfg.base_url}/oapi/pub/api/app/ssoV2"
        body = json.dumps({"userName": self._username or "", "ticket": ticket}, ensure_ascii=False, separators=(',', ':')).encode("utf-8")
        try:
            resp = self.session.post(url, data=body, headers=self._headers({
                "Content-Type": "application/json;charset=UTF-8",
                "uniId": "null",
            }), timeout=10)
            resp.raise_for_status()
            result = resp.json()
            pub_info = result.get("data", {}).get("pubUserInfo", {})
            if pub_info:
                self._numeric_user_id = pub_info.get("userId")
        except Exception:
            pass

    def get_numeric_user_id(self) -> int:
        return getattr(self, '_numeric_user_id', 0) or 0

    def query_applies(self) -> Dict[str, Any]:
        path = self.cfg.endpoints.get("query_list", "/oapi/pub/planInfo/list")
        url = f"{self.cfg.base_url}{path}"
        params = {"pageNum": 1, "pageSize": 100, "planTypes": "11,12,13,21,31"}
        resp = self.session.get(url, params=params, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json()

    def get_driver_list(self) -> List[Dict[str, Any]]:
        path = self.cfg.endpoints.get("driver_list", "/oapi/pub/driverInfo/list")
        url = f"{self.cfg.base_url}{path}"
        params = {"pageNum": 1, "pageSize": 100}
        resp = self.session.get(url, params=params, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json().get("rows", [])

    def get_uav_list(self) -> List[Dict[str, Any]]:
        path = self.cfg.endpoints.get("uav_list", "/oapi/pub/uavInfo/list")
        url = f"{self.cfg.base_url}{path}"
        params = {"pageNum": 1, "pageSize": 100}
        resp = self.session.get(url, params=params, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json().get("rows", [])

    def get_space_list(self) -> List[Dict[str, Any]]:
        path = self.cfg.endpoints.get("space_list", "/oapi/pub/myspace/list")
        url = f"{self.cfg.base_url}{path}"
        resp = self.session.get(url, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        return resp.json().get("rows", [])

    def submit_apply(self, json_str: str) -> Tuple[bool, Any]:
        path = self.cfg.endpoints.get("apply", "/oapi/pub/planInfo")
        url = f"{self.cfg.base_url}{path}"
        hdrs = self._headers()
        hdrs.pop("Content-Type", None)
        print(f"[DEBUG] Submit body length: {len(json_str)}")
        print(f"[DEBUG] Submit body preview: {json_str[:500]}")
        resp = self.session.post(
            url,
            files={"jsonStr": (None, json_str, "application/json")},
            headers=hdrs,
            timeout=15,
        )
        # 完整响应打出来（解决批量 500 时只能看到"保存飞行活动申请失败"的问题）
        print(f"[DEBUG] Submit response: HTTP {resp.status_code}")
        print(f"[DEBUG] Submit response text: {resp.text}")
        resp.raise_for_status()
        result = resp.json()
        return result.get("code") == 200, result

    def cancel_apply(self, plan_id: Any) -> Tuple[bool, Any]:
        """撤回一条审批中的申请（仅审批中可撤回）。"""
        path = self.cfg.endpoints.get("cancel_apply", "/oapi/pub/planInfo/cancelApply")
        url = f"{self.cfg.base_url}{path}/{plan_id}"
        resp = self.session.get(url, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        result = resp.json()
        return result.get("code") == 200, result

    def delete_apply(self, plan_id: Any) -> Tuple[bool, Any]:
        """删除一条已撤回/无效的申请。"""
        path = self.cfg.endpoints.get("delete_apply", "/oapi/pub/planInfo")
        url = f"{self.cfg.base_url}{path}/{plan_id}"
        resp = self.session.delete(url, headers=self._headers(), timeout=10)
        resp.raise_for_status()
        result = resp.json()
        return result.get("code") == 200, result
