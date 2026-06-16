import pytest
import os
import tempfile
from src.db import UserDB


@pytest.fixture
def temp_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    db = UserDB(db_path=path, passphrase="test")
    yield db


def test_save_and_get_user(temp_db: UserDB):
    temp_db.save_user("13800138000", "token123", refresh_token="rt", user_info={"name": "Test"}, nickname="Tester")
    user = temp_db.get_user("13800138000")
    assert user is not None
    assert user["token"] == "token123"
    assert user["user_info"]["name"] == "Test"


def test_list_users(temp_db: UserDB):
    temp_db.save_user("13800138000", "t1", nickname="A")
    temp_db.save_user("13800138001", "t2", nickname="B")
    users = temp_db.list_users()
    assert len(users) == 2


def test_delete_user(temp_db: UserDB):
    temp_db.save_user("13800138000", "t1")
    assert temp_db.delete_user("13800138000")
    assert temp_db.get_user("13800138000") is None
