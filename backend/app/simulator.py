import asyncio
import json
import os
import random

from sqlalchemy import func, select

from .ai import ball_commentary
from .database import SessionLocal
from .live import ball_dict, hub
from .models import Ball, Match, Prediction, PushSubscription
from .score import scorecard

delivery_lock = asyncio.Lock()

INDIA_BATTERS = ["Rohit Sharma", "Virat Kohli", "Shubman Gill", "Suryakumar Yadav", "KL Rahul"]
AUSTRALIA_BATTERS = ["Travis Head", "David Warner", "Steve Smith", "Marnus Labuschagne", "Glenn Maxwell"]
INDIA_BOWLERS = ["Jasprit Bumrah", "Mohammed Siraj", "Arshdeep Singh", "Hardik Pandya"]
AUSTRALIA_BOWLERS = ["Pat Cummins", "Mitchell Starc", "Josh Hazlewood", "Adam Zampa"]


async def _simulate_one(match_id: str = "demo"):
    db = SessionLocal()
    transition = None
    completed = False
    try:
        match = db.get(Match, match_id)
        if not match or match.status != "LIVE":
            return None

        innings = match.current_innings
        last_seq = db.scalar(
            select(func.max(Ball.seq)).where(Ball.match_id == match_id)
        ) or 0
        innings_balls = db.scalars(
            select(Ball)
            .where(Ball.match_id == match_id, Ball.innings == innings)
            .order_by(Ball.seq)
        ).all()
        legal_before = sum(ball.legal for ball in innings_balls)
        wickets_before = sum(ball.wicket for ball in innings_balls)
        over = legal_before // 6
        legal_in_over = legal_before % 6

        legal = random.random() > 0.09
        wicket = legal and wickets_before < 10 and random.random() < 0.045
        extra_type = None
        extras = 0
        if legal:
            runs = 0 if wicket else random.choices(
                [0, 1, 2, 3, 4, 6], [31, 34, 12, 3, 15, 5]
            )[0]
        else:
            extra_type = random.choice(["wide", "no-ball"])
            extras = random.choice([1, 2]) if extra_type == "wide" else 1
            runs = 0 if extra_type == "wide" else random.choices(
                [0, 1, 2, 3, 4, 6], [31, 34, 12, 3, 15, 5]
            )[0]

        batters = INDIA_BATTERS if innings == 1 else AUSTRALIA_BATTERS
        bowlers = AUSTRALIA_BOWLERS if innings == 1 else INDIA_BOWLERS
        ball = Ball(
            match_id=match_id,
            seq=last_seq + 1,
            innings=innings,
            over=over,
            ball_in_over=legal_in_over + 1 if legal else legal_in_over,
            batter=random.choice(batters),
            bowler=random.choice(bowlers),
            runs=runs,
            extras=extras,
            extra_type=extra_type,
            wicket=wicket,
            wicket_type="caught" if wicket else None,
            legal=legal,
            commentary="",
        )
        db.add(ball)
        db.flush()
        innings_balls.append(ball)

        if legal and ball.ball_in_over == 6:
            over_runs = sum(item.runs + item.extras for item in innings_balls if item.over == over)
            actual = "0-5" if over_runs <= 5 else ("6-10" if over_runs <= 10 else "11+")
            bucket_order = {"0-5": 0, "6-10": 1, "11+": 2}
            predictions = db.scalars(
                select(Prediction).where(
                    Prediction.match_id == match_id,
                    Prediction.innings == innings,
                    Prediction.over == over,
                    Prediction.scored.is_(False),
                )
            ).all()
            for prediction in predictions:
                distance = abs(bucket_order[prediction.bucket] - bucket_order[actual])
                prediction.points = 10 if distance == 0 else (3 if distance == 1 else 0)
                prediction.scored = True

        runs = sum(item.runs + item.extras for item in innings_balls)
        wickets = sum(item.wicket for item in innings_balls)
        legal_balls = sum(item.legal for item in innings_balls)
        innings_finished = wickets >= 10 or legal_balls >= 120

        if innings == 1 and innings_finished:
            match.current_innings = 2
            transition = 2
        elif innings == 2:
            india_runs = db.scalar(
                select(func.coalesce(func.sum(Ball.runs + Ball.extras), 0)).where(
                    Ball.match_id == match_id, Ball.innings == 1
                )
            )
            target = india_runs + 1
            if runs >= target or innings_finished:
                match.status = "COMPLETE"
                if runs > india_runs:
                    match.result = "Australia won"
                elif runs < india_runs:
                    match.result = "India won"
                else:
                    match.result = "Match tied"
                completed = True

        db.commit()
        payload = ball_dict(ball)
        payload["scorecard"] = scorecard(match_id, db)
    finally:
        db.close()

    await hub.publish(match_id, payload)
    if transition:
        await hub.publish_event(
            match_id,
            {"type": "innings", "innings": transition, "scorecard": payload["scorecard"]},
        )
    if completed:
        await hub.publish_event(
            match_id,
            {"type": "match_complete", "result": payload["scorecard"]["result"],
             "scorecard": payload["scorecard"]},
        )
    if payload.get("wicket"):
        await send_wicket_push(payload)

    async def enrich():
        line = await ball_commentary(payload)
        session = SessionLocal()
        try:
            item = session.get(Ball, payload["id"])
            if item:
                item.commentary = line
                session.commit()
        finally:
            session.close()
        await hub.publish_event(
            match_id,
            {"type": "commentary", "seq": payload["seq"], "commentary": line},
        )

    asyncio.create_task(enrich())
    return payload


