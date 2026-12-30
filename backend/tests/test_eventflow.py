from datetime import timedelta
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from eventflow.main import app
from eventflow.db import SessionLocal,utcnow
from eventflow.models import Run,Workflow
from eventflow.graph import Graph,template_graph,evaluate_node,StepFailure
from eventflow.engine import claim,process_claim,schedule_due
import pytest

def create(c,graph=None,**kw):
    r=c.post("/api/workflows",json={"name":"Test workflow","graph":graph or template_graph(),**kw})
    assert r.status_code==201,r.text
    return r.json()

def run(c,w,payload=None,key="test"):
    r=c.post(f"/api/workflows/{w['id']}/runs",json={"payload":payload if payload is not None else {"customer":"A","total":150},"idempotency_key":key})
    assert r.status_code==202,r.text
    return r.json()["run"]["id"]

def drain():
    with SessionLocal() as db:
        for _ in range(40):
            item=claim(db)
            if not item:return
            assert process_claim(db,*item)
        pytest.fail("worker failed to drain")

def test_health(client):
    assert client.get("/health").json()["status"]=="healthy"
    assert client.get("/health/db").status_code==200

def test_auth_required(client):
    assert client.get("/api/workflows").status_code==401

def test_register_session_logout(signed):
    assert signed.get("/api/auth/me").json()["role"]=="owner"
    assert signed.post("/api/auth/logout").status_code==200
    assert signed.get("/api/auth/me").status_code==401
    assert signed.post("/api/auth/login",json={"email":"owner@example.com","password":"Example-password-123"}).status_code==200

def test_wrong_password(signed):
    signed.post("/api/auth/logout")
    assert signed.post("/api/auth/login",json={"email":"owner@example.com","password":"wrongpassword"}).status_code==401

def test_csrf(signed):
    assert signed.post("/api/workflows",json={"name":"Blocked","graph":template_graph()},headers={"Origin":"https://evil.invalid"}).status_code==403

def test_workflow_validation():
    g=template_graph();g["edges"][0]["target"]="trigger"
    with pytest.raises(ValidationError):Graph.model_validate(g)

def test_dag_branch_and_snapshot(signed):
    w=create(signed); rid=run(signed,w)
    g=template_graph();g["nodes"][3]["config"]["fields"]["route"]="NEW"
    r=signed.put(f"/api/workflows/{w['id']}",json={"name":"Edited","graph":g,"revision":w["revision"]})
    assert r.status_code==200
    drain()
    d=signed.get(f"/api/runs/{rid}").json()
    assert d["run"]["state"]=="succeeded"
    assert d["run"]["result"]["route"]=="priority"
    assert [s["node_id"] for s in d["steps"]]==["trigger","map","check","priority","finish"]

def test_false_branch(signed):
    w=create(signed);rid=run(signed,w,{"customer":"B","total":10});drain()
    assert signed.get(f"/api/runs/{rid}").json()["run"]["result"]["route"]=="standard"

def test_idempotency(signed):
    w=create(signed);a=run(signed,w);b=run(signed,w)
    assert a==b
    assert signed.post(f"/api/workflows/{w['id']}/runs",json={"payload":{"different":1},"idempotency_key":"test"}).status_code==409

def test_webhook(signed):
    w=create(signed);key=signed.post(f"/api/workflows/{w['id']}/webhook").json()["key"]
    assert signed.post(f"/api/webhooks/{w['id']}",json={"customer":"C","total":10}).status_code==401
    r=signed.post(f"/api/webhooks/{w['id']}",json={"customer":"C","total":10},headers={"X-EventFlow-Key":key,"Idempotency-Key":"external-1"})
    assert r.status_code==202;r2=signed.post(f"/api/webhooks/{w['id']}",json={"customer":"C","total":10},headers={"X-EventFlow-Key":key,"Idempotency-Key":"external-1"})
    assert r2.json()["duplicate"] is True
    assert r2.json()["run_id"]==r.json()["run_id"]
    signed.delete(f"/api/workflows/{w['id']}/webhook")
    assert signed.post(f"/api/webhooks/{w['id']}",json={},headers={"X-EventFlow-Key":key}).status_code==401

def test_cross_workspace_isolation(signed):
    w=create(signed);rid=run(signed,w)
    with TestClient(app,headers={"Origin":"http://testserver"}) as other:
        r=other.post("/api/auth/register",json={"name":"Other","email":"other@example.com","password":"Example-password-123","workspace_name":"Other","slug":"other"})
        assert r.status_code==201
        assert other.get(f"/api/workflows/{w['id']}").status_code==404
        assert other.get(f"/api/runs/{rid}").status_code==404
        assert other.get("/api/workflows").json()==[]
        assert other.get("/api/runs").json()==[]

def test_member_permission(signed):
    w=create(signed)
    invite=signed.post("/api/auth/invites",json={"email":"member@example.com"}).json()["invite_token"]
    with TestClient(app,headers={"Origin":"http://testserver"}) as member:
        assert member.post("/api/auth/accept-invite",json={"token":invite,"name":"Member","password":"Example-password-123"}).status_code==201
        assert member.get(f"/api/workflows/{w['id']}").status_code==200
        assert member.post("/api/workflows",json={"name":"Denied","graph":template_graph()}).status_code==403
        assert member.get("/api/audit").status_code==403
        assert member.post(f"/api/workflows/{w['id']}/runs",json={"payload":{}}).status_code==202

def failure_graph(until=4):
    return {"nodes":[{"id":"t","type":"trigger","name":"Trigger"},{"id":"f","type":"fail","name":"Fault","config":{"until_attempt":until}},{"id":"end","type":"finish","name":"End"}],"edges":[{"source":"t","target":"f"},{"source":"f","target":"end"}]}

