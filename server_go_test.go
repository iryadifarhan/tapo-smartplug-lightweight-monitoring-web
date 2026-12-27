package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/coder/websocket"
	"github.com/coder/websocket/wsjson"

	"smart-plug-monitor/internal/energy"
	"smart-plug-monitor/internal/plug"
)

var testData = filepath.Join("tests", "fixtures", "go-migration")

type simulatedPlug struct {
	on      atomic.Bool
	offline atomic.Bool
	missing bool
}

func (p *simulatedPlug) Poll(context.Context) (plug.Reading, error) {
	if p.offline.Load() {
		return plug.Reading{}, errors.New("simulated disconnected plug")
	}
	var watts, voltage, total float64 = 0, 230, 0
	on := p.on.Load()
	if p.missing {
		return plug.Reading{On: on}, nil
	}
	if on {
		watts = 42.5
	}
	current := watts / voltage
	return plug.Reading{On: on, Power: &watts, Current: &current, Voltage: &voltage, TotalEnergy: &total}, nil
}

func (p *simulatedPlug) Set(_ context.Context, state bool) error {
	p.on.Store(state)
	return nil
}

func testApplication(t *testing.T, auth webAuth) (*application, *simulatedPlug, settings) {
	t.Helper()
	cfg := settings{
		Seconds: 0.1, LogDirectory: t.TempDir(), LogLevel: "ERROR", auth: auth,
		devices: []plug.Definition{{ID: "desk", Name: "Desk", Address: "desk.test"}, {ID: "spare", Name: "Spare", Address: "spare.test"}},
	}
	desk := &simulatedPlug{}
	app, err := newApplication(t.Context(), cfg, testData, func(_ settings, def plug.Definition) plug.Unit {
		if def.ID == "desk" {
			return desk
		}
		return &simulatedPlug{missing: true}
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(app.Close)
	app.now = func() time.Time { return time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC) }
	app.state.history = energy.NewHistory(testData)
	until(t, func() bool {
		rows := app.current().manager.List()
		return rows[0].Connected && rows[1].Connected
	})
	return app, desk, cfg
}

func TestPythonHTTPAndWebSocketContract(t *testing.T) {
	auth := webAuth{"fixture-user", "fixture-password"}
	app, desk, cfg := testApplication(t, auth)
	server := httptest.NewServer(app.handler())
	defer server.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 8*time.Second)
	defer cancel()
	contents, err := os.ReadFile(filepath.Join(testData, "contract.json"))
	if err != nil {
		t.Fatal(err)
	}
	var expected map[string]json.RawMessage
	if err := json.Unmarshal(contents, &expected); err != nil {
		t.Fatal(err)
	}
	type scenario struct {
		key, method, path, body string
		auth, foreign           bool
	}
	assertHTTP := func(test scenario) {
		t.Helper()
		req, err := http.NewRequestWithContext(ctx, test.method, server.URL+test.path, strings.NewReader(test.body))
		if err != nil {
			t.Fatal(err)
		}
		if test.auth {
			req.SetBasicAuth(auth.username, auth.password)
		}
		if test.foreign {
			req.Header.Set("Origin", "https://elsewhere.test")
		}
		res, err := server.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		defer res.Body.Close()
		var fixture struct {
			Status  int
			Headers map[string]string
			Body    json.RawMessage
		}
		if err := json.Unmarshal(expected[test.key], &fixture); err != nil {
			t.Fatal(err)
		}
		if res.StatusCode != fixture.Status {
			t.Fatalf("%s: status=%d want=%d", test.key, res.StatusCode, fixture.Status)
		}
		for name, value := range fixture.Headers {
			if res.Header.Get(name) != value {
				t.Fatalf("%s: header %s = %q", test.key, name, res.Header.Get(name))
			}
		}
		body, err := io.ReadAll(res.Body)
		if err != nil {
			t.Fatal(err)
		}
		if test.key == "recorded_csv" {
			body, _ = json.Marshal(string(body))
		}
		assertJSON(t, test.key, body, fixture.Body)
	}
	for _, test := range []scenario{
		{"auth_required", "GET", "/api/plugs", "", false, false},
		{"health", "GET", "/api/health", "", false, false},
		{"snapshot", "GET", "/api/plugs", "", true, false},
		{"bad_origin", "POST", "/api/plugs/desk/control", `{"action":"on"}`, true, true},
		{"bad_action", "POST", "/api/plugs/desk/control", `{"action":"toggle"}`, true, false},
		{"missing", "GET", "/api/plugs/missing/status", "", true, false},
		{"tariff", "GET", "/api/electricity/tariff", "", true, false},
		{"partial_imported", "GET", "/api/plugs/desk/electricity-estimate", "", true, false},
		{"insufficient", "GET", "/api/plugs/spare/electricity-estimate", "", true, false},
		{"recorded_csv", "GET", "/api/plugs/desk/energy.csv", "", true, false},
		{"energy", "GET", "/api/plugs/desk/energy", "", true, false},
		{"bad_hours", "GET", "/api/plugs/desk/energy?hours=169", "", true, false},
	} {
		assertHTTP(test)
	}

	dummy, _ := http.NewRequest("GET", server.URL, nil)
	dummy.SetBasicAuth(auth.username, auth.password)
	address := "ws" + strings.TrimPrefix(server.URL, "http") + "/ws/updates"
	socket, _, err := websocket.Dial(ctx, address, &websocket.DialOptions{HTTPHeader: dummy.Header})
	if err != nil {
		t.Fatal(err)
	}
	defer socket.CloseNow()
	initial := make([]json.RawMessage, 2)
	for i := range initial {
		if err := wsjson.Read(ctx, socket, &initial[i]); err != nil {
			t.Fatal(err)
		}
	}
	got, _ := json.Marshal(initial)
	assertJSON(t, "ws_initial", got, expected["ws_initial"])
	assertHTTP(scenario{"control", "POST", "/api/plugs/desk/control", `{"action":"on"}`, true, false})
	for {
		var message json.RawMessage
		if err := wsjson.Read(ctx, socket, &message); err != nil {
			t.Fatal(err)
		}
		if bytes.Contains(message, []byte(`"power_watts":42.5`)) {
			assertJSON(t, "ws_changed", message, expected["ws_changed"])
			break
		}
	}
	desk.offline.Store(true)
	until(t, func() bool { s, _ := app.current().manager.Status("desk"); return !s.Connected })
	assertHTTP(scenario{"stale", "GET", "/api/plugs/desk/status", "", true, false})
	assertHTTP(scenario{"degraded", "GET", "/api/health", "", false, false})

	app.load = func() (settings, error) {
		return settings{}, errors.New("polling_interval must be between 0 and 10 seconds (exclusive of 0)")
	}
	assertHTTP(scenario{"reload_rejected", "POST", "/api/config/reload", "", true, false})
	cfg.devices = cfg.devices[1:]
	app.load = func() (settings, error) { return cfg, nil }
	assertHTTP(scenario{"reload", "POST", "/api/config/reload", "", true, false})
	for {
		var message json.RawMessage
		if err := wsjson.Read(ctx, socket, &message); err != nil {
			t.Fatal(err)
		}
		if bytes.Contains(message, []byte("configuration_changed")) {
			assertJSON(t, "ws_reload", message, expected["ws_reload"])
			break
		}
	}
	assertHTTP(scenario{"history_disabled", "GET", "/api/plugs/spare/energy", "", true, false})
	dummy.Header.Set("Origin", "https://elsewhere.test")
	if forbidden, response, err := websocket.Dial(ctx, address, &websocket.DialOptions{HTTPHeader: dummy.Header}); err == nil || response == nil || response.StatusCode != 403 {
		if forbidden != nil {
			forbidden.CloseNow()
		}
		t.Fatalf("cross-origin websocket: response=%v err=%v", response, err)
	}
}

