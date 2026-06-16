import json
import sqlite3
import os
from pathlib import Path
from typing import List, Optional, Dict, Any

from src.crypto_utils import encrypt_aes_gcm, decrypt_aes_gcm, derive_key, get_machine_sid

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "users.db"


class UserDB:
    def __init__(self, db_path: Optional[str] = None, passphrase: str = "default"):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._passphrase = passphrase
        self._key = derive_key(get_machine_sid(), passphrase)
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone TEXT UNIQUE NOT NULL,
                    nickname TEXT,
                    token_cipher TEXT,
                    token_nonce TEXT,
                    token_tag TEXT,
                    refresh_token_cipher TEXT,
                    refresh_token_nonce TEXT,
                    refresh_token_tag TEXT,
                    user_info_cipher TEXT,
                    user_info_nonce TEXT,
                    user_info_tag TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.commit()

    def _encrypt(self, plaintext: str) -> Dict[str, str]:
        c, n, t = encrypt_aes_gcm(plaintext, self._key)
        return {"cipher": c, "nonce": n, "tag": t}

    def _decrypt(self, record: Dict[str, str]) -> str:
        return decrypt_aes_gcm(record["cipher"], record["nonce"], record["tag"], self._key)

    def save_user(self, phone: str, token: str, refresh_token: str = "", user_info: Optional[Dict[str, Any]] = None, nickname: str = "") -> bool:
        t_enc = self._encrypt(token)
        r_enc = self._encrypt(refresh_token) if refresh_token else {"cipher": "", "nonce": "", "tag": ""}
        u_enc = self._encrypt(json.dumps(user_info or {}))
        with sqlite3.connect(str(self.db_path)) as conn:
            conn.execute(
                """
                INSERT INTO users (phone, nickname, token_cipher, token_nonce, token_tag,
                                   refresh_token_cipher, refresh_token_nonce, refresh_token_tag,
                                   user_info_cipher, user_info_nonce, user_info_tag)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(phone) DO UPDATE SET
                    nickname=excluded.nickname,
                    token_cipher=excluded.token_cipher,
                    token_nonce=excluded.token_nonce,
                    token_tag=excluded.token_tag,
                    refresh_token_cipher=excluded.refresh_token_cipher,
                    refresh_token_nonce=excluded.refresh_token_nonce,
                    refresh_token_tag=excluded.refresh_token_tag,
                    user_info_cipher=excluded.user_info_cipher,
                    user_info_nonce=excluded.user_info_nonce,
                    user_info_tag=excluded.user_info_tag,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (
                    phone, nickname,
                    t_enc["cipher"], t_enc["nonce"], t_enc["tag"],
                    r_enc["cipher"], r_enc["nonce"], r_enc["tag"],
                    u_enc["cipher"], u_enc["nonce"], u_enc["tag"],
                ),
            )
            conn.commit()
        return True

    def get_user(self, phone: str) -> Optional[Dict[str, Any]]:
        with sqlite3.connect(str(self.db_path)) as conn:
            row = conn.execute("SELECT * FROM users WHERE phone=?", (phone,)).fetchone()
            if not row:
                return None
            colnames = [d[0] for d in conn.execute("SELECT * FROM users WHERE phone=?", (phone,)).description]
            record = dict(zip(colnames, row))
        try:
            token = self._decrypt({"cipher": record["token_cipher"], "nonce": record["token_nonce"], "tag": record["token_tag"]})
            if record["refresh_token_cipher"]:
                refresh = self._decrypt({"cipher": record["refresh_token_cipher"], "nonce": record["refresh_token_nonce"], "tag": record["refresh_token_tag"]})
            else:
                refresh = ""
            info = json.loads(self._decrypt({"cipher": record["user_info_cipher"], "nonce": record["user_info_nonce"], "tag": record["user_info_tag"]}))
        except Exception:
            return None
        return {
            "phone": record["phone"],
            "nickname": record["nickname"],
            "token": token,
            "refresh_token": refresh,
            "user_info": info,
            "updated_at": record["updated_at"],
        }

    def list_users(self) -> List[Dict[str, str]]:
        with sqlite3.connect(str(self.db_path)) as conn:
            rows = conn.execute("SELECT phone, nickname, updated_at FROM users ORDER BY updated_at DESC").fetchall()
        return [{"phone": r[0], "nickname": r[1] or r[0], "updated_at": r[2]} for r in rows]

    def delete_user(self, phone: str) -> bool:
        with sqlite3.connect(str(self.db_path)) as conn:
            cur = conn.execute("DELETE FROM users WHERE phone=?", (phone,))
            conn.commit()
            return cur.rowcount > 0
