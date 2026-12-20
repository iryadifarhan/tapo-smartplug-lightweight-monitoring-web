from base64 import b64encode

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


def test_basic_challenge_protects_dashboard_control_logs_and_websocket(
    monitor, monkeypatch
):
    app, network, _ = monitor
    monkeypatch.setenv("WEB_AUTH_USERNAME", "operator")
    monkeypatch.setenv("WEB_AUTH_PASSWORD", "testing-dashboard-password")
    auth = ("operator", "testing-dashboard-password")
    header = b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
    with TestClient(app) as client:
        for path in ("/", "/api/plugs", "/api/logs"):
            challenge = client.get(path)
            assert challenge.status_code == 401
            assert challenge.headers["www-authenticate"].startswith("Basic ")
            assert client.get(path, auth=auth).status_code == 200
        assert client.get("/api/health").is_success
        assert client.get("/api/plugs", auth=("operator", "wrong")).status_code == 401
        endpoint = "/api/plugs/desk/control"
        assert client.post(endpoint, json={"action": "on"}).status_code == 401
        assert (
            client.post(
                endpoint,
                json={"action": "on"},
                auth=auth,
                headers={"Origin": "https://foreign.example"},
            ).status_code
            == 403
        )
        assert network.plugs["desk.local"].commands == []
        assert client.post(endpoint, json={"action": "on"}, auth=auth).is_success

        with pytest.raises(WebSocketDisconnect) as denial:
            with client.websocket_connect("/ws/updates"):
                pytest.fail("Unauthenticated socket accepted")
        assert denial.value.code == 1008
        with client.websocket_connect(
            "/ws/updates", headers={"Authorization": f"Basic {header}"}
        ) as socket:
            assert socket.receive_json()["plug_id"] == "desk"
