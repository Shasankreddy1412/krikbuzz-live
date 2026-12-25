import asyncio, os, time, json
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from .database import Base, engine, get_db, SessionLocal, migrate_schema
from .models import User, Match, Ball, Prediction, ChatMessage, PushSubscription
from .security import hash_password, verify_password, create_token, current_user, admin_only
from .live import hub, ball_dict
from .simulator import (
    simulator_loop, simulate_one, delivery_lock, current_demo_match_id,
    start_next_demo_cycle,
)
from .ai import moderate_chat, llm
from .score import scorecard

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    migrate_schema()
    db=SessionLocal()
    if not db.get(Match,"demo"):
        db.add(Match(id="demo",title="India vs Australia · Live Demo",team_a="India",team_b="Australia",status="LIVE")); db.commit()
    # First admin is provisioned only from environment; public signup cannot self-assign admin.
    admin_email=os.getenv("ADMIN_EMAIL"); admin_password=os.getenv("ADMIN_PASSWORD")
    if admin_email and admin_password and not db.scalar(select(User).where(User.email==admin_email.lower())):
        db.add(User(email=admin_email.lower(),name="Match Admin",password_hash=hash_password(admin_password),role="admin")); db.commit()
    legacy_demo=db.get(Match,"demo")
    if legacy_demo and legacy_demo.status=="LIVE" and legacy_demo.current_innings==1:
        legal=db.scalar(select(func.count(Ball.id)).where(Ball.match_id=="demo",Ball.innings==1,Ball.legal.is_(True))) or 0
        wickets=db.scalar(select(func.count(Ball.id)).where(Ball.match_id=="demo",Ball.innings==1,Ball.wicket.is_(True))) or 0
        if legal>=120 or wickets>=10:
            legacy_demo.status="ARCHIVED"
            db.commit()
    db.close()
    if not current_demo_match_id():
        await start_next_demo_cycle()
    task=asyncio.create_task(simulator_loop())
    yield
    task.cancel()