func assertJSON(t *testing.T, name string, got, want []byte) {
	t.Helper()
	var observed, expected any
	if json.Unmarshal(got, &observed) != nil || json.Unmarshal(want, &expected) != nil ||
		!reflect.DeepEqual(normalizeJSON(observed), expected) {
		t.Fatalf("%s: got %s; want %s", name, got, want)
	}
}

func normalizeJSON(input any) any {
	switch value := input.(type) {
	case []any:
		for i := range value {
			value[i] = normalizeJSON(value[i])
		}
	case map[string]any:
		for key, item := range value {
			switch key {
			case "last_update":
				value[key] = "<timestamp>"
			case "uptime_seconds":
				value[key] = float64(0)
			default:
				value[key] = normalizeJSON(item)
			}
		}
	}
	return input
}

func until(t *testing.T, condition func() bool) {
	t.Helper()
	for end := time.Now().Add(3 * time.Second); time.Now().Before(end); time.Sleep(10 * time.Millisecond) {
		if condition() {
			return
		}
	}
	t.Fatal("timed out waiting for simulated monitor")
}

func TestGoDashboardInBrowser(t *testing.T) {
	python := os.Getenv("GO_TEST_PYTHON")
	if python == "" {
		t.Skip("set GO_TEST_PYTHON to a Python with Playwright installed")
	}
	app, desk, _ := testApplication(t, webAuth{})
	server := httptest.NewServer(app.handler())
	defer server.Close()
	for _, name := range []string{
		"test_browser_matches_api_and_displays_control_feedback", "test_dashboard_remains_operable_on_a_narrow_touch_screen",
	} {
		desk.on.Store(false)
		until(t, func() bool { status, _ := app.current().manager.Status("desk"); return status.Connected && !status.On })
		command := exec.CommandContext(t.Context(), python, filepath.Join("tests", "browser_checks.py"), server.URL, name)
		if out, err := command.CombinedOutput(); err != nil {
			t.Fatalf("%s: %v\n%s", name, err, out)
		}
	}
}

