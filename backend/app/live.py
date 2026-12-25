import asyncio
from collections import defaultdict
from fastapi import WebSocket
from sqlalchemy import select
from .database import SessionLocal
from .models import Ball, Match
from .score import scorecard

class LiveHub:
    def __init__(self):
        self.clients: dict[str, set[WebSocket]] = defaultdict(set)
        self.lock = asyncio.Lock()
    async def connect_with_replay(self, ws: WebSocket, match_id: str, since: int):
        await ws.accept()
        # Holding the hub lock across replay and registration prevents a live event gap.
        async with self.lock:
            db = SessionLocal()
            try:
                missed = db.scalars(select(Ball).where(Ball.match_id == match_id, Ball.seq > since).order_by(Ball.seq)).all()
                for b in missed: await ws.send_json({"type":"ball", **ball_dict(b)})
                match = db.get(Match, match_id)
                if match:
                    await ws.send_json({
                        "type": "match_state",
                        "match_id": match_id,
                        "scorecard": scorecard(match_id, db),
                    })
            finally: db.close()
            self.clients[match_id].add(ws)
    async def disconnect(self, ws: WebSocket, match_id: str):
        async with self.lock: self.clients[match_id].discard(ws)
    async def publish(self, match_id: str, payload: dict):
        await self.publish_event(match_id, {"type": "ball", **payload})
    async def publish_event(self, match_id: str, payload: dict):
        async with self.lock:
            stale = []
            for ws in list(self.clients[match_id]):
                try: await ws.send_json(payload)
                except Exception: stale.append(ws)
            for ws in stale: self.clients[match_id].discard(ws)

hub = LiveHub()
def ball_dict(b: Ball) -> dict:
    return {"id":b.id,"match_id":b.match_id,"seq":b.seq,"innings":b.innings,"over":b.over,"ball_in_over":b.ball_in_over,"batter":b.batter,"bowler":b.bowler,"runs":b.runs,"extras":b.extras,"extra_type":b.extra_type,"wicket":b.wicket,"wicket_type":b.wicket_type,"legal":b.legal,"commentary":b.commentary,"created_at":b.created_at.isoformat()}
