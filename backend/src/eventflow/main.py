from contextlib import asynccontextmanager
from pathlib import Path
import threading
import logging
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from eventflow.config import settings
from eventflow.db import init_db, engine
from eventflow import auth, api
from eventflow.engine import worker

log=logging.getLogger(__name__)
cfg=settings()

@asynccontextmanager
async def lifespan(app):
    init_db()
    stop=threading.Event()
    thread=None
    if cfg.worker_enabled:
        thread=threading.Thread(target=worker,args=(stop,),name="eventflow-worker",daemon=True)
        thread.start()
    yield
    stop.set()
    if thread:thread.join(timeout=5)

app=FastAPI(title="EventFlow API",version="0.1.0", lifespan=lifespan,
    docs_url="/docs" if cfg.app_env!="cloud" else None,redoc_url=None,
    openapi_url="/openapi.json" if cfg.app_env!="cloud" else None)
@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    # Never echo submitted passwords, invite tokens, or event data.
    return JSONResponse({"detail":[{"loc":list(e["loc"]),"msg":e["msg"],"type":e["type"]}
                                  for e in exc.errors()]},status_code=422)

app.add_middleware(CORSMiddleware,allow_origins=cfg.origins,allow_credentials=True,
    allow_methods=["GET","POST","PUT","DELETE","OPTIONS"],allow_headers=["Content-Type","X-EventFlow-Key","Idempotency-Key"])

# Buffer only bounded API bodies; no unbounded request reads.
class Guard:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope["type"]!="http": return await self.app(scope,receive,send)
        async def guarded_send(message):
            if message["type"]=="http.response.start":
                headers=list(message.get("headers",[]))
                headers.extend([(b"x-content-type-options",b"nosniff"),(b"x-frame-options",b"DENY"),(b"referrer-policy",b"no-referrer"),(b"permissions-policy",b"camera=(), microphone=(), geolocation=()")])
                if scope["path"].startswith("/api") or scope["path"].startswith("/health"):
                    headers.append((b"cache-control",b"no-store"))
                if cfg.app_env=="cloud":
                    headers.append((b"strict-transport-security",b"max-age=31536000"))
                message["headers"]=headers
            await send(message)
        if scope["path"].startswith("/api") and scope["method"] in {"POST","PUT","PATCH"}:
            parts=[];size=0
            for k,v in scope.get("headers",[]):
                if k==b"content-length":
                    try: length=int(v)
                    except ValueError: length=cfg.max_body_bytes+1
                    if length>cfg.max_body_bytes:
                        return await JSONResponse({"detail":"Request too large"},413)(scope,receive,guarded_send)
            while True:
                msg=await receive()
                if msg["type"]=="http.disconnect":return
                body=msg.get("body",b"");size+=len(body)
                if size>cfg.max_body_bytes:
                    return await JSONResponse({"detail":"Request too large"},413)(scope,receive,guarded_send)
                parts.append(body)
                if not msg.get("more_body",False):break
            sent=False
            async def replay():
                nonlocal sent
                if not sent:
                    sent=True;return {"type":"http.request","body":b"".join(parts),"more_body":False}
                return await receive()
            return await self.app(scope,replay,guarded_send)
        return await self.app(scope,receive,guarded_send)

app.add_middleware(Guard)

@app.get("/health")
def health(): return {"status":"healthy","worker_enabled":cfg.worker_enabled}

@app.get("/health/db")
def health_db():
    try:
        with engine.connect() as conn:conn.execute(text("SELECT 1"))
        return {"status":"healthy","database":"connected"}
    except Exception:
        return JSONResponse({"status":"unavailable"},503)

app.include_router(auth.router)
app.include_router(api.router)
if cfg.static_dir and Path(cfg.static_dir).is_dir():
    app.mount("/",StaticFiles(directory=cfg.static_dir,html=True),name="frontend")
else:
    @app.get("/")
    def root(): return {"application":"EventFlow","api":"/api","health":"/health"}
