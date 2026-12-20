def test_live_socket_broadcasts_updated_power_to_each_client(client, monitor):
    app, _, _ = monitor
    with client.websocket_connect("/ws/updates") as first:
        with client.websocket_connect("/ws/updates") as second:
            for socket in (first, second):
                initial = {
                    status["plug_id"]: status
                    for status in [socket.receive_json(), socket.receive_json()]
                }
                assert initial["desk"]["power_watts"] == 0
            assert client.post(
                "/api/plugs/desk/control", json={"action": "on"}
            ).is_success
            assert client.portal is not None
            client.portal.call(app.state.plug_manager.refresh_all)
            for socket in (first, second):
                socket.send_text("next update")
                active = socket.receive_json()
                while active["plug_id"] != "desk" or active["power_watts"] == 0:
                    active = socket.receive_json()
                assert active["is_on"] and active["power_watts"] == 42.5


def test_reload_updates_existing_clients_and_preserves_last_valid_config(
    client, monitor
):
    _, network, settings_file = monitor
    with client.websocket_connect("/ws/updates") as socket:
        socket.receive_json()
        socket.receive_json()
        settings_file.write_text("polling_interval: 55\n", encoding="utf-8")
        rejected = client.post("/api/config/reload")
        assert (
            rejected.status_code == 400
            and "polling_interval" in rejected.json()["detail"]
        )
        assert len(client.get("/api/plugs").json()) == 2

        settings_file.write_text(
            "smart_plugs: [{name: Spare, ip: spare.local}]\n", encoding="utf-8"
        )
        assert client.post("/api/config/reload").json() == {"configured_plugs": 1}
        socket.send_text("next update")
        assert socket.receive_json() == {"event": "configuration_changed"}
        assert [plug["plug_id"] for plug in client.get("/api/plugs").json()] == [
            "spare"
        ]
        assert network.plugs["desk.local"].disconnects == 1
