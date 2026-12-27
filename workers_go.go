package main

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"net/http"
	"sync"
	"time"

	"smart-plug-monitor/internal/energy"
	"smart-plug-monitor/internal/plug"
)

type notification struct {
	Event     string    `json:"event"`
	ID        string    `json:"plug_id"`
	Name      string    `json:"name"`
	On        bool      `json:"is_on"`
	Timestamp time.Time `json:"timestamp"`
}

type notifier struct {
	mu    sync.Mutex
	seen  map[string]bool
	queue chan notification
}

func (n *notifier) observe(status plug.Status, log *slog.Logger) {
	if !status.Connected {
		return
	}
	n.mu.Lock()
	defer n.mu.Unlock()
	previous, seen := n.seen[status.ID]
	n.seen[status.ID] = status.On
	if seen && previous != status.On {
		event := notification{"plug_state_changed", status.ID, status.Name, status.On, time.Now().UTC()}
		select {
		case n.queue <- event:
		default:
			log.Warn("Webhook queue is full", "plug_id", status.ID)
		}
	}
}

func (n *notifier) run(ctx context.Context, destination string, log *slog.Logger) {
	transport := &http.Transport{}
	defer transport.CloseIdleConnections()
	client := &http.Client{
		Transport: transport, Timeout: 3 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	for {
		select {
		case <-ctx.Done():
			return
		case event := <-n.queue:
			data, _ := json.Marshal(event)
			request, err := http.NewRequestWithContext(ctx, http.MethodPost, destination, bytes.NewReader(data))
			if err != nil {
				log.Warn("Webhook request failed")
				continue
			}
			request.Header.Set("Content-Type", "application/json")
			response, err := client.Do(request)
			if err != nil {
				if ctx.Err() == nil {
					log.Warn("Webhook delivery failed")
				}
				continue
			}
			response.Body.Close()
			if response.StatusCode < 200 || response.StatusCode >= 300 {
				log.Warn("Webhook rejected notification", "status", response.StatusCode)
			}
		}
	}
}

func runSchedules(ctx context.Context, cfg settings, manager *plug.Manager, log *slog.Logger) {
	completed := make(map[int]bool)
	day := ""
	for ctx.Err() == nil {
		now := time.Now().In(cfg.zone)
		key := now.Format(time.DateOnly)
		if key != day {
			clear(completed)
			day = key
		}
		applySchedules(ctx, now, cfg.Schedules, completed, manager, log)
		timer := time.NewTimer(time.Until(now.Truncate(time.Minute).Add(time.Minute)))
		select {
		case <-ctx.Done():
			timer.Stop()
			return
		case <-timer.C:
		}
	}
}

func applySchedules(ctx context.Context, now time.Time, rules []schedule, completed map[int]bool, manager *plug.Manager, log *slog.Logger) {
	var running sync.WaitGroup
	for i, rule := range rules {
		if completed[i] || !scheduleDue(rule, now) {
			continue
		}
		completed[i] = true
		status, _ := manager.Status(rule.ID)
		if status.Connected && status.On == (rule.Action == "on") {
			continue
		}
		running.Go(func() {
			if _, err := manager.Control(ctx, rule.ID, rule.Action); err != nil {
				log.Warn("Scheduled command did not complete", "plug_id", rule.ID, "action", rule.Action, "issue", err)
			}
		})
	}
	running.Wait()
}

func scheduleDue(rule schedule, local time.Time) bool {
	if rule.At != local.Format("15:04") {
		return false
	}
	weekday := (int(local.Weekday()) + 6) % 7
	for _, day := range rule.Weekdays {
		if day == weekday {
			return true
		}
	}
	return false
}

func recordHistory(ctx context.Context, history *energy.History, manager *plug.Manager, log *slog.Logger) {
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	for ctx.Err() == nil {
		if err := history.Record(time.Now(), manager.List()); err != nil {
			log.Warn("Unable to store power readings")
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}