func TestControlRateLimitIsPerPlug(t *testing.T) {
	app, _, _ := testApplication(t, webAuth{})
	handler := app.handler()
	control := func(id string) int {
		request := httptest.NewRequest(http.MethodPost, "/api/plugs/"+id+"/control", strings.NewReader(`{"action":"on"}`))
		response := httptest.NewRecorder()
		handler.ServeHTTP(response, request)
		return response.Code
	}
	for i := 0; i < 5; i++ {
		if status := control("desk"); status != http.StatusOK {
			t.Fatalf("request %d: got HTTP %d", i+1, status)
		}
	}
	if status := control("desk"); status != http.StatusTooManyRequests {
		t.Fatalf("sixth request: got HTTP %d", status)
	}
	if status := control("spare"); status != http.StatusOK {
		t.Fatalf("independent plug: got HTTP %d", status)
	}
}

func TestGoScheduleAndWebhookWithSimulatedRelay(t *testing.T) {
	events := make(chan notification, 2)
	sink := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var event notification
		if r.Method != "POST" || json.NewDecoder(r.Body).Decode(&event) != nil {
			http.Error(w, "invalid notification", 400)
			return
		}
		events <- event
		w.WriteHeader(204)
	}))
	defer sink.Close()
	destination, err := url.Parse(sink.URL)
	if err != nil {
		t.Fatal(err)
	}
	relay := &simulatedPlug{}
	cfg := settings{
		Seconds: 0.05, LogDirectory: t.TempDir(), LogLevel: "ERROR", webhook: destination,
		devices: []plug.Definition{{ID: "desk", Name: "Desk"}},
	}
	app, err := newApplication(t.Context(), cfg, t.TempDir(), func(settings, plug.Definition) plug.Unit { return relay })
	if err != nil {
		t.Fatal(err)
	}
	defer app.Close()
	until(t, func() bool {
		status, _ := app.current().manager.Status("desk")
		return status.Connected
	})
	now := time.Date(2026, 1, 2, 11, 45, 0, 0, time.UTC)
	rules := []schedule{{ID: "desk", At: "11:45", Action: "on", Weekdays: []int{4}}}
	completed := make(map[int]bool)
	applySchedules(t.Context(), now, rules, completed, app.current().manager, app.log)
	select {
	case event := <-events:
		if !relay.on.Load() || event.Event != "plug_state_changed" || event.ID != "desk" || !event.On {
			t.Fatalf("unexpected event: %+v", event)
		}
	case <-time.After(3 * time.Second):
		t.Fatal("scheduled relay transition did not produce a webhook")
	}
	relay.on.Store(false)
	until(t, func() bool { s, _ := app.current().manager.Status("desk"); return !s.On })
	applySchedules(t.Context(), now.Add(time.Second), rules, completed, app.current().manager, app.log)
	if relay.on.Load() {
		t.Fatal("same schedule ran twice in the same minute")
	}
}
