import hashlib
import secrets
import time
from threading import BoundedSemaphore
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field, ConfigDict
from sqlalchemy import select, func, text, delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from pwdlib import PasswordHash
from eventflow.config import settings
from eventflow.db import get_db, SessionLocal, utcnow
from eventflow.models import Workspace, User, SessionToken, Invite, Audit, RateLimit
from eventflow.engine import lock_workspace

router=APIRouter(prefix="/api/auth",tags=["auth"])
hasher=PasswordHash.recommended()
DUMMY=hasher.hash(secrets.token_urlsafe(32))
COOKIE="eventflow_session"
# Argon2 memory is bounded by admission control on 512 MB demo instances.
hash_slots=BoundedSemaphore(2)

def hash_password(password):
    if not hash_slots.acquire(timeout=2):
        raise HTTPException(429,"Authentication is busy. Please retry.")
    try:
        return hasher.hash(password)
    finally:
        hash_slots.release()

def verify_password(password, encoded):
    if not hash_slots.acquire(timeout=2):
        raise HTTPException(429,"Authentication is busy. Please retry.")
    try:
        return hasher.verify(password,encoded)
    finally:
        hash_slots.release()

def digest(value:str): return hashlib.sha256(value.encode()).hexdigest()
def audit(db,user,action,resource):
    db.add(Audit(workspace_id=user.workspace_id,actor=user.name,action=action,resource=resource[:100]))

def rate_limit(key:str,limit:int,seconds:int):
    now=int(time.time());window=now-now%seconds
    with SessionLocal() as db:
        insert=pg_insert if db.bind.dialect.name=="postgresql" else sqlite_insert
        stmt=insert(RateLimit).values(key=digest(key),window=window,count=1)
        stmt=stmt.on_conflict_do_update(index_elements=["key","window"],set_={"count":RateLimit.count+1}).returning(RateLimit.count)
        count=db.scalar(stmt);db.commit()
    if count>limit: raise HTTPException(429,"Too many requests. Please try again later.",headers={"Retry-After":str(seconds-now%seconds)})

def ip(request): return request.client.host if request.client else "unknown"
def safe_user(user,workspace):
    return {"id":user.id,"name":user.name,"email":user.email,"role":user.role,"workspace":{"id":workspace.id,"name":workspace.name,"slug":workspace.slug}}

def issue_session(db,user,response):
    raw=secrets.token_urlsafe(48)
    db.add(SessionToken(digest=digest(raw),user_id=user.id,expires_at=utcnow()+timedelta(hours=settings().session_hours)))
    response.set_cookie(COOKIE,raw,httponly=True,secure=settings().cookie_secure,samesite="lax",path="/",max_age=3600*settings().session_hours)

def current_user(request:Request,db:Session=Depends(get_db)):
    raw=request.cookies.get(COOKIE)
    if not raw or len(raw)>256: raise HTTPException(401,"Sign in required")
    user=db.scalar(select(User).join(SessionToken,SessionToken.user_id==User.id).where(SessionToken.digest==digest(raw),SessionToken.expires_at>utcnow()))
    if not user: raise HTTPException(401,"Session expired")
    if request.method not in {"GET","HEAD","OPTIONS"}:
        origin=request.headers.get("origin","").rstrip("/")
        if origin not in settings().origins: raise HTTPException(403,"Untrusted request origin")
    return user

def owner(user:User=Depends(current_user)):
    if user.role!="owner": raise HTTPException(403,"Owner access required")
    return user

class Credentials(BaseModel):
    model_config=ConfigDict(extra="forbid")
    email:EmailStr
    password:str=Field(min_length=1,max_length=128)

