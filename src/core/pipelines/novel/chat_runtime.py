"""Document-isolated async chat jobs, answer cache, checkpoints and feedback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3
from threading import Lock
from uuid import uuid4
from .configured_client import ACTIVE_CLIENT,run_with_client

from .model_client import model_identity
from .reader_harness import Harness, Limits, write_json
from .reader_workflows import VERSION, WorkflowStore, digest
from .usage import cached_result
from .spending import Spending

import os
POOL = ThreadPoolExecutor(max_workers=max(1,min(2,int(os.getenv('LUMINA_CHAT_WORKERS','1')))))
LOCK = Lock()
JOBS = {}
REVISIONS = {}


def directory(database):
    path = Path(database).resolve()
    return path.parent / "reader_harness" / digest(str(path))[:16]


def revision(database):
    path = Path(database).resolve()
    files = [path,Path(str(path)+"-wal")]
    stamp = tuple((str(file),file.stat().st_mtime_ns,file.stat().st_size) for file in files if file.exists())
    with LOCK:
        previous = REVISIONS.get(str(path))
    if previous and previous[0]==stamp:
        return previous[1]
    value = hashlib.sha256()
    with closing(sqlite3.connect(path)) as conn:
        for row in conn.execute("SELECT chapter_index,title,content,summary,key_events FROM chapters ORDER BY chapter_index"):
            value.update(json.dumps(row,ensure_ascii=False).encode())
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='chapter_people'").fetchone():
            for row in conn.execute("SELECT chapter_index,name,aliases,role FROM chapter_people ORDER BY chapter_index,name"):
                value.update(json.dumps(row,ensure_ascii=False).encode())
    result = value.hexdigest()
    with LOCK:
        REVISIONS[str(path)] = stamp,result
    return result


def start(database,endpoint,question,history=None,chapter=None,scope=None):
    history = [{"role":row["role"],"content":row["content"][:1500]} for row in (history or [])[-4:]]
    book_revision = revision(database)
    key = digest([VERSION,model_identity(),str(Path(database).resolve()),book_revision,question,history,chapter,scope])[:32]
    target = directory(database)
    target.mkdir(parents=True,exist_ok=True)
    path = target/(key+".json")
    if path.exists():
        result = json.loads(path.read_text())
        meta=result.get("harness",{})
        recipe=meta.get("workflow_id") or (meta.get("learned_workflow") or {}).get("id")
        disabled={row["id"] for row in WorkflowStore(target,[VERSION,*model_identity()]).list() if row["status"]=="disabled"}
        if meta.get("outcome")=="answered" and recipe not in disabled:
            return cached_result(result)
    with LOCK:
        if len(JOBS)>200:
            for stored in list(JOBS):
                if JOBS[stored].get('status')!='running':JOBS.pop(stored)
                if len(JOBS)<=200:break
        previous = JOBS.get((str(target),key))
        if previous and previous["status"]=="running":
            return dict(previous)
        if os.getenv('LUMINA_PUBLIC_SERVICE')=='1':
            from .spending import root_for
            tenant=str(root_for(database))+'/'
            running=[where for (where,_),value in JOBS.items() if value.get('status')=='running']
            if any(where.startswith(tenant) for where in running):raise RuntimeError('你已有一个问答正在处理，请等待完成。')
            if len(running)>=16:raise RuntimeError('服务繁忙，请稍后重试。')
        JOBS[(str(target),key)]={"job_id":key,"status":"running","phase":"planning","checked":0,"total":0}
        POOL.submit(run_with_client,ACTIVE_CLIENT.get(),work,key,database,endpoint,book_revision,question,history,chapter,scope)
        return dict(JOBS[(str(target),key)])


def work(key,database,endpoint,book_revision,question,history,chapter,scope):
    target = directory(database)
    def progress(**changes):
        with LOCK:
            JOBS[(str(target),key)].update(changes)
    harness = None
    accounting = None
    run_id = uuid4().hex
    run_status = "running"
    def capture_usage():
        if accounting is None or harness is None:
            return
        try:
            # A resumed checkpoint is already historical spend; only this
            # attempt's newly incurred calls are added to the lifetime ledger.
            accounting.update(run_id, database, key, harness.meter.summary(include_carried=False), run_status)
            progress(usage=harness.meter.summary())
        except (OSError, sqlite3.Error):
            logging.exception("Could not persist Reader usage snapshot")
    try:
        accounting = Spending(database)
        accounting.import_history()
        with closing(sqlite3.connect(database,timeout=30)) as conn:
            conn.row_factory=sqlite3.Row
            harness=Harness(conn,endpoint,target,book_revision,question,history,chapter,scope,
                            on_progress=progress,checkpoint=target/(key+".checkpoint.json"))
            harness.meter.on_change = capture_usage
            capture_usage()
            result=harness.run()
        run_status = "completed"
        capture_usage()
        result.update(job_id=key,status="completed")
        write_json(target/(key+".json"),result)
        with LOCK:
            JOBS[(str(target),key)]=result
        if result["harness"]["outcome"] in {"answered","clarification","partial"}:
            (target/(key+".checkpoint.json")).unlink(missing_ok=True)
    except Exception as error:
        run_status = "failed"
        capture_usage()
        logging.exception("Reader harness job failed")
        progress(status="failed",error=f"{type(error).__name__}: {error}",
                 user_message="本次处理未完成，已保存执行进度和证据，可重试继续。",
                 usage=harness.meter.summary() if harness else None)
    finally:
        if harness:
            harness.meter.on_change = None


def status(key,database):
    if not re.fullmatch(r"[0-9a-f]{32}",key):
        return None
    target=directory(database)
    with LOCK:
        result=JOBS.get((str(target),key))
        if result:
            return dict(result)
    path=target/(key+".json")
    return json.loads(path.read_text()) if path.exists() else None


def feedback(key,database,helpful):
    result=status(key,database)
    if not result or result.get("status")!="completed":
        raise ValueError("没有可反馈的已完成回答")
    metadata=result.get("harness",{})
    learned=metadata.get("learned_workflow") or {}
    recipe=metadata.get("workflow_id") or learned.get("id")
    if recipe:
        store=WorkflowStore(directory(database),[VERSION,*model_identity()])
        store.feedback(recipe,helpful)
    write_json(directory(database)/(key+".feedback.json"),{"job_id":key,"helpful":helpful,"workflow_id":recipe})
    if not helpful:
        WorkflowStore(directory(database),[VERSION,*model_identity()]).forget_tools(result.get("_extraction_cache_keys",[]))
        (directory(database)/(key+".json")).unlink(missing_ok=True)
        (directory(database)/(key+".checkpoint.json")).unlink(missing_ok=True)
        with LOCK:
            JOBS.pop((str(directory(database)),key),None)
    return {"saved":True,"workflow_id":recipe,"workflow_status":"active" if helpful and recipe else "disabled" if recipe else None}
