"""
真实验证 DB 中所有用户的登录状态。
判定标准：调用 planInfo/list (query_applies) 能拿到 200 响应即视为登录有效。
这是当前所有业务功能（申报/查询/提交）依赖的核心接口，能 200 即 token + ticket + uniId 全套上下文都正常。
"""
import os
import sys
import json
import traceback
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.config_manager import ConfigManager
from src.network import UoMClient
from src.db import UserDB


def mask(s: str, n: int = 6) -> str:
    if not s:
        return "<空>"
    return s[:n] + "..." + s[-4:] if len(s) > n + 4 else s


def real_check(client: UoMClient, phone: str, token: str, user_info: dict) -> dict:
    """对单一用户做真实业务接口验证（与 GUI 实际功能完全一致的链路）。"""
    out = {"phone": phone, "token": mask(token), "steps": {}}
    client.set_token(token)
    client.set_user_context(
        username=user_info.get("name") or user_info.get("nickname") or phone,
        user_id=user_info.get("userId", ""),
    )

    # 唯一权威判定：planInfo/list (与 GUI 实际启动后跑 100% 相同的请求链路)
    try:
        data = client.query_applies()
        rows = data.get("rows", []) if isinstance(data, dict) else []
        out["steps"]["query_list"] = {
            "ok": data.get("code") == 200,
            "code": data.get("code"),
            "msg": data.get("msg", ""),
            "count": len(rows),
        }
    except Exception as e:
        out["steps"]["query_list"] = {"ok": False, "error": str(e)[:200]}

    return out


def main():
    cfg = ConfigManager()
    db = UserDB()
    users = db.list_users()
    if not users:
        print("DB 中无任何保存用户。")
        return

    print(f"DB 中共 {len(users)} 个用户，下面逐个做真实业务接口验证：\n")
    client = UoMClient(cfg)
    all_ok = True
    for u in users:
        phone = u["phone"]
        rec = db.get_user(phone)
        if not rec:
            print(f"  {u['nickname']} ({phone}): DB 解密失败")
            all_ok = False
            continue
        info = rec.get("user_info") or {}
        r = real_check(client, phone, rec["token"], info)
        q = r["steps"].get("query_list", {})
        logged = bool(q.get("ok"))
        all_ok = all_ok and logged
        status = "[● 已登录]" if logged else "[○ 未登录]"
        print(f"{status} {u['nickname']} ({phone})")
        print(f"    token         : {r['token']}")
        print(f"    planInfo/list : {'OK' if q.get('ok') else 'FAIL'} code={q.get('code')} count={q.get('count')} msg={q.get('msg') or q.get('error','')}")
        print()

    print("=" * 60)
    print(f"最终结论：{'所有用户登录状态真实有效。' if all_ok else '存在登录失效用户，需重新登录。'}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
