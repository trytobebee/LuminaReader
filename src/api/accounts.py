"""Email-verified identities, opaque sessions and encrypted BYOK profiles."""
from contextlib import closing
from dataclasses import asdict
from email.message import EmailMessage
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
from uuid import uuid4

from cryptography.fernet import Fernet
from werkzeug.security import generate_password_hash,check_password_hash
from src.core.pipelines.novel.configured_client import ClientSettings,validate_base


def digest(value):return hashlib.sha256(value.encode()).hexdigest()


def email_address(value):
    if not isinstance(value,str) or len(value)>254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',value):raise ValueError('请输入有效邮箱。')
    return value.strip().casefold()


def password_hash(value):
    if not isinstance(value,str) or not 12<=len(value)<=128:raise ValueError('密码需为12至128个字符。')
    return generate_password_hash(value,method='scrypt')


class Mailer:
    def __init__(self,origin):self.origin=origin.rstrip('/')
    @property
    def ready(self):return bool(os.getenv('LUMINA_SMTP_HOST') and os.getenv('LUMINA_SMTP_FROM') and self.origin.startswith('https://') and (not os.getenv('LUMINA_SMTP_USERNAME') or os.getenv('LUMINA_SMTP_PASSWORD')))
    def send(self,email,token,kind):
        if not self.ready:raise OSError('邮件服务尚未配置。')
        message=EmailMessage();message['From']=os.environ['LUMINA_SMTP_FROM'];message['To']=email
        message['Subject']='LuminaReader · '+('验证邮箱' if kind=='verify' else '重置密码')
        message.set_content(f"请仅在你本人发起操作时打开以下链接（1小时内有效）：\n{self.origin}/#{kind}={token}\n如果不是你本人操作，请忽略此邮件。")
        host=os.environ['LUMINA_SMTP_HOST'];port=int(os.getenv('LUMINA_SMTP_PORT','465'))
        context=ssl.create_default_context()
        factory=smtplib.SMTP_SSL if port==465 else smtplib.SMTP
        with factory(host,port,timeout=15,**({'context':context} if port==465 else {})) as server:
            if port!=465:server.starttls(context=context)
            if os.getenv('LUMINA_SMTP_USERNAME'):server.login(os.environ['LUMINA_SMTP_USERNAME'],os.getenv('LUMINA_SMTP_PASSWORD',''))
            server.send_message(message)


