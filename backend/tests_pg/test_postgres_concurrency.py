"""Opt-in PostgreSQL integration test; intended for the disposable CI service."""
import os
from concurrent.futures import ThreadPoolExecutor
import pytest
from sqlalchemy import make_url, text, select, inspect

url=os.getenv("EVENTFLOW_TEST_POSTGRES_URL")
if not url:
    pytest.skip("Dedicated CI PostgreSQL database not configured",allow_module_level=True)
parsed=make_url(url)
if parsed.host not in {"127.0.0.1","localhost"} or parsed.database!="eventflow_test" or parsed.username!="eventflow_test":
    raise RuntimeError("Refusing to use anything except disposable local eventflow_test database")
os.environ.update(APP_ENV="test",DATABASE_URL=url,WORKER_ENABLED="false",GLOBAL_DAILY_RUN_LIMIT="20",DAILY_RUN_LIMIT="20")

from eventflow.db import Base,engine
from eventflow.models import Workspace,Workflow,Run,StepLog
from eventflow.engine import enqueue,claim,process_claim
from eventflow.graph import template_graph
from sqlalchemy.orm import sessionmaker

mapped=engine.execution_options(schema_translate_map={None:"eventflow"})
Sessions=sessionmaker(bind=mapped,expire_on_commit=False,autoflush=False)

@pytest.fixture
def workflow_id():
    with engine.begin() as c:
        c.execute(text("CREATE SCHEMA IF NOT EXISTS eventflow"))
    Base.metadata.create_all(mapped)
    assert "workflows" in inspect(engine).get_table_names(schema="eventflow")
    assert "workflows" not in inspect(engine).get_table_names(schema="public")
    with Sessions() as db:
        ws=Workspace(name="Postgres test",slug="pg-test")
        db.add(ws);db.flush()
        w=Workflow(workspace_id=ws.id,name="Order routing",graph=template_graph())
        db.add(w);db.commit()
        yield w.id

def test_atomic_enqueue_claim_and_checkpoint(workflow_id):
    payload={"customer":"Example","total":120}
    def submit(key):
        with Sessions() as db:
            w=db.get(Workflow,workflow_id)
            r,reused=enqueue(db,w,payload,"manual",key)
            rid=r.id;db.commit()
            return rid,reused
    with ThreadPoolExecutor(max_workers=4) as ex:
        duplicates=list(ex.map(submit,["same"]*4))
    assert len({a for a,_ in duplicates})==1
    assert sum(not reused for _,reused in duplicates)==1
    with ThreadPoolExecutor(max_workers=4) as ex:
        independent=list(ex.map(submit,["a","b","c"]))
    assert len({a for a,_ in independent})==3
    def claim_one(_):
        with Sessions() as db:
            return claim(db)
    with ThreadPoolExecutor(max_workers=4) as ex:
        claims=list(ex.map(claim_one,range(4)))
    assert all(claims)
    assert len({x[0] for x in claims})==4
    with Sessions() as db:
        assert claim(db) is None
        for i in claims:
            assert process_claim(db,*i)
        for _ in range(100):
            item=claim(db)
            if not item:break
            assert process_claim(db,*item)
        rows=db.scalars(select(Run).where(Run.workflow_id==workflow_id)).all()
        assert len(rows)==4 and all(r.state=="succeeded" and r.result["route"]=="priority" for r in rows)
        assert len(db.scalars(select(StepLog)).all())==20