class Register(Credentials):
    name:str=Field(min_length=2,max_length=100)
    workspace_name:str=Field(min_length=2,max_length=100)
    slug:str=Field(min_length=2,max_length=80,pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    password:str=Field(min_length=12,max_length=128)

def require_origin(request):
    if request.headers.get("origin","").rstrip("/") not in settings().origins:
        raise HTTPException(403,"Untrusted request origin")

@router.post("/register",status_code=201)
def register(data:Register,request:Request,response:Response,db:Session=Depends(get_db)):
    require_origin(request);rate_limit("register:"+ip(request),5,3600)
    hashed=hash_password(data.password)
    if db.bind.dialect.name=="postgresql": db.execute(text("SELECT pg_advisory_xact_lock(714831)"))
    if (db.scalar(select(func.count(Workspace.id))) or 0)>=settings().max_workspaces:
        raise HTTPException(429,"Public demo workspace capacity reached")
    ws=Workspace(name=data.workspace_name.strip(),slug=data.slug)
    db.add(ws)
    try:
        db.flush()
        user=User(workspace_id=ws.id,name=data.name.strip(),email=str(data.email).lower(),password_hash=hashed,role="owner")
        db.add(user);db.flush()
        audit(db,user,"workspace.created",ws.name)
        issue_session(db,user,response);db.commit()
    except IntegrityError:
        db.rollback();raise HTTPException(409,"Workspace slug or email already in use") from None
    return safe_user(user,ws)

@router.post("/login")
def login(data:Credentials,request:Request,response:Response,db:Session=Depends(get_db)):
    require_origin(request)
    email=str(data.email).lower()
    rate_limit("login-ip:"+ip(request),30,900);rate_limit("login-email:"+email,8,900)
    user=db.scalar(select(User).where(User.email==email))
    valid=verify_password(data.password,user.password_hash if user else DUMMY)
    if not user or not valid: raise HTTPException(401,"Invalid email or password")
    # Rotate the presented session at login.
    old=request.cookies.get(COOKIE)
    if old: db.execute(delete(SessionToken).where(SessionToken.digest==digest(old)))
    issue_session(db,user,response);db.commit()
    return safe_user(user,db.get(Workspace,user.workspace_id))

@router.get("/me")
def me(user:User=Depends(current_user),db:Session=Depends(get_db)):
    return safe_user(user,db.get(Workspace,user.workspace_id))

@router.post("/logout")
def logout(request:Request,response:Response,user:User=Depends(current_user),db:Session=Depends(get_db)):
    db.execute(delete(SessionToken).where(SessionToken.digest==digest(request.cookies[COOKIE])));db.commit()
    response.delete_cookie(COOKIE,path="/",secure=settings().cookie_secure,httponly=True,samesite="lax")
    return {"ok":True}

class InviteRequest(BaseModel):
    email:EmailStr

@router.post("/invites",status_code=201)
def invite(data:InviteRequest,user:User=Depends(owner),db:Session=Depends(get_db)):
    lock_workspace(db,user.workspace_id)
    if (db.scalar(select(func.count(User.id)).where(User.workspace_id==user.workspace_id)) or 0)>=10:
        raise HTTPException(429,"Workspace member limit reached")
    if (db.scalar(select(func.count(Invite.digest)).where(Invite.workspace_id==user.workspace_id,Invite.expires_at>utcnow(),Invite.used_at.is_(None))) or 0)>=10:
        raise HTTPException(429,"Outstanding invite limit reached")
    if db.scalar(select(User.id).where(User.email==str(data.email).lower())):
        raise HTTPException(409,"Email already in use")
    raw=secrets.token_urlsafe(32)
    db.add(Invite(digest=digest(raw),workspace_id=user.workspace_id,email=str(data.email).lower(),expires_at=utcnow()+timedelta(hours=24)))
    audit(db,user,"member.invited","Workspace member")
    db.commit();return {"invite_token":raw,"expires_in_hours":24}

class AcceptInvite(BaseModel):
    token:str=Field(min_length=20,max_length=128)
    name:str=Field(min_length=2,max_length=100)
    password:str=Field(min_length=12,max_length=128)

@router.post("/accept-invite",status_code=201)
def accept(data:AcceptInvite,request:Request,response:Response,db:Session=Depends(get_db)):
    require_origin(request);rate_limit("invite-accept:"+ip(request),10,3600)
    invite=db.scalar(select(Invite).where(Invite.digest==digest(data.token)).with_for_update())
    if not invite or invite.used_at or invite.expires_at<=utcnow(): raise HTTPException(400,"Invite invalid or expired")
    ws=lock_workspace(db,invite.workspace_id)
    if (db.scalar(select(func.count(User.id)).where(User.workspace_id==ws.id)) or 0)>=10: raise HTTPException(429,"Workspace member limit reached")
    user=User(workspace_id=ws.id,name=data.name.strip(),email=invite.email,password_hash=hash_password(data.password),role="member")
    db.add(user);invite.used_at=utcnow()
    try:
        db.flush();issue_session(db,user,response);audit(db,user,"member.joined",ws.name);db.commit()
    except IntegrityError:
        db.rollback();raise HTTPException(409,"Email already in use") from None
    return safe_user(user,ws)