class Accounts:
    def __init__(self,root,secret,encryption_key,origin):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.path=self.root/'accounts.sqlite3';self.secret=secret.encode();self.cipher=Fernet(encryption_key.encode())
        self.origin=origin.rstrip('/');self.mailer=Mailer(origin)
        with closing(self.connect()) as conn:
            conn.executescript('''PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,password TEXT NOT NULL,verified INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY,user TEXT NOT NULL,kind TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY,user TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS profiles(user TEXT PRIMARY KEY,public TEXT NOT NULL,secret BLOB NOT NULL,revision TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS workspaces(user TEXT PRIMARY KEY,payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS rate_limits(key TEXT PRIMARY KEY,count INTEGER NOT NULL,expires REAL NOT NULL);''')
        os.chmod(self.path,0o600)
        self.dummy_hash=generate_password_hash(secrets.token_urlsafe(32),method='scrypt')

    def connect(self):
        conn=sqlite3.connect(self.path,timeout=10);conn.row_factory=sqlite3.Row;return conn

    def limit(self,category,identity,count=10,seconds=900):
        identity=hmac.new(self.secret,(category+identity).encode(),hashlib.sha256).hexdigest();now=time.time()
        with closing(self.connect()) as conn:
            conn.execute('BEGIN IMMEDIATE')
            row=conn.execute('SELECT * FROM rate_limits WHERE key=?',(identity,)).fetchone()
            if row and row['expires']>now and row['count']>=count:conn.rollback();raise OverflowError('操作过于频繁，请稍后重试。')
            value=row['count']+1 if row and row['expires']>now else 1
            expiry=row['expires'] if row and row['expires']>now else now+seconds
            conn.execute('INSERT OR REPLACE INTO rate_limits VALUES (?,?,?)',(identity,value,expiry))
            conn.execute('DELETE FROM rate_limits WHERE expires<?',(now,));conn.commit()

    def register(self,email,password):
        email=email_address(email);hashed=password_hash(password)
        with closing(self.connect()) as conn:
            conn.execute('INSERT OR IGNORE INTO users VALUES (?,?,?,0)',(uuid4().hex,email,hashed));conn.commit()
        self.send_token(email,'verify')

    def send_token(self,email,kind):
        email=email_address(email)
        with closing(self.connect()) as conn:
            user=conn.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
            if not user or (kind=='verify' and user['verified']):return
            token=secrets.token_urlsafe(32)
            conn.execute('DELETE FROM tokens WHERE user=? AND kind=?',(user['id'],kind))
            conn.execute('INSERT INTO tokens VALUES (?,?,?,?)',(digest(token),user['id'],kind,time.time()+3600));conn.commit()
        self.mailer.send(email,token,kind)

    def consume(self,token,kind,password=None):
        if not isinstance(token,str) or not 20<=len(token)<=100:raise ValueError('链接无效或已过期。')
        hashed=password_hash(password) if kind=='reset' else None
        with closing(self.connect()) as conn:
            conn.execute('BEGIN IMMEDIATE')
            row=conn.execute('SELECT * FROM tokens WHERE hash=? AND kind=? AND expires>?',(digest(token),kind,time.time())).fetchone()
            if not row:conn.rollback();raise ValueError('链接无效或已过期。')
            conn.execute('DELETE FROM tokens WHERE user=? AND kind=?',(row['user'],kind))
            if kind=='verify':conn.execute('UPDATE users SET verified=1 WHERE id=?',(row['user'],))
            else:
                conn.execute('UPDATE users SET password=? WHERE id=?',(hashed,row['user']))
                conn.execute('DELETE FROM sessions WHERE user=?',(row['user'],))
            conn.commit()

    def login(self,email,password):
        email=email_address(email)
        if not isinstance(password,str) or len(password)>128:raise ValueError('邮箱或密码错误。')
        with closing(self.connect()) as conn:
            row=conn.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
            valid=check_password_hash(row['password'] if row else self.dummy_hash,password)
            if not row or not valid:raise ValueError('邮箱或密码错误。')
            if not row['verified']:raise ValueError('请先通过邮件验证邮箱。')
            token=secrets.token_urlsafe(32)
            conn.execute('DELETE FROM sessions WHERE expires<?',(time.time(),))
            conn.execute('INSERT INTO sessions VALUES (?,?,?)',(digest(token),row['id'],time.time()+7*86400));conn.commit()
        return token

    def session(self,token):
        if not token or len(token)>100:return None
        with closing(self.connect()) as conn:
            row=conn.execute('SELECT users.id,users.email FROM sessions JOIN users ON users.id=sessions.user WHERE sessions.hash=? AND expires>? AND verified=1',
                (digest(token),time.time())).fetchone()
        return dict(row) if row else None

    def logout(self,token):
        with closing(self.connect()) as conn:conn.execute('DELETE FROM sessions WHERE hash=?',(digest(token),));conn.commit()

    def csrf(self,token):return hmac.new(self.secret,('csrf:'+token).encode(),hashlib.sha256).hexdigest()

    def default_database(self,user):
        root=self.root/'tenants'/user;root.mkdir(parents=True,exist_ok=True,mode=0o700)
        return str(root/'private-default.db') # deliberately absent; no public default novel

    def profile(self,user,secret=False):
        with closing(self.connect()) as conn:row=conn.execute('SELECT * FROM profiles WHERE user=?',(user,)).fetchone()
        if not row:return None
        public=json.loads(row['public'])
        if secret:return ClientSettings(**public,api_key=self.cipher.decrypt(row['secret']).decode(),revision=row['revision'])
        return {**public,'configured':True,'revision':row['revision'],'has_key':True}

    def save_profile(self,user,payload):
        provider=payload.get('provider');protocol=payload.get('protocol','chat_completions')
        if provider not in {'openai','qwen','deepseek','compatible'} or protocol not in {'responses','chat_completions'}:raise ValueError('不支持该模型接口类型。')
        base=validate_base(str(payload.get('base_url','')))
        model=payload.get('model','');reasoning=payload.get('reasoning','')
        if not isinstance(model,str) or not re.fullmatch(r'[\w./:@+-]{1,120}',model):raise ValueError('请填写有效的模型名称。')
        if reasoning not in {'','low','medium','high','xhigh','max'}:raise ValueError('推理设置无效。')
        pricing=payload.get('pricing')
        if pricing:
            if not isinstance(pricing,dict) or set(pricing)!={'input','output','cached','cache_write'} or any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=10000 for v in pricing.values()):raise ValueError('单价需为有效的美元/百万token数值。')
        else:pricing=None
        api_key=payload.get('api_key','')
        with closing(self.connect()) as conn:
            old=conn.execute('SELECT secret,public FROM profiles WHERE user=?',(user,)).fetchone()
            if api_key:
                if not isinstance(api_key,str) or not 8<=len(api_key)<=1024 or any(c in api_key for c in '\r\n'):raise ValueError('API Key格式无效。')
                encrypted=self.cipher.encrypt(api_key.encode())
            elif old:
                previous=json.loads(old['public'])
                if previous['provider']!=provider or previous['base_url']!=base:raise ValueError('切换服务商或API地址时，请重新填写对应的API Key。')
                encrypted=old['secret']
            else:raise ValueError('请填写你自己的API Key。')
            public={'provider':provider,'model':model,'base_url':base,'protocol':protocol,'reasoning':reasoning,'pricing':pricing}
            conn.execute('INSERT OR REPLACE INTO profiles VALUES (?,?,?,?)',(user,json.dumps(public),encrypted,uuid4().hex));conn.commit()

    def delete_profile(self,user):
        with closing(self.connect()) as conn:conn.execute('DELETE FROM profiles WHERE user=?',(user,));conn.commit()

    def workspace(self,user,payload=None):
        with closing(self.connect()) as conn:
            if payload is None:
                row=conn.execute('SELECT payload FROM workspaces WHERE user=?',(user,)).fetchone()
                return json.loads(row[0]) if row else None
            text=json.dumps(payload,ensure_ascii=False)
            if not isinstance(payload,dict) or len(text.encode())>4*1024*1024:raise ValueError('讨论记录超过保存上限。')
            conn.execute('INSERT OR REPLACE INTO workspaces VALUES (?,?)',(user,text));conn.commit()
