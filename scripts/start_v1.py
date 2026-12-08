"""Start the full-book V1 service independently of a terminal session.

Only local health checks; never submits a chat or starts preprocessing.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
from urllib.error import URLError
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]
RUNTIME=ROOT/'data/runtime/v1'


def request(url):
    try:
        with urlopen(url,timeout=2) as response:return response.read()
    except (URLError,TimeoutError):return None


def api_ready():
    raw=request('http://127.0.0.1:5001/api/model')
    if not raw:return False
    try:
        value=json.loads(raw)
        return value.get('reader_version')=='v1' and value.get('harness')=='reader-tools-v1.2'
    except (ValueError,AttributeError):return False


def main():
    database=ROOT/'data/reader_novel.db'
    if not database.exists():raise RuntimeError('V1完整书库不存在：'+str(database))
    RUNTIME.mkdir(parents=True,exist_ok=True)
    env={**os.environ,'LUMINA_READER_VERSION':'v1','LUMINA_API_PORT':'5001',
        'LUMINA_DB_PATH':str(database),'VITE_API_BASE':'http://127.0.0.1:5001/api'}
    node=shutil.which('node')
    if not node:raise RuntimeError('未找到Node.js')
    services=[('api',5001,[str(ROOT/'.venv/bin/python'),'src/api/app.py'],api_ready),
        ('web',5173,[node,str(ROOT/'node_modules/vite/bin/vite.js'),'--host','127.0.0.1','--port','5173','--strictPort'],
            lambda:request('http://127.0.0.1:5173/') is not None)]
    started=[];state={'reader_version':'v1','database':str(database),'url':'http://127.0.0.1:5173/','services':{}}
    try:
        for name,port,command,ready in services:
            if ready():state['services'][name]={'status':'already_running'};continue
            with socket.socket() as probe:
                probe.settimeout(1)
                if probe.connect_ex(('127.0.0.1',port))==0:raise RuntimeError(f'端口{port}已被其他服务占用')
            log=RUNTIME/(name+'.log')
            with log.open('ab') as output:
                child=subprocess.Popen(command,cwd=ROOT,env=env,stdin=subprocess.DEVNULL,
                    stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
            started.append(child)
            for _ in range(30):
                if ready():break
                if child.poll() is not None:raise RuntimeError(f'{name}启动失败，请查看{log}')
                time.sleep(.2)
            else:raise RuntimeError(f'{name}尚未就绪，请查看{log}')
            state['services'][name]={'pid':child.pid,'log':str(log),'status':'ready'}
    except Exception:
        for child in started:child.terminate()
        raise
    (RUNTIME/'services.json').write_text(json.dumps(state,ensure_ascii=False,indent=2))
    print(json.dumps(state,ensure_ascii=False))


if __name__=='__main__':main()
