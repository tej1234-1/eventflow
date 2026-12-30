from __future__ import annotations
from datetime import timedelta
import secrets
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Request, Header, Query
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select, func, case
from sqlalchemy.orm import Session
from eventflow.auth import current_user, owner, audit, digest, rate_limit, ip
from eventflow.db import get_db, utcnow
from eventflow.engine import enqueue, lock_workspace
from eventflow.models import User, Workflow, Run, StepLog, Audit
from eventflow.graph import Graph, template_graph
from eventflow.config import settings

router=APIRouter(prefix="/api",tags=["workflows"])

def iso(value): return value.isoformat(timespec="milliseconds")+"Z" if value else None

def wf_json(w):
    return {"id":w.id,"name":w.name,"description":w.description,"graph":w.graph,"revision":w.revision,"active":w.active,
        "webhook_enabled":bool(w.webhook_digest),"schedule_seconds":w.schedule_seconds,"next_schedule_at":iso(w.next_schedule_at),
        "created_at":iso(w.created_at),"updated_at":iso(w.updated_at)}

def run_json(r,detail=False):
    out={"id":r.id,"workflow_id":r.workflow_id,"workflow_name":r.workflow_name,"revision":r.revision,"trigger":r.trigger,
         "state":r.state,"current_node":r.current_node,"attempt":r.attempt,"total_attempts":r.total_attempts,
         "available_at":iso(r.available_at),"created_at":iso(r.created_at),"started_at":iso(r.started_at),"finished_at":iso(r.finished_at),"error":r.error}
    if detail: out.update(payload=r.payload,result=r.result,context=r.context,graph=r.graph_snapshot)
    return out

def log_json(x):
    return {"id":x.id,"sequence":x.sequence,"node_id":x.node_id,"node_name":x.node_name,"state":x.state,"attempt":x.attempt,"message":x.message,"output":x.output,"created_at":iso(x.created_at)}

def get_wf(db,wid,ident,locked=False):
    q=select(Workflow).where(Workflow.id==ident,Workflow.workspace_id==wid)
    if locked:q=q.with_for_update()
    w=db.scalar(q)
    if not w:raise HTTPException(404,"Workflow not found")
    return w

def get_run(db,wid,ident,locked=False):
    q=select(Run).where(Run.id==ident,Run.workspace_id==wid)
    if locked:q=q.with_for_update()
    r=db.scalar(q)
    if not r:raise HTTPException(404,"Run not found")
    return r

class WorkflowInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    name:str=Field(min_length=2,max_length=100)
    description:str=Field(default="",max_length=500)
    graph:Graph
    active:bool=True
    schedule_seconds:int|None=Field(default=None,ge=60,le=86400)

class WorkflowUpdate(WorkflowInput):
    revision:int=Field(ge=1)

class EventInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    payload:dict[str,Any]=Field(default_factory=dict)
    idempotency_key:str|None=Field(default=None,min_length=1,max_length=100)

@router.get("/templates/order")
def template(user:User=Depends(current_user)): return template_graph()

@router.get("/workflows")
def workflows(user:User=Depends(current_user),db:Session=Depends(get_db)):
    return [wf_json(x) for x in db.scalars(select(Workflow).where(Workflow.workspace_id==user.workspace_id).order_by(Workflow.updated_at.desc())).all()]

@router.post("/workflows",status_code=201)
def create(data:WorkflowInput,user:User=Depends(owner),db:Session=Depends(get_db)):
    lock_workspace(db,user.workspace_id)
    if (db.scalar(select(func.count(Workflow.id)).where(Workflow.workspace_id==user.workspace_id)) or 0)>=settings().max_workflows:
        raise HTTPException(429,"Workspace workflow limit reached")
    if not data.name.strip(): raise HTTPException(422,"Name cannot be blank")
    w=Workflow(workspace_id=user.workspace_id,name=data.name.strip(),description=data.description,graph=data.graph.model_dump(),active=data.active,schedule_seconds=data.schedule_seconds,
               next_schedule_at=utcnow()+timedelta(seconds=data.schedule_seconds) if data.active and data.schedule_seconds else None)
    db.add(w);db.flush();audit(db,user,"workflow.created",w.name);db.commit()
    return wf_json(w)

@router.get("/workflows/{ident}")
def get(ident:str,user:User=Depends(current_user),db:Session=Depends(get_db)):
    return wf_json(get_wf(db,user.workspace_id,ident))

@router.put("/workflows/{ident}")
def edit(ident:str,data:WorkflowUpdate,user:User=Depends(owner),db:Session=Depends(get_db)):
    w=get_wf(db,user.workspace_id,ident,True)
    if data.revision!=w.revision: raise HTTPException(409,"Workflow changed. Refresh before saving.")
    if not data.name.strip(): raise HTTPException(422,"Name cannot be blank")
    w.name=data.name.strip();w.description=data.description;w.graph=data.graph.model_dump();w.revision+=1
    if data.schedule_seconds!=w.schedule_seconds or data.active!=w.active:
        w.next_schedule_at=utcnow()+timedelta(seconds=data.schedule_seconds) if data.active and data.schedule_seconds else None
    w.active=data.active;w.schedule_seconds=data.schedule_seconds
    audit(db,user,"workflow.updated",w.name);db.commit();return wf_json(w)

@router.post("/workflows/{ident}/webhook")
def rotate_webhook(ident:str,user:User=Depends(owner),db:Session=Depends(get_db)):
    w=get_wf(db,user.workspace_id,ident,True)
    key=secrets.token_urlsafe(32);w.webhook_digest=digest(key)
    audit(db,user,"webhook.key_rotated",w.name);db.commit()
    return {"key":key,"path":f"/api/webhooks/{w.id}"}

