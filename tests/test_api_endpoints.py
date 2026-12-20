def test_list_detail_and_health_consistently_report_cached_status(client):
    statuses = client.get("/api/plugs").json()
    assert {plug["plug_id"] for plug in statuses} == {"desk", "spare"}
    detail = client.get("/api/plugs/desk/status").json()
    assert detail == statuses[0]
    assert detail["power_watts"] == 0 and detail["voltage"] == 230
    assert detail["connection_ok"]
    health = client.get("/api/health").json()
    assert health["status"] == "ok" and health["connected_plugs"] == 2
    assert client.get("/api/plugs/unknown/status").status_code == 404


def test_control_checks_action_and_reports_per_plug_failure(client, monitor):
    _, network, _ = monitor
    endpoint = "/api/plugs/desk/control"
    invalid = client.post(endpoint, json={"action": "sensitive-sample"})
    assert invalid.status_code == 400
    assert "sensitive-sample" not in invalid.text
    assert client.post(endpoint, json={"action": "on"}).json() == {
        "plug_id": "desk",
        "action": "on",
        "is_on": True,
    }
    assert client.post(endpoint, json={"action": "off"}).json()["is_on"] is False
    assert (
        client.post("/api/plugs/missing/control", json={"action": "on"}).status_code
        == 404
    )
    network.plugs["desk.local"].online = False
    failed = client.post(endpoint, json={"action": "on"})
    assert (
        failed.status_code == 500
        and failed.json()["detail"] == "Could not turn smart plug on"
    )
    assert client.post("/api/plugs/spare/control", json={"action": "on"}).is_success
    assert client.get("/api/health").json()["status"] == "degraded"


def test_control_is_rate_limited_per_plug(client):
    for _ in range(5):
        assert client.post("/api/plugs/desk/control", json={"action": "on"}).is_success
    assert (
        client.post("/api/plugs/desk/control", json={"action": "on"}).status_code == 429
    )
    assert client.post("/api/plugs/spare/control", json={"action": "on"}).is_success
