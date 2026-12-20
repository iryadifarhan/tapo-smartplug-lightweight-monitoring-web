import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from queue import Queue
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from src.config_manager import ConfigurationError, ConfigurationManager


def test_webhook_delivers_confirmed_and_observed_state_changes(monitor, monkeypatch):
    app, network, _ = monitor
    events = Queue()

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            events.put((self.path, self.headers["Content-Type"], json.loads(body)))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Receiver) as receiver:
        port = receiver.server_port
        monkeypatch.setenv("WEBHOOK_URL", f"http://127.0.0.1:{port}/events?source=test")
        thread = Thread(target=receiver.serve_forever, daemon=True)
        thread.start()
        try:
            with TestClient(app) as client:
                assert client.portal is not None
                client.portal.call(app.state.plug_manager.connect_all)
                assert events.empty()
                path = "/api/plugs/desk/control"
                assert client.post(path, json={"action": "on"}).is_success
                assert client.post(path, json={"action": "on"}).is_success
                endpoint, content_type, payload = events.get(timeout=3)
                assert endpoint == "/events?source=test"
                assert content_type == "application/json"
                assert payload["event"] == "plug_state_changed"
                assert payload["plug_id"] == "desk" and payload["is_on"] is True
                assert events.empty()

                network.plugs["desk.local"].is_on = False
                client.portal.call(app.state.plug_manager.refresh_all)
                assert events.get(timeout=3)[2]["is_on"] is False
                assert events.empty()
        finally:
            receiver.shutdown()
            thread.join(timeout=2)


def test_invalid_webhook_is_rejected_without_echoing_destination(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBHOOK_URL", "file:///sample-secret")
    with pytest.raises(ConfigurationError, match="WEBHOOK_URL") as error:
        ConfigurationManager(env_file=tmp_path / ".env").load()
    assert "sample-secret" not in str(error.value)