@router.delete("/workflows/{ident}/webhook")
def disable_webhook(ident:str,user:User=Depends(owner),db:Session=Depends(get_db)):
    w=get_wf(db,user.workspace_id,ident,True);w.webhook_digest=None
    audit(db,user,"webhook.disabled",w.name);db.commit()
    return {"ok":True}

@router.post("/workflows/{ident}/runs",status_code=202)
def start(ident:str,data:EventInput,user:User=Depends(current_user),db:Session=Depends(get_db)):
    w=get_wf(db,user.workspace_id,ident)
    r,reused=enqueue(db,w,data.payload,"manual",data.idempotency_key or secrets.token_hex(16))
    if not reused:audit(db,user,"run.enqueued",w.name)
    db.commit();return {"run":run_json(r),"duplicate":reused}

@router.post("/webhooks/{ident}",status_code=202)
def webhook(ident:str,payload:dict[str,Any],request:Request,key:str|None=Header(default=None,alias="X-EventFlow-Key"),
            idem:str|None=Header(default=None,alias="Idempotency-Key"),db:Session=Depends(get_db)):
    rate_limit("webhook-ip:"+ip(request),120,60)
    if not key or len(key)>256: raise HTTPException(401,"Invalid webhook key")
    w=db.get(Workflow,ident)
    if not w or not w.webhook_digest or not secrets.compare_digest(w.webhook_digest,digest(key)):
        raise HTTPException(401,"Invalid webhook key")
    rate_limit("webhook-workflow:"+w.id,60,60)
    if idem is not None and not 1<=len(idem)<=100:raise HTTPException(422,"Invalid idempotency key")
    r,reused=enqueue(db,w,payload,"webhook",idem or secrets.token_hex(16))
    db.commit();return {"run_id":r.id,"state":r.state,"duplicate":reused}

@router.get("/runs")
def runs(state:str|None=None,limit:int=Query(default=50,ge=1,le=100),offset:int=Query(default=0,ge=0),user:User=Depends(current_user),db:Session=Depends(get_db)):
    q=select(Run).where(Run.workspace_id==user.workspace_id)
    if state: q=q.where(Run.state==state)
    return [run_json(r) for r in db.scalars(q.order_by(Run.created_at.desc()).offset(offset).limit(limit)).all()]

@router.get("/runs/{ident}")
def detail(ident:str,user:User=Depends(current_user),db:Session=Depends(get_db)):
    r=get_run(db,user.workspace_id,ident)
    logs=db.scalars(select(StepLog).where(StepLog.run_id==r.id).order_by(StepLog.sequence)).all()
    return {"run":run_json(r,True),"steps":[log_json(x) for x in logs]}

@router.post("/runs/{ident}/retry")
def retry(ident:str,user:User=Depends(owner),db:Session=Depends(get_db)):
    r=get_run(db,user.workspace_id,ident,True)
    if r.state!="dead":raise HTTPException(409,"Only dead-letter runs can be retried")
    if r.total_attempts>=100:raise HTTPException(429,"Run retry limit reached")
    r.state="queued";r.attempt=0;r.available_at=utcnow();r.finished_at=None;r.error=None
    audit(db,user,"run.retried",r.workflow_name);db.commit();return run_json(r)

@router.post("/runs/{ident}/cancel")
def cancel(ident:str,user:User=Depends(owner),db:Session=Depends(get_db)):
    r=get_run(db,user.workspace_id,ident,True)
    if r.state not in {"queued","waiting","retrying","running"}:raise HTTPException(409,"Run already finished")
    r.state="cancelled";r.finished_at=utcnow();r.lease_token=None;r.lease_expires_at=None
    audit(db,user,"run.cancelled",r.workflow_name);db.commit();return run_json(r)

@router.get("/stats")
def stats(user:User=Depends(current_user),db:Session=Depends(get_db)):
    wid=user.workspace_id;now=utcnow()
    counts={state:count for state,count in db.execute(select(Run.state,func.count(Run.id)).where(Run.workspace_id==wid).group_by(Run.state))}
    day=now.replace(hour=0,minute=0,second=0,microsecond=0)
    daily=db.scalar(select(func.count(Run.id)).where(Run.workspace_id==wid,Run.created_at>=day)) or 0
    wfs=db.scalar(select(func.count(Workflow.id)).where(Workflow.workspace_id==wid)) or 0
    active=db.scalar(select(func.count(Workflow.id)).where(Workflow.workspace_id==wid,Workflow.active.is_(True))) or 0
    # Project UTC timestamp and status only; never read large stored run payloads for charts.
    recent=db.execute(select(Run.created_at, Run.state).where(
        Run.workspace_id==wid,Run.created_at>=day-timedelta(days=6))).all()
    activity=[]
    for i in range(6,-1,-1):
        d=(day-timedelta(days=i)).date()
        subset=[r for r in recent if r.created_at.date()==d]
        activity.append({"day":d.isoformat(),"succeeded":sum(r.state=="succeeded" for r in subset),"failed":sum(r.state=="dead" for r in subset),"total":len(subset)})
    return {"workflows":wfs,"active_workflows":active,"states":counts,"today_runs":daily,
            "daily_limit":settings().daily_run_limit,"activity":activity,
            "run_retention_days":settings().run_retention_days,
            "max_event_bytes":settings().max_event_bytes}

@router.get("/audit")
def audit_logs(user:User=Depends(owner),db:Session=Depends(get_db)):
    return [{"id":x.id,"actor":x.actor,"action":x.action,"resource":x.resource,"created_at":iso(x.created_at)}
      for x in db.scalars(select(Audit).where(Audit.workspace_id==user.workspace_id).order_by(Audit.created_at.desc()).limit(100)).all()]