def due(rid):
    with SessionLocal() as db:
        x=db.get(Run,rid);x.available_at=utcnow()-timedelta(seconds=1);db.commit()

def test_retry_deadletter_and_manual_retry(signed):
    w=create(signed,failure_graph());rid=run(signed,w)
    drain()
    assert signed.get(f"/api/runs/{rid}").json()["run"]["state"]=="retrying"
    due(rid);drain();due(rid);drain()
    assert signed.get(f"/api/runs/{rid}").json()["run"]["state"]=="dead"
    assert signed.post(f"/api/runs/{rid}/retry").status_code==200
    assert signed.get(f"/api/runs/{rid}").json()["run"]["state"]=="queued"

def test_transient_retry_recovers(signed):
    w=create(signed,failure_graph(2));rid=run(signed,w);drain();due(rid);drain()
    assert signed.get(f"/api/runs/{rid}").json()["run"]["state"]=="succeeded"

def test_lease_recovery_and_fencing(signed):
    w=create(signed);rid=run(signed,w)
    with SessionLocal() as db:
        first=claim(db);assert first[0]==rid
        assert claim(db) is None
        x=db.get(Run,rid);x.lease_expires_at=utcnow()-timedelta(seconds=1);db.commit()
        second=claim(db);assert second[1]!=first[1]
        assert not process_claim(db,*first)
        assert process_claim(db,*second)
    drain()
    assert signed.get(f"/api/runs/{rid}").json()["run"]["state"]=="succeeded"

def test_schedule(signed):
    w=create(signed,schedule_seconds=60)
    with SessionLocal() as db:
        x=db.get(Workflow,w["id"]);x.next_schedule_at=utcnow()-timedelta(seconds=1);db.commit()
        assert schedule_due(db)
        assert not schedule_due(db)
    assert signed.get("/api/runs").json()[0]["trigger"]=="schedule"

def test_cancel(signed):
    w=create(signed);rid=run(signed,w)
    assert signed.post(f"/api/runs/{rid}/cancel").status_code==200;drain()
    assert signed.get(f"/api/runs/{rid}").json()["run"]["state"]=="cancelled"

def test_delay(signed):
    g=failure_graph(2);g["nodes"][1]={"id":"f","type":"delay","name":"Wait","config":{"seconds":10}}
    w=create(signed,g);rid=run(signed,w);drain()
    assert signed.get(f"/api/runs/{rid}").json()["run"]["state"]=="waiting"
    due(rid);drain();assert signed.get(f"/api/runs/{rid}").json()["run"]["state"]=="succeeded"

def test_large_request(signed):
    r=signed.post("/api/workflows",content=b"a"*140000,headers={"Content-Type":"application/json"})
    assert r.status_code==413

def test_stats_and_audit(signed):
    w=create(signed);run(signed,w);drain()
    assert signed.get("/api/stats").json()["states"]["succeeded"]==1
    assert any(a["action"]=="workflow.created" for a in signed.get("/api/audit").json())

def test_revision_conflict(signed):
    w=create(signed)
    assert signed.put(f"/api/workflows/{w['id']}",json={"name":"Edit","graph":template_graph(),"revision":999}).status_code==409

def test_validation_does_not_echo_password(client):
    value="private123"
    r=client.post("/api/auth/register",json={"name":"A","email":"example@example.com","password":value,"workspace_name":"Workspace","slug":"test-ws"})
    assert r.status_code==422
    assert value not in r.text

def test_global_quota_and_idempotency(signed,monkeypatch):
    from eventflow.config import settings
    monkeypatch.setattr(settings(),"global_daily_run_limit",1)
    w=create(signed);first=run(signed,w)
    assert run(signed,w)==first
    with TestClient(app,headers={"Origin":"http://testserver"}) as other:
        r=other.post("/api/auth/register",json={"name":"Other","email":"quota@example.com","password":"Example-password-123","workspace_name":"Other","slug":"quota-other"})
        assert r.status_code==201
        w2=create(other)
        assert other.post(f"/api/workflows/{w2['id']}/runs",json={"payload":{}}).status_code==429

def test_configured_event_size(signed,monkeypatch):
    from eventflow.config import settings
    monkeypatch.setattr(settings(),"max_event_bytes",1024)
    w=create(signed)
    assert signed.post(f"/api/workflows/{w['id']}/runs",json={"payload":{"oversize":"x"*1500}}).status_code==413

def test_retention_only_terminal(signed,monkeypatch):
    from eventflow.config import settings
    from eventflow.engine import maintenance
    from eventflow.models import StepLog
    monkeypatch.setattr(settings(),"run_retention_days",7)
    w=create(signed);done=run(signed,w,key="finished");drain()
    active=run(signed,w,key="queued")
    with SessionLocal() as db:
        db.get(Run,done).finished_at=utcnow()-timedelta(days=8)
        db.get(Run,active).created_at=utcnow()-timedelta(days=8)
        db.commit();maintenance(db)
        assert db.get(Run,done) is None
        assert db.get(Run,active) is not None
        assert db.scalar(select(StepLog.id).where(StepLog.run_id==done)) is None

def test_cloud_origin_and_real_ssl_parameter(monkeypatch):
    from eventflow.config import Settings
    monkeypatch.setenv("RENDER","true")
    monkeypatch.setenv("RENDER_EXTERNAL_URL","https://eventflow-example.onrender.com")
    valid=dict(app_env="cloud",cookie_secure=True,allowed_origins="",
        database_url="postgresql+psycopg://example:dummy@localhost/postgres?sslmode=require")
    assert Settings(**valid).origins==["https://eventflow-example.onrender.com"]
    valid["database_url"]="postgresql+psycopg://example:dummy@localhost/postgres?note=sslmode=require"
    with pytest.raises(ValidationError):Settings(**valid)
