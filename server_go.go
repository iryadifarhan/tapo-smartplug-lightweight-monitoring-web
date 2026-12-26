package main

import (
	"context"
	"crypto/subtle"
	"embed"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"log/slog"
	"net/http"
	"path/filepath"
	"reflect"
	"strconv"
	"sync"
	"time"

	"github.com/coder/websocket"
	"github.com/coder/websocket/wsjson"

	"smart-plug-monitor/internal/energy"
	"smart-plug-monitor/internal/plug"
)

//go:embed src/static tests/fixtures/go-migration/openapi.json
var frontend embed.FS

type runtimeState struct {
	manager   *plug.Manager
	history   *energy.History
	auth      webAuth
	cancel    context.CancelFunc
	done      chan struct{}
	controlMu sync.Mutex
	attempts  map[string][]time.Time
}

type application struct {
	ctx      context.Context
	mu       sync.RWMutex
	state    *runtimeState
	makeUnit func(settings, plug.Definition) plug.Unit
	load     func() (settings, error)
	now      func() time.Time
	started  time.Time
	dataRoot string
	scan     chan struct{}
	log      *slog.Logger
	level    *slog.LevelVar
	logFile  *logWriter
}

func newApplication(ctx context.Context, cfg settings, dataRoot string, factory func(settings, plug.Definition) plug.Unit) (*application, error) {
	file, err := newLog(filepath.Join(cfg.LogDirectory, "smart-plug-monitor.log"))
	if err != nil {
		return nil, err
	}
	level := new(slog.LevelVar)
	a := &application{
		ctx: ctx, started: time.Now(), now: time.Now, dataRoot: dataRoot, makeUnit: factory,
		load: loadSettings, scan: make(chan struct{}, 1), level: level, logFile: file, log: newLogger(file, level),
	}
	a.start(cfg)
	return a, nil
}

func (a *application) start(cfg settings) {
	a.level.Set(cfg.level())
	ctx, cancel := context.WithCancel(a.ctx)
	state := &runtimeState{auth: cfg.auth, cancel: cancel, done: make(chan struct{}), attempts: make(map[string][]time.Time)}
	var webhook *notifier
	var observe func(plug.Status)
	if cfg.webhook != nil {
		webhook = &notifier{seen: make(map[string]bool), queue: make(chan notification, 64)}
		observe = func(s plug.Status) { webhook.observe(s, a.log) }
	}
	state.manager = plug.NewManager(cfg.devices, cfg.interval(), func(p plug.Definition) plug.Unit {
		return a.makeUnit(cfg, p)
	}, a.log, observe)
	if cfg.History {
		state.history = energy.NewHistory(cfg.DataDirectory)
	}
	a.state = state
	history := state.history
	go func() {
		defer close(state.done)
		var running sync.WaitGroup
		running.Go(func() { state.manager.Run(ctx) })
		if history != nil {
			running.Go(func() { recordHistory(ctx, history, state.manager, a.log) })
		}
		if len(cfg.Schedules) > 0 {
			running.Go(func() { runSchedules(ctx, cfg, state.manager, a.log) })
		}
		if webhook != nil {
			running.Go(func() { webhook.run(ctx, cfg.webhook.String(), a.log) })
		}
		running.Wait()
	}()
	a.log.Info("Monitor started", "configured_plugs", len(cfg.devices))
}

func (a *application) Close() {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.state.cancel()
	<-a.state.done
	a.log.Info("Monitor stopped")
	a.logFile.Close()
}

func (a *application) current() *runtimeState {
	a.mu.RLock()
	defer a.mu.RUnlock()
	return a.state
}

