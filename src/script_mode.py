import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from src.config_manager import ConfigManager
from src.db import UserDB
from src.network import UoMClient
from src.apply_service import ApplyService
from src.logger import get_logger

logger = get_logger()

SUCCESS_LOG = Path(__file__).resolve().parent.parent / "logs" / "success.log"
ERROR_LOG = Path(__file__).resolve().parent.parent / "logs" / "error.log"


def write_log(path: Path, msg: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now().isoformat()} | {msg}\n")


def run_script(args: argparse.Namespace) -> int:
    cfg = ConfigManager()
    db = UserDB()
    users = db.list_users()
    if not users:
        logger.error("本地无用户，请先使用 GUI 模式登录")
        write_log(ERROR_LOG, "本地无用户")
        return 1

    user_index = args.user_index if args.user_index is not None else 0
    if user_index < 0 or user_index >= len(users):
        logger.error(f"用户索引越界: {user_index}")
        write_log(ERROR_LOG, f"用户索引越界: {user_index}")
        return 1

    phone = users[user_index]["phone"]
    user = db.get_user(phone)
    if not user:
        logger.error(f"无法读取用户数据: {phone}")
        write_log(ERROR_LOG, f"无法读取用户数据: {phone}")
        return 1

    client = UoMClient(cfg)
    client.set_token(user["token"])
    try:
        info = client.get_user_info()
        new_token = client._token or user["token"]
        db.save_user(phone, new_token, user_info=info, nickname=info.get("nickname", ""))
        logger.info(f"Token 刷新成功: {info.get('nickname', phone)}")
    except Exception as e:
        logger.error(f"Token 刷新失败: {e}")
        write_log(ERROR_LOG, f"Token 刷新失败: {e}")
        return 1

    apply_service = ApplyService(client, cfg)

    if args.date:
        date_str = args.date
    else:
        date_str = (datetime.now().date() + timedelta(days=cfg.get("default_date_offset_days", 3))).strftime("%Y-%m-%d")

    begin_time = args.time if args.time else cfg.get("default_time_begin", "08:00")
    end_time = cfg.get("default_time_end", "20:00")

    ok, result = apply_service.submit(info, date_str, begin_time, end_time)
    if ok:
        msg = f"申报成功 user={phone} date={date_str} result={result}"
        logger.info(msg)
        write_log(SUCCESS_LOG, msg)
        return 0
    else:
        msg = f"申报失败 user={phone} date={date_str} reason={result}"
        logger.error(msg)
        write_log(ERROR_LOG, msg)
        return 1


def main():
    parser = argparse.ArgumentParser(description="UoM 一键申报脚本")
    parser.add_argument("--user-index", type=int, default=None, help="用户索引，默认 0")
    parser.add_argument("--date", type=str, default=None, help="预约日期 YYYY-MM-DD")
    parser.add_argument("--time", type=str, default=None, help="开始时间 HH:MM")
    args = parser.parse_args()
    sys.exit(run_script(args))


if __name__ == "__main__":
    main()
