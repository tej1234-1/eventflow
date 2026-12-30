import os
import tempfile
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
# Test isolation: refuse any production database configuration.
test_dir=tempfile.TemporaryDirectory()
os.environ.update(DATABASE_URL="sqlite:///"+str(Path(test_dir.name)/"test.db"),APP_ENV="test",WORKER_ENABLED="false",COOKIE_SECURE="false",ALLOWED_ORIGINS="http://testserver")
from eventflow.db import Base,engine
from eventflow.main import app
@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine);Base.metadata.create_all(engine)
    yield
@pytest.fixture
def client():
    with TestClient(app,headers={"Origin":"http://testserver"}) as c: yield c
@pytest.fixture
def signed(client):
    r=client.post("/api/auth/register",json={"name":"Test Owner","email":"owner@example.com","password":"Example-password-123","workspace_name":"Test Workspace","slug":"test-workspace"})
    assert r.status_code==201,r.text
    return client