func (a *application) handler() http.Handler {
	mux := http.NewServeMux()
	static, _ := fs.Sub(frontend, "src/static")
	mux.Handle("GET /static/", http.StripPrefix("/static/", http.FileServerFS(static)))
	mux.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {
		file, _ := static.Open("index.html")
		defer file.Close()
		if source, ok := file.(io.ReadSeeker); ok {
			http.ServeContent(w, r, "index.html", time.Time{}, source)
			return
		}
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		_, _ = io.Copy(w, file)
	})
	mux.HandleFunc("GET /openapi.json", func(w http.ResponseWriter, _ *http.Request) {
		data, _ := frontend.ReadFile("tests/fixtures/go-migration/openapi.json")
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write(data)
	})
	mux.HandleFunc("GET /docs", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		io.WriteString(w, `<!doctype html><html><head><title>Smart Plug Web Monitor - Swagger UI</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css"></head>
<body><div id="swagger-ui"></div><script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
<script>SwaggerUIBundle({url:'/openapi.json',dom_id:'#swagger-ui',deepLinking:true})</script></body></html>`)
	})
	mux.HandleFunc("GET /api/health", a.health)
	mux.HandleFunc("GET /api/logs", func(w http.ResponseWriter, _ *http.Request) {
		logs, err := a.logFile.recent()
		if err != nil {
			failure(w, 500, "Internal Server Error")
			return
		}
		send(w, 200, logs)
	})
	mux.HandleFunc("GET /api/plugs", func(w http.ResponseWriter, _ *http.Request) {
		send(w, 200, a.current().manager.List())
	})
	mux.HandleFunc("GET /api/plugs/{id}/status", func(w http.ResponseWriter, r *http.Request) {
		if status, ok := lookup(w, a.current(), r.PathValue("id")); ok {
			send(w, 200, status)
		}
	})
	mux.HandleFunc("GET /api/plugs/{id}/energy", a.history)
	mux.HandleFunc("GET /api/plugs/{id}/energy.csv", a.history)
	mux.HandleFunc("GET /api/plugs/{id}/electricity-estimate", a.estimate)
	mux.HandleFunc("GET /api/electricity/tariff", a.tariff)
	mux.HandleFunc("POST /api/electricity/tariff", a.tariff)
	mux.HandleFunc("POST /api/plugs/{id}/control", a.control)
	mux.HandleFunc("POST /api/config/reload", a.reload)
	mux.HandleFunc("GET /ws/updates", a.socket)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		auth := a.current().auth
		if r.URL.Path != "/api/health" && auth != (webAuth{}) {
			username, password, _ := r.BasicAuth()
			if subtle.ConstantTimeCompare([]byte(username), []byte(auth.username))&
				subtle.ConstantTimeCompare([]byte(password), []byte(auth.password)) != 1 {
				w.Header().Set("WWW-Authenticate", `Basic realm="Smart Plug Monitor", charset="UTF-8"`)
				w.Header().Set("Cache-Control", "no-store")
				failure(w, 401, "Authentication required")
				return
			}
			if r.Method == http.MethodPost && !sameOrigin(r) {
				failure(w, 403, "Origin not allowed")
				return
			}
		}
		mux.ServeHTTP(w, r)
	})
}

func sameOrigin(r *http.Request) bool {
	scheme := "http"
	if r.TLS != nil || r.Header.Get("X-Forwarded-Proto") == "https" && trustedProxy(r.RemoteAddr) {
		scheme = "https"
	}
	origin := r.Header.Get("Origin")
	return origin == "" || origin == scheme+"://"+r.Host
}

func trustedProxy(remote string) bool {
	return len(remote) >= 10 && remote[:10] == "127.0.0.1:" || len(remote) >= 6 && remote[:6] == "[::1]:"
}

func (a *application) health(w http.ResponseWriter, _ *http.Request) {
	statuses := a.current().manager.List()
	connected := 0
	for _, status := range statuses {
		if status.Connected {
			connected++
		}
	}
	state := "ok"
	if connected != len(statuses) {
		state = "degraded"
	}
	send(w, 200, map[string]any{
		"status": state, "configured_plugs": len(statuses), "connected_plugs": connected,
		"uptime_seconds": int64(time.Since(a.started).Seconds()),
	})
}