app=FastAPI(title="Krikbuzz Live API",version="1.0.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=os.getenv("CORS_ORIGINS","http://localhost:5173,http://127.0.0.1:5173").split(","),allow_credentials=True,allow_methods=["*"],allow_headers=["*"])

class Signup(BaseModel): email:EmailStr; password:str=Field(min_length=8,max_length=128); name:str=Field(min_length=2,max_length=80)
class Login(BaseModel): email:EmailStr; password:str
class PredictionIn(BaseModel): innings:int=Field(ge=1); over:int=Field(ge=0); bucket:str
class ChatIn(BaseModel): text:str=Field(min_length=1,max_length=500)
class AskIn(BaseModel): question:str=Field(min_length=3,max_length=500)
class PushSubscriptionIn(BaseModel): subscription:dict

@app.get("/api/health")
def health(): return {"status":"ok"}

@app.post("/api/auth/signup")
def signup(data:Signup,db:Session=Depends(get_db)):
    email=data.email.lower()
    if db.scalar(select(User).where(User.email==email)): raise HTTPException(409,"Email already registered")
    user=User(email=email,name=data.name.strip(),password_hash=hash_password(data.password),role="fan")
    db.add(user); db.commit(); db.refresh(user)
    return {"token":create_token(user),"user":{"id":user.id,"email":user.email,"name":user.name,"role":user.role}}

@app.post("/api/auth/login")
def login(data:Login,db:Session=Depends(get_db)):
    user=db.scalar(select(User).where(User.email==data.email.lower()))
    if not user or not verify_password(data.password,user.password_hash): raise HTTPException(401,"Invalid email or password")
    return {"token":create_token(user),"user":{"id":user.id,"email":user.email,"name":user.name,"role":user.role}}

@app.get("/api/matches")
def matches(db:Session=Depends(get_db)):
    return [{"id":m.id,"title":m.title,"team_a":m.team_a,"team_b":m.team_b,"status":m.status,"current_innings":m.current_innings,"result":m.result,"created_at":m.created_at.isoformat()} for m in db.scalars(select(Match).order_by(Match.created_at.desc())).all()]

@app.get("/api/matches/{match_id}/scorecard")
def get_scorecard(match_id:str,db:Session=Depends(get_db)):
    if not db.get(Match,match_id): raise HTTPException(404,"Match not found")
    return scorecard(match_id,db)

@app.get("/api/matches/{match_id}/balls")
def get_balls(match_id:str,since:int=0,db:Session=Depends(get_db)):
    if not db.get(Match,match_id): raise HTTPException(404,"Match not found")
    rows=db.scalars(select(Ball).where(Ball.match_id==match_id,Ball.seq>since).order_by(Ball.seq)).all()
    return {"balls":[ball_dict(b) for b in rows]}

@app.websocket("/ws")
async def websocket_endpoint(ws:WebSocket):
    match_id=ws.query_params.get("matchId","demo")
    try: since=max(0,int(ws.query_params.get("since","0")))
    except ValueError: since=0
    db=SessionLocal(); exists=db.get(Match,match_id); db.close()
    if not exists: await ws.close(code=1008); return
    await hub.connect_with_replay(ws,match_id,since)
    try:
        while True: await ws.receive_text() # client may send ping/keepalive
    except WebSocketDisconnect: await hub.disconnect(ws,match_id)
    except Exception: await hub.disconnect(ws,match_id)


@app.get("/api/push/public-key")
def push_public_key():
    return {"publicKey": os.getenv("VAPID_PUBLIC_KEY", "")}

@app.post("/api/push/subscribe")
def push_subscribe(data:PushSubscriptionIn,user:User=Depends(current_user),db:Session=Depends(get_db)):
    endpoint=data.subscription.get("endpoint")
    if not endpoint: raise HTTPException(422,"Invalid push subscription")
    item=db.scalar(select(PushSubscription).where(PushSubscription.endpoint==endpoint))
    if item: item.user_id=user.id; item.subscription_json=json.dumps(data.subscription)
    else: db.add(PushSubscription(user_id=user.id,endpoint=endpoint,subscription_json=json.dumps(data.subscription)))
    db.commit(); return {"status":"subscribed"}

@app.post("/api/matches/{match_id}/predictions")
async def predict(match_id:str,data:PredictionIn,user:User=Depends(current_user),db:Session=Depends(get_db)):
    if data.bucket not in {"0-5","6-10","11+"}: raise HTTPException(422,"bucket must be 0-5, 6-10 or 11+")
    if data.over >= 20: raise HTTPException(422,"over must be between 0 and 19")
    async with delivery_lock:
        match=db.get(Match,match_id)
        if not match: raise HTTPException(404,"Match not found")
        if match.status != "LIVE" or data.innings != match.current_innings:
            raise HTTPException(409,"Predictions are only available for the active innings")
        # Serialize the lock check with delivery insertion in this API process.
        started=db.scalar(select(func.count(Ball.id)).where(Ball.match_id==match_id,Ball.innings==data.innings,Ball.over==data.over))
        if started: raise HTTPException(409,"Predictions are locked: this over has started")
        item=Prediction(user_id=user.id,match_id=match_id,innings=data.innings,over=data.over,bucket=data.bucket)
        db.add(item)
        try: db.commit()
        except IntegrityError: db.rollback(); raise HTTPException(409,"You have already predicted this over")
        return {"id":item.id,"innings":item.innings,"over":item.over,"bucket":item.bucket,"status":"locked"}

@app.get("/api/matches/{match_id}/leaderboard")
def leaderboard(match_id:str,db:Session=Depends(get_db)):
    rows=db.execute(select(User.name,func.sum(Prediction.points).label("points"),func.count(Prediction.id).label("predictions")).join(Prediction,Prediction.user_id==User.id).where(Prediction.match_id==match_id).group_by(User.id,User.name).order_by(func.sum(Prediction.points).desc())).all()
    return {"leaderboard":[{"name":r.name,"points":int(r.points or 0),"predictions":r.predictions} for r in rows]}

chat_windows=defaultdict(deque)
@app.post("/api/matches/{match_id}/chat")
async def post_chat(match_id:str,data:ChatIn,user:User=Depends(current_user),db:Session=Depends(get_db)):
    if not db.get(Match,match_id): raise HTTPException(404,"Match not found")
    now=time.monotonic(); q=chat_windows[user.id]
    while q and now-q[0]>10: q.popleft()
    if len(q)>=5: raise HTTPException(429,"Chat rate limit: maximum 5 messages per 10 seconds")
    q.append(now)
    if not await moderate_chat(data.text): raise HTTPException(422,"Message blocked by AI moderation")
    msg=ChatMessage(match_id=match_id,user_id=user.id,user_name=user.name,text=data.text.strip())
    db.add(msg); db.commit(); db.refresh(msg)
    payload={"type":"chat","id":msg.id,"name":msg.user_name,"text":msg.text,"created_at":msg.created_at.isoformat()}
    # Chat is broadcast over the same match socket; ball consumers should ignore non-ball types.
    async with hub.lock:
        for ws in list(hub.clients[match_id]):
            try: await ws.send_json(payload)
            except Exception: hub.clients[match_id].discard(ws)
    return payload

@app.get("/api/matches/{match_id}/chat")
def get_chat(match_id:str,limit:int=50,db:Session=Depends(get_db)):
    rows=db.scalars(select(ChatMessage).where(ChatMessage.match_id==match_id).order_by(ChatMessage.id.desc()).limit(min(max(limit,1),100))).all()
    return {"messages":[{"id":m.id,"name":m.user_name,"text":m.text,"created_at":m.created_at.isoformat()} for m in reversed(rows)]}

@app.post("/api/matches/{match_id}/ask")
async def ask(match_id:str,data:AskIn,db:Session=Depends(get_db),user:User=Depends(current_user)):
    match=db.get(Match,match_id)
    if not match: raise HTTPException(404,"Match not found")
    balls=db.scalars(select(Ball).where(Ball.match_id==match_id,Ball.innings==match.current_innings).order_by(Ball.seq)).all()
    q=data.question.lower()
    card=scorecard(match_id,db)
    if "won" in q or "result" in q:
        return {"answer":match.result or "The match is still in progress."}
    if "target" in q and card["target"] is not None:
        return {"answer":f"Australia's target is {card['target']}."}
    if "required" in q and card["runs_required"] is not None:
        return {"answer":f"Australia needs {card['runs_required']} more run(s) to win."}
    if not balls: return {"answer":"There is not enough match data yet to answer that question."}
    total_runs=sum(b.runs+b.extras for b in balls); wickets=sum(1 for b in balls if b.wicket); legal=sum(1 for b in balls if b.legal)
    batter_stats=defaultdict(int)
    for b in balls: batter_stats[b.batter]+=b.runs
    top=max(batter_stats.items(),key=lambda x:x[1]) if batter_stats else (None,0)
    # Deterministic answers for supported facts. Never ask the model to invent match statistics.
    if "top scorer" in q or "most runs" in q or "highest scorer" in q:
        return {"answer":f"Top scorer in the stored ball data is {top[0]} with {top[1]} runs."}
    if "run rate" in q or "scoring rate" in q: return {"answer":f"The current run rate from stored legal deliveries is {round(total_runs/(legal/6),2) if legal else 0:.2f}."}
    if "total" in q and "run" in q: return {"answer":f"The active innings has {total_runs} total runs."}
    if "wicket" in q: return {"answer":f"The stored match data contains {wickets} wicket(s)."}
    if "over" in q: return {"answer":f"{legal//6}.{legal%6} legal overs have been bowled in the stored data."}
    facts=f"Stored facts for innings {match.current_innings}: total_runs={total_runs}; wickets={wickets}; legal_balls={legal}; top_scorer={top[0]} with {top[1]} runs."
    if match.current_innings == 2:
        india_runs=sum(b.runs+b.extras for b in db.scalars(select(Ball).where(Ball.match_id==match_id,Ball.innings==1)).all())
        facts+=f" Australia target={india_runs + 1}; runs_required={max(0, india_runs + 1 - total_runs)}."
    answer=await llm("Answer only if the stored facts directly support it. If not, say: I can't answer that from the available match data. Never add facts. " + facts + " Question: " + data.question,120)
    if not answer or "can't answer" in answer.lower() or "cannot answer" in answer.lower(): return {"answer":"I can't answer that from the available match data."}
    return {"answer":answer}

@app.post("/api/matches/{match_id}/simulate")
async def simulate(match_id:str,user:User=Depends(admin_only)):
    payload=await simulate_one(match_id)
    if not payload: raise HTTPException(404,"Match not found")
    return payload
