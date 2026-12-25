import asyncio

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import simulator
from app.database import Base
from app.models import Ball, Match
from app.score import scorecard


@pytest.fixture
def match_db(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'simulator.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    events = []

    async def publish(match_id, payload):
        events.append(("ball", payload))

    async def publish_event(match_id, payload):
        events.append((payload["type"], payload))

    async def commentary(payload):
        return "Test delivery commentary."

    monkeypatch.setattr(simulator, "SessionLocal", factory)
    monkeypatch.setattr(simulator.hub, "publish", publish)
    monkeypatch.setattr(simulator.hub, "publish_event", publish_event)
    monkeypatch.setattr(simulator, "ball_commentary", commentary)
    yield factory, events
    engine.dispose()


def seed_match(factory, first_innings=(), second_innings=(), current_innings=1):
    with factory() as db:
        db.add(Match(
            id="demo",
            title="India vs Australia",
            team_a="India",
            team_b="Australia",
            current_innings=current_innings,
        ))
        seq = 0
        for innings, deliveries in ((1, first_innings), (2, second_innings)):
            for index, (runs, wicket) in enumerate(deliveries):
                seq += 1
                db.add(Ball(
                    match_id="demo",
                    seq=seq,
                    innings=innings,
                    over=index // 6,
                    ball_in_over=index % 6 + 1,
                    batter="Stored batter",
                    bowler="Stored bowler",
                    runs=runs,
                    extras=0,
                    wicket=wicket,
                    legal=True,
                ))
        db.commit()


def set_delivery(monkeypatch, runs=4, wicket_roll=0.99):
    random_values = iter([0.99, wicket_roll])
    monkeypatch.setattr(simulator.random, "random", lambda: next(random_values))
    monkeypatch.setattr(simulator.random, "choices", lambda *args, **kwargs: [runs])
    monkeypatch.setattr(simulator.random, "choice", lambda values: values[0])


def test_india_finishes_20_overs_before_australia_bats(match_db, monkeypatch):
    factory, events = match_db
    india_deliveries = [(1, False)] * 100 + [(0, False)] * 19
    seed_match(factory, first_innings=india_deliveries)
    set_delivery(monkeypatch, runs=4)

    final_india_ball = asyncio.run(simulator._simulate_one("demo"))

    with factory() as db:
        card = scorecard("demo", db)
        assert card["teams"]["india"]["runs"] == 104
        assert card["teams"]["india"]["overs"] == "20.0"
        assert card["teams"]["india"]["status"] == "Innings complete"
        assert card["teams"]["australia"]["runs"] == 0
        assert card["teams"]["australia"]["wickets"] == 0
        assert card["teams"]["australia"]["status"] == "Batting"
        assert card["target"] == 105
    assert final_india_ball["innings"] == 1
    assert [kind for kind, _ in events if kind in {"ball", "innings"}] == ["ball", "innings"]

    set_delivery(monkeypatch, runs=4)
    australia_ball = asyncio.run(simulator._simulate_one("demo"))
    assert australia_ball["innings"] == 2
    assert australia_ball["batter"] in simulator.AUSTRALIA_BATTERS
    assert australia_ball["bowler"] in simulator.INDIA_BOWLERS
    assert australia_ball["scorecard"]["teams"]["india"]["runs"] == 104
    assert australia_ball["scorecard"]["teams"]["australia"]["runs"] == 4


def test_tenth_wicket_ends_indias_innings(match_db, monkeypatch):
    factory, _ = match_db
    india_deliveries = [(0, True)] * 9
    seed_match(factory, first_innings=india_deliveries)
    set_delivery(monkeypatch, wicket_roll=0.0)

    asyncio.run(simulator._simulate_one("demo"))

    with factory() as db:
        card = scorecard("demo", db)
        assert card["teams"]["india"]["wickets"] == 10
        assert card["teams"]["india"]["overs"] == "1.4"
        assert card["innings"] == 2
        assert card["teams"]["australia"]["runs"] == 0


def test_australia_wins_by_chasing_target(match_db, monkeypatch):
    factory, _ = match_db
    seed_match(factory, first_innings=[(5, False)], current_innings=2)
    set_delivery(monkeypatch, runs=6)

    asyncio.run(simulator._simulate_one("demo"))

    with factory() as db:
        match = db.get(Match, "demo")
        card = scorecard("demo", db)
        assert match.status == "COMPLETE"
        assert card["result"] == "Australia won"
        assert card["teams"]["india"]["runs"] == 5
        assert card["teams"]["australia"]["runs"] == 6
        assert card["runs_required"] == 0


def test_tied_match_when_australia_finishes_on_indias_total(match_db, monkeypatch):
    factory, _ = match_db
    india_deliveries = [(100, False)]
    australia_deliveries = [(100, False)] + [(0, False)] * 118
    seed_match(
        factory,
        first_innings=india_deliveries,
        second_innings=australia_deliveries,
        current_innings=2,
    )
    set_delivery(monkeypatch, runs=0)

    asyncio.run(simulator._simulate_one("demo"))

    with factory() as db:
        card = scorecard("demo", db)
        assert card["teams"]["india"]["runs"] == card["teams"]["australia"]["runs"] == 100
        assert card["result"] == "Match tied"


def test_tenth_australian_wicket_ends_the_match(match_db, monkeypatch):
    factory, _ = match_db
    seed_match(
        factory,
        first_innings=[(50, False)],
        second_innings=[(0, True)] * 9,
        current_innings=2,
    )
    set_delivery(monkeypatch, wicket_roll=0.0)

    asyncio.run(simulator._simulate_one("demo"))

    with factory() as db:
        card = scorecard("demo", db)
        assert card["teams"]["australia"]["wickets"] == 10
        assert card["result"] == "India won"


def test_australia_innings_also_ends_after_20_overs(match_db, monkeypatch):
    factory, _ = match_db
    india_deliveries = [(100, False)]
    australia_deliveries = [(99, False)] + [(0, False)] * 118
    seed_match(
        factory,
        first_innings=india_deliveries,
        second_innings=australia_deliveries,
        current_innings=2,
    )
    set_delivery(monkeypatch, runs=0)

    asyncio.run(simulator._simulate_one("demo"))

    with factory() as db:
        match = db.get(Match, "demo")
        card = scorecard("demo", db)
        assert match.status == "COMPLETE"
        assert card["teams"]["australia"]["overs"] == "20.0"
        assert card["result"] == "India won"
        assert db.scalars(select(Ball).where(Ball.match_id == "demo")).all()


def test_new_demo_cycle_keeps_the_completed_match(match_db):
    factory, events = match_db
    seed_match(factory)
    with factory() as db:
        match = db.get(Match, "demo")
        match.status = "COMPLETE"
        match.result = "India won"
        db.commit()

    next_id = asyncio.run(simulator.start_next_demo_cycle())

    assert next_id == "demo-2"
    assert simulator.current_demo_match_id() == next_id
    with factory() as db:
        assert db.get(Match, "demo").result == "India won"
        assert db.get(Match, next_id).current_innings == 1
    assert events[-1][0] == "match_reset"