func lookup(w http.ResponseWriter, state *runtimeState, id string) (plug.Status, bool) {
	status, found := state.manager.Status(id)
	if !found {
		failure(w, 404, "Smart plug not found")
	}
	return status, found
}

func (a *application) history(w http.ResponseWriter, r *http.Request) {
	state := a.current()
	if state.history == nil {
		failure(w, 404, "Energy history is disabled")
		return
	}
	hours := 24
	if r.URL.Query().Has("hours") {
		var err error
		hours, err = strconv.Atoi(r.URL.Query().Get("hours"))
		if err != nil || hours < 1 || hours > energy.MaxHours {
			failure(w, 400, "Invalid request")
			return
		}
	}
	id := r.PathValue("id")
	if _, ok := lookup(w, state, id); !ok {
		return
	}
	if filepath.Ext(r.URL.Path) == ".csv" {
		w.Header().Set("Content-Type", "text/csv; charset=utf-8")
		w.Header().Set("Content-Disposition", `attachment; filename="energy-history.csv"`)
		if err := state.history.Export(w, id, a.now().UTC(), hours); err != nil {
			a.log.Warn("Unable to export history", "plug_id", id)
		}
		return
	}
	stats, err := state.history.Statistics(id, a.now().UTC(), hours)
	if err != nil {
		failure(w, 500, "Internal Server Error")
		return
	}
	send(w, 200, stats)
}

const tariffFile = "electricity-tariff.json"
const importFile = "imported-energy.sqlite3"

func (a *application) tariff(w http.ResponseWriter, r *http.Request) {
	file := filepath.Join(a.dataRoot, tariffFile)
	if r.Method == http.MethodPost {
		var body map[string]json.RawMessage
		var input string
		if !decode(w, r, &body) {
			return
		}
		if len(body) != 1 || json.Unmarshal(body["tariff_idr_per_kwh"], &input) != nil ||
			string(body["tariff_idr_per_kwh"]) == "null" {
			failure(w, 400, "Invalid request")
			return
		}
		rate, err := energy.ParseTariff(input)
		if err != nil {
			failure(w, 400, energy.TariffInputError)
			return
		}
		if err := energy.WriteTariff(file, rate); err != nil {
			failure(w, 503, "Tariff could not be saved. Try again.")
			return
		}
		w.Header().Set("Cache-Control", "no-store")
		send(w, 200, map[string]any{"tariff_idr_per_kwh": rate.FloatString(2)})
		return
	}
	rate, err := energy.ReadTariff(file)
	if err != nil {
		failure(w, 503, "Saved tariff is unavailable. Try again.")
		return
	}
	var display any
	if rate != nil {
		display = rate.FloatString(2)
	}
	w.Header().Set("Cache-Control", "no-store")
	send(w, 200, map[string]any{"tariff_idr_per_kwh": display})
}

