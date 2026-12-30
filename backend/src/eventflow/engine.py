"""Database-backed workflow execution. Claims and checkpoints are transactional."""
from __future__ import annotations
from datetime import timedelta
import hashlib
import json
import logging
import secrets
import threading
from sqlalchemy import select, update, or_, and_, func, delete, text
from sqlalchemy.orm import Session
from fastapi import HTTPException
from eventflow.config import settings
from eventflow.db import SessionLocal, utcnow
from eventflow.models import Workspace, Workflow, Run, StepLog, RateLimit, SessionToken, Invite, Audit
from eventflow.graph import evaluate_node, StepFailure

logger=logging.getLogger(__name__)
MAX_ATTEMPTS=3

def lock_workspace(db:Session, wid:str):
    row=db.scalar(select(Workspace).where(Workspace.id==wid).with_for_update())
    if not row: raise HTTPException(404,"Workspace not found")
    return row

def enqueue(db:Session, workflow:Workflow, payload:dict, trigger:str, key:str):
    if not workflow.active: raise HTTPException(409,"Workflow is inactive")
    try:
        size=len(json.dumps(payload,allow_nan=False).encode())
    except (ValueError,TypeError,RecursionError):
        raise HTTPException(422,"Event payload is not valid finite JSON") from None
    cfg=settings()
    if size>cfg.max_event_bytes: raise HTTPException(413,"Event payload exceeds configured size limit")
    # Consistent lock order: deployment-wide quota lock, then workspace.
    if cfg.global_daily_run_limit and db.bind.dialect.name=="postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(714832)"))
    lock_workspace(db,workflow.workspace_id)
    existing=db.scalar(select(Run).where(Run.workflow_id==workflow.id,Run.idempotency_key==key))
    if existing:
        if existing.payload != payload: raise HTTPException(409,"Idempotency key used with different payload")
        return existing,True
    day=utcnow().replace(hour=0,minute=0,second=0,microsecond=0)
    used=db.scalar(select(func.count(Run.id)).where(Run.workspace_id==workflow.workspace_id,Run.created_at>=day)) or 0
    if used>=cfg.daily_run_limit: raise HTTPException(429,"Daily workspace run quota reached")
    if cfg.global_daily_run_limit:
        global_used=db.scalar(select(func.count(Run.id)).where(Run.created_at>=day)) or 0
        if global_used>=cfg.global_daily_run_limit: raise HTTPException(429,"Demo daily event capacity reached")
    trigger_id=next(n["id"] for n in workflow.graph["nodes"] if n["type"]=="trigger")
    run=Run(workspace_id=workflow.workspace_id,workflow_id=workflow.id,workflow_name=workflow.name,revision=workflow.revision,
        graph_snapshot=workflow.graph,trigger=trigger,idempotency_key=key,payload=payload,context=payload,current_node=trigger_id)
    db.add(run);db.flush()
    return run,False

def claimable(now):
    return or_(
        and_(Run.state.in_(["queued","retrying","waiting"]),Run.available_at<=now),
        and_(Run.state=="running",Run.lease_expires_at<=now),
    )

def claim(db:Session):
    now=utcnow(); predicate=claimable(now)
    candidate=db.scalar(select(Run.id).where(predicate).order_by(Run.available_at,Run.created_at).limit(1).with_for_update(skip_locked=True))
    if not candidate:
        db.rollback();return None
    token=secrets.token_hex(24)
    updated=db.execute(update(Run).where(Run.id==candidate,predicate).values(
        state="running",lease_token=token,lease_expires_at=now+timedelta(seconds=settings().lease_seconds),
        started_at=func.coalesce(Run.started_at,now)))
    if updated.rowcount!=1:
        db.rollback();return None
    db.commit()
    return candidate,token

def process_claim(db:Session, rid:str, token:str):
    now=utcnow()
    run=db.scalar(select(Run).where(Run.id==rid).with_for_update())
    if not run or run.state!="running" or run.lease_token!=token or run.lease_expires_at<=now:
        db.rollback();return False
    node=next(n for n in run.graph_snapshot["nodes"] if n["id"]==run.current_node)
    run.attempt+=1; run.total_attempts+=1
    log=StepLog(run_id=run.id,sequence=run.total_attempts,node_id=node["id"],node_name=node["name"],state="succeeded",attempt=run.attempt)
    try:
        output,branch,delay,message=evaluate_node(node,run.context,run.attempt)
        log.message=message;log.output=output;run.context=output;run.error=None
        if branch=="finish":
            run.state="succeeded";run.result=output;run.finished_at=now;run.current_node=None
        else:
            target=next(e["target"] for e in run.graph_snapshot["edges"] if e["source"]==node["id"] and e["branch"]==branch)
            run.current_node=target
            run.state="waiting" if delay else "queued"
            run.available_at=now+timedelta(seconds=delay)
        run.attempt=0
    except StepFailure as exc:
        run.error=str(exc);log.message=str(exc);log.state="retrying"
        if run.attempt>=MAX_ATTEMPTS:
            run.state="dead";run.finished_at=now;log.state="failed"
        else:
            run.state="retrying";run.available_at=now+timedelta(seconds=2**run.attempt)
    except Exception:
        logger.exception("Unexpected error evaluating workflow step")
        run.error="Internal workflow evaluation error";log.message=run.error;log.state="failed"
        run.state="dead";run.finished_at=now
    run.lease_token=None;run.lease_expires_at=None
    db.add(log);db.commit();return True

def schedule_due(db:Session):
    now=utcnow()
    wf=db.scalar(select(Workflow).where(Workflow.active.is_(True),Workflow.schedule_seconds.is_not(None),
        Workflow.next_schedule_at<=now).order_by(Workflow.next_schedule_at).limit(1).with_for_update(skip_locked=True))
    if not wf:
        db.rollback();return False
    due=wf.next_schedule_at
    # Coalesce missed ticks; never replay a backlog after a service outage.
    wf.next_schedule_at=now+timedelta(seconds=wf.schedule_seconds)
    try:
        enqueue(db,wf,{"scheduled_for":due.isoformat()+"Z"},"schedule","schedule:"+due.isoformat())
    except HTTPException as exc:
        if exc.status_code!=429: raise
    db.commit();return True

def maintenance(db:Session):
    now=utcnow()
    db.execute(delete(RateLimit).where(RateLimit.window<int(now.timestamp())-86400*2))
    db.execute(delete(SessionToken).where(SessionToken.expires_at<=now))
    db.execute(delete(Invite).where(Invite.expires_at<=now))
    if settings().run_retention_days:
        cutoff=now-timedelta(days=settings().run_retention_days)
        # Retain all active runs; terminal history is best-effort pruned for the demo.
        db.execute(delete(Run).where(Run.state.in_(["succeeded","dead","cancelled"]),
                                    Run.finished_at<cutoff))
        db.execute(delete(Audit).where(Audit.created_at<cutoff))
    db.commit()

def worker(stop:threading.Event):
    cycles=0
    while not stop.is_set():
        try:
            with SessionLocal() as db:
                schedule_due(db)
                item=claim(db)
                if item:
                    process_claim(db,*item)
                cycles+=1
                if cycles%600==0: maintenance(db)
            if not item: stop.wait(settings().worker_poll_seconds)
        except Exception:
            logger.exception("Worker iteration failed; will retry")
            stop.wait(2)

def main():
    from eventflow.db import init_db
    init_db()
    stop=threading.Event()
    try: worker(stop)
    except KeyboardInterrupt: stop.set()
if __name__=="__main__": main()
