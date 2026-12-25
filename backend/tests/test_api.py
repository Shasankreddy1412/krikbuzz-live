import os, uuid
os.environ["DATABASE_URL"]="sqlite:///./test_krikbuzz.db"
os.environ["JWT_SECRET"]="test-secret"
from fastapi.testclient import TestClient
from app.main import app


def test_health_and_auth():
    with TestClient(app) as client:
        assert client.get('/api/health').json()=={"status":"ok"}
        r=client.post('/api/auth/signup',json={"email":f"fan-{uuid.uuid4().hex[:8]}@example.com","password":"password123","name":"Test Fan"})
        assert r.status_code==200
        token=r.json()['token']
        assert client.get('/api/matches').status_code==200
        balls=client.get('/api/matches/demo/balls?since=0')
        assert balls.status_code==200
        last_seq=max((ball["seq"] for ball in balls.json()["balls"]),default=0)
        with client.websocket_connect(f'/ws?matchId=demo&since={last_seq}') as websocket:
            event=websocket.receive_json()
            while event["type"]!="match_state":
                event=websocket.receive_json()
            assert event["type"]=="match_state"
            assert set(event["scorecard"]["teams"])=={"india","australia"}
        denied=client.post('/api/matches/demo/simulate')
        assert denied.status_code==401
        pred=client.post('/api/matches/demo/predictions',headers={"Authorization":f"Bearer {token}"},json={"innings":1,"over":999,"bucket":"6-10"})
        assert pred.status_code==422