async def simulate_one(match_id: str = "demo"):
    async with delivery_lock:
        return await _simulate_one(match_id)


def current_demo_match_id():
    db = SessionLocal()
    try:
        match = db.scalars(
            select(Match)
            .where(Match.id.like("demo%"), Match.status == "LIVE")
            .order_by(Match.created_at.desc())
        ).first()
        return match.id if match else None
    finally:
        db.close()


async def start_next_demo_cycle():
    db = SessionLocal()
    try:
        demo_matches = db.scalars(
            select(Match).where(Match.id.like("demo%")).order_by(Match.created_at.desc())
        ).all()
        latest = demo_matches[0] if demo_matches else None
        cycle_numbers = [
            int(match.id.removeprefix("demo-"))
            for match in demo_matches
            if match.id.startswith("demo-") and match.id.removeprefix("demo-").isdigit()
        ]
        cycle = max(cycle_numbers, default=1) + 1
        match = Match(
            id=f"demo-{cycle}",
            title=f"India vs Australia · Live Demo #{cycle}",
            team_a="India",
            team_b="Australia",
            status="LIVE",
            current_innings=1,
        )
        db.add(match)
        db.commit()
        new_match = {"id": match.id, "title": match.title, "team_a": match.team_a, "team_b": match.team_b}
        previous_id = latest.id if latest else None
        previous_result = latest.result if latest else None
    finally:
        db.close()

    if previous_id:
        await hub.publish_event(
            previous_id,
            {"type": "match_reset", "match": new_match, "result": previous_result},
        )
    return new_match["id"]


async def simulator_loop():
    while True:
        try:
            match_id = current_demo_match_id()
            if match_id:
                await simulate_one(match_id)
            else:
                await start_next_demo_cycle()
        except Exception as exc:
            print("simulator error:", exc)
        await asyncio.sleep(3)


async def send_wicket_push(payload):
    public_key = os.getenv("VAPID_PUBLIC_KEY")
    private_key = os.getenv("VAPID_PRIVATE_KEY")
    subject = os.getenv("VAPID_CLAIM_EMAIL", "mailto:admin@example.com")
    if not public_key or not private_key:
        return
    try:
        from pywebpush import webpush

        db = SessionLocal()
        try:
            subscriptions = db.query(PushSubscription).all()
            records = [(item.id, item.subscription_json) for item in subscriptions]
        finally:
            db.close()
        body = json.dumps({
            "title": "Wicket! 🏏",
            "body": f"{payload.get('batter', 'A batter')} is out in India vs Australia.",
            "url": "/",
        })
        for sub_id, raw in records:
            try:
                await asyncio.to_thread(
                    webpush,
                    subscription_info=json.loads(raw),
                    data=body,
                    vapid_private_key=private_key,
                    vapid_claims={"sub": subject},
                )
            except Exception:
                db = SessionLocal()
                try:
                    item = db.get(PushSubscription, sub_id)
                    if item:
                        db.delete(item)
                        db.commit()
                finally:
                    db.close()
    except Exception as exc:
        print("push notification error:", exc)
