from sqlalchemy import select
from sqlalchemy.orm import Session
from .models import Ball, Match

def innings_totals(balls: list[Ball]) -> dict:
    runs = sum(ball.runs + ball.extras for ball in balls)
    wickets = sum(ball.wicket for ball in balls)
    legal = sum(ball.legal for ball in balls)
    return {
        "runs": runs,
        "wickets": wickets,
        "overs": f"{legal // 6}.{legal % 6}",
        "legal_balls": legal,
        "balls": len(balls),
        "run_rate": round(runs / (legal / 6), 2) if legal else 0,
    }

def scorecard(match_id: str, db: Session):
    match = db.get(Match, match_id)
    balls = db.scalars(
        select(Ball).where(Ball.match_id == match_id).order_by(Ball.seq)
    ).all()
    by_innings = {
        innings: [ball for ball in balls if ball.innings == innings]
        for innings in (1, 2)
    }
    totals = {innings: innings_totals(by_innings[innings]) for innings in (1, 2)}
    current_innings = match.current_innings if match else 1
    active = totals[current_innings]

    india_status = (
        "Batting" if match and match.status == "LIVE" and current_innings == 1
        else "Yet to bat" if current_innings == 1 and not by_innings[1]
        else "Innings complete"
    )
    australia_status = (
        "Yet to bat" if match and match.status == "LIVE" and current_innings == 1
        else "Batting" if match and match.status == "LIVE" and current_innings == 2
        else "Innings complete" if by_innings[2] or (match and match.status == "COMPLETE")
        else "Yet to bat"
    )
    india = {**totals[1], "status": india_status}
    australia = {**totals[2], "status": australia_status}
    target = totals[1]["runs"] + 1 if current_innings == 2 else None
    runs_required = max(0, target - totals[2]["runs"]) if target is not None else None
    recent = [
        {
            "seq": ball.seq,
            "innings": ball.innings,
            "over": ball.over,
            "ball_in_over": ball.ball_in_over,
            "runs": ball.runs,
            "extras": ball.extras,
            "wicket": ball.wicket,
            "legal": ball.legal,
            "commentary": ball.commentary,
        }
        for ball in balls[-12:][::-1]
    ]
    return {
        **active,
        "innings": current_innings,
        "match_status": match.status if match else "LIVE",
        "result": match.result if match else None,
        "teams": {"india": india, "australia": australia},
        "target": target,
        "runs_required": runs_required,
        "balls": len(balls),
        "recent": recent,
    }