func (a *application) estimate(w http.ResponseWriter, r *http.Request) {
	period := "daily"
	if r.URL.Query().Has("period") {
		period = r.URL.Query().Get("period")
	}
	if period != "daily" && period != "weekly" && period != "monthly" {
		failure(w, 400, "Invalid request")
		return
	}
	state, id := a.current(), r.PathValue("id")
	if _, ok := lookup(w, state, id); !ok {
		return
	}
	rate, err := energy.ReadTariff(filepath.Join(a.dataRoot, tariffFile))
	if err != nil {
		failure(w, 503, "Saved tariff is unavailable. Try again.")
		return
	}
	select {
	case a.scan <- struct{}{}:
		defer func() { <-a.scan }()
	default:
		failure(w, 503, "An estimate is loading. Try again shortly.")
		return
	}
	result, err := energy.EstimateCost(r.Context(), state.history, filepath.Join(a.dataRoot, importFile),
		id, period, a.now().UTC().Truncate(time.Microsecond), rate)
	if err != nil {
		failure(w, 503, "Recorded usage is unavailable. Try again.")
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	send(w, 200, result)
}

func (a *application) control(w http.ResponseWriter, r *http.Request) {
	var body struct {
		Action string `json:"action"`
	}
	if !decode(w, r, &body) {
		return
	}
	if body.Action != "on" && body.Action != "off" {
		failure(w, 400, "Invalid request")
		return
	}
	a.mu.RLock()
	defer a.mu.RUnlock()
	state, id := a.state, r.PathValue("id")
	if _, ok := lookup(w, state, id); !ok {
		return
	}
	if !state.allowAttempt(id, time.Now()) {
		failure(w, 429, "Too many control requests")
		return
	}
	result, err := state.manager.Control(r.Context(), id, body.Action)
	if err != nil {
		failure(w, 500, err.Error())
		return
	}
	send(w, 200, result)
}

func (s *runtimeState) allowAttempt(id string, now time.Time) bool {
	s.controlMu.Lock()
	defer s.controlMu.Unlock()
	attempts := s.attempts[id]
	for len(attempts) != 0 && now.Sub(attempts[0]) >= 10*time.Second {
		attempts = attempts[1:]
	}
	if len(attempts) >= 5 {
		return false
	}
	s.attempts[id] = append(attempts, now)
	return true
}

func (a *application) reload(w http.ResponseWriter, _ *http.Request) {
	a.mu.Lock()
	defer a.mu.Unlock()
	cfg, err := a.load()
	if err != nil {
		failure(w, 400, err.Error())
		return
	}
	a.state.cancel()
	<-a.state.done
	a.start(cfg)
	send(w, 200, map[string]int{"configured_plugs": len(cfg.devices)})
}

func (a *application) socket(w http.ResponseWriter, r *http.Request) {
	if !sameOrigin(r) {
		failure(w, 403, "Origin not allowed")
		return
	}
	auth := a.current().auth
	socket, err := websocket.Accept(w, r, &websocket.AcceptOptions{InsecureSkipVerify: true})
	if err != nil {
		return
	}
	defer socket.CloseNow()
	ctx, cancel := context.WithCancel(a.ctx)
	defer cancel()
	socket.SetReadLimit(1024)
	go func() {
		defer cancel()
		for {
			if _, _, err := socket.Read(ctx); err != nil {
				return
			}
		}
	}()
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	var previous map[string]plug.Status
	for ctx.Err() == nil {
		state := a.current()
		if state.auth != auth {
			socket.Close(websocket.StatusPolicyViolation, "")
			return
		}
		statuses := state.manager.List()
		current := make(map[string]plug.Status, len(statuses))
		changed := previous != nil && len(previous) != len(statuses)
		for _, status := range statuses {
			if _, found := previous[status.ID]; previous != nil && !found {
				changed = true
			}
			current[status.ID] = status
		}
		if changed && writeSocket(ctx, socket, map[string]string{"event": "configuration_changed"}) != nil {
			return
		}
		for _, status := range statuses {
			if before, found := previous[status.ID]; !found || !reflect.DeepEqual(before, status) {
				if err := writeSocket(ctx, socket, status); err != nil {
					return
				}
			}
		}
		previous = current
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

func writeSocket(ctx context.Context, socket *websocket.Conn, payload any) error {
	write, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	return wsjson.Write(write, socket, payload)
}

func decode(w http.ResponseWriter, r *http.Request, value any) bool {
	defer r.Body.Close()
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096))
	var extra any
	if err := decoder.Decode(value); err != nil || !errors.Is(decoder.Decode(&extra), io.EOF) {
		failure(w, 400, "Invalid request")
		return false
	}
	return true
}

func failure(w http.ResponseWriter, status int, detail string) {
	send(w, status, map[string]string{"detail": detail})
}

func send(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(body)
}
