"""离线本地账户与实验共享。口令使用独立随机盐和 scrypt，不写日志。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .store import Account, AccountError, AccountStore, Role


class LocalAccountStore(AccountStore):
    def __init__(self, path: Path | str):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS accounts (
                    username TEXT PRIMARY KEY, role TEXT NOT NULL,
                    created_utc TEXT NOT NULL, salt BLOB NOT NULL, password_hash BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS experiment_owners (
                    experiment_id TEXT PRIMARY KEY, username TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS experiment_grants (
                    experiment_id TEXT NOT NULL, username TEXT NOT NULL, raw INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(experiment_id,username));
            ''')

    def connect(self):
        return sqlite3.connect(self.path,timeout=10)

    @staticmethod
    def _hash(password, salt):
        return hashlib.scrypt(password.encode('utf-8'),salt=salt,n=16384,r=8,p=1,dklen=32)

    def _create(self, username, password, role, *, first=False):
        username=username.strip()
        if not username or len(username)>64 or any(c.isspace() for c in username):
            raise AccountError('用户名应为 1 至 64 个非空白字符')
        if not isinstance(password,str) or not 10<=len(password)<=1024:
            raise AccountError('口令长度须为 10 至 1024 个字符')
        salt=secrets.token_bytes(16); digest=self._hash(password,salt)
        created=datetime.now(timezone.utc).isoformat()
        try:
            with self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if first and db.execute("SELECT 1 FROM accounts WHERE role='admin'").fetchone():
                    raise AccountError('管理员已初始化，请登录')
                db.execute('INSERT INTO accounts VALUES (?,?,?,?,?)',(username,role.value,created,salt,digest))
        except sqlite3.IntegrityError:
            raise AccountError('用户名已存在') from None
        return Account(username,role,created)

    def initialize_admin(self, username, password):
        return self._create(username,password,Role.ADMIN,first=True)

    def has_admin(self):
        with self.connect() as db:
            return db.execute("SELECT 1 FROM accounts WHERE role='admin'").fetchone() is not None

    def verify(self, username, password):
        with self.connect() as db:
            row=db.execute('SELECT role,created_utc,salt,password_hash FROM accounts WHERE username=?',(username.strip(),)).fetchone()
        if not isinstance(password,str) or len(password)>1024:
            return None
        salt=row[2] if row else bytes(16)
        digest=self._hash(password,salt)
        if row and hmac.compare_digest(digest,row[3]):
            return Account(username.strip(),Role(row[0]),row[1])
        return None


class AccountService:
    def __init__(self, store: LocalAccountStore):
        self.store=store; self._current=None

    def current_user(self):
        return self._current

    def initialize_admin(self,username,password):
        return self.store.initialize_admin(username,password)

    def login(self,username,password):
        self._current=self.store.verify(username,password)
        return self._current is not None

    def logout(self):
        self._current=None

    def require_user(self):
        if self._current is None:
            raise AccountError('请先在「隐私与账户」创建管理员或登录')
        return self._current

    def require_admin(self):
        user=self.require_user()
        if user.role is not Role.ADMIN:
            raise AccountError('此操作需要管理员权限')
        return user

    def create_member(self,username,password):
        self.require_admin()
        return self.store._create(username,password,Role.MEMBER)

    def register_experiment(self,experiment_id):
        user=self.require_user()
        with self.store.connect() as db:
            db.execute('INSERT INTO experiment_owners VALUES (?,?)',(experiment_id,user.username))

    def can_access(self,experiment_id,*,raw=False):
        user=self._current
        if user is None: return False
        if user.role is Role.ADMIN: return True
        with self.store.connect() as db:
            owner=db.execute('SELECT username FROM experiment_owners WHERE experiment_id=?',(experiment_id,)).fetchone()
            grant=db.execute('SELECT raw FROM experiment_grants WHERE experiment_id=? AND username=?',(experiment_id,user.username)).fetchone()
        return bool((owner and owner[0]==user.username) or (grant and (not raw or grant[0])))

    def require_access(self,experiment_id,*,raw=False):
        if not self.can_access(experiment_id,raw=raw):
            raise AccountError('没有访问此实验的授权')

    def share_experiment(self,experiment_id,username,*,raw=False):
        self.require_admin()
        with self.store.connect() as db:
            if not db.execute('SELECT 1 FROM accounts WHERE username=?',(username,)).fetchone():
                raise AccountError('共享目标账户不存在')
            db.execute('INSERT OR REPLACE INTO experiment_grants VALUES (?,?,?)',(experiment_id,username,int(raw)))

    def revoke_share(self,experiment_id,username):
        self.require_admin()
        with self.store.connect() as db:
            db.execute('DELETE FROM experiment_grants WHERE experiment_id=? AND username=?',(experiment_id,username))
