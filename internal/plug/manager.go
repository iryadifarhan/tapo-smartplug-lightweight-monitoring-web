package plug

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"sync"
	"time"
)

type Definition struct {
	ID, Name, Address string
}

type Status struct {
	ID                string     `json:"plug_id"`
	Name              string     `json:"name"`
	On                bool       `json:"is_on"`
	Power             float64    `json:"power_watts"`
	Voltage           *float64   `json:"voltage"`
	Current           *float64   `json:"current"`
	TotalEnergy       *float64   `json:"total_energy"`
	Updated           time.Time  `json:"last_update"`
	Connected         bool       `json:"connection_ok"`
	PowerAvailable    *bool      `json:"power_available"`
	ConfiguredAddress string     `json:"configured_address"`
	ReportedIP        *string    `json:"reported_ip"`
	SSID              *string    `json:"wifi_ssid"`
	RelayOnSince      *time.Time `json:"relay_on_since"`
}

type ControlResult struct {
	ID     string `json:"plug_id"`
	Action string `json:"action"`
	On     bool   `json:"is_on"`
}

type Unit interface {
	Poll(context.Context) (Reading, error)
	Set(context.Context, bool) error
}

type connection struct {
	op     sync.Mutex
	mu     sync.RWMutex
	status Status
	unit   Unit
}

type Manager struct {
	byID     map[string]*connection
	order    []*connection
	interval time.Duration
	logger   *slog.Logger
	observe  func(Status)
}

func NewManager(definitions []Definition, interval time.Duration, makeUnit func(Definition) Unit, logger *slog.Logger, observe func(Status)) *Manager {
	m := &Manager{byID: make(map[string]*connection, len(definitions)), interval: interval, logger: logger, observe: observe}
	for _, d := range definitions {
		c := &connection{unit: makeUnit(d), status: Status{
			ID: d.ID, Name: d.Name, ConfiguredAddress: d.Address, Updated: clockNow(),
		}}
		m.byID[d.ID] = c
		m.order = append(m.order, c)
	}
	return m
}

func (m *Manager) Run(ctx context.Context) {
	var workers sync.WaitGroup
	for _, c := range m.order {
		workers.Go(func() { m.runPlug(ctx, c) })
	}
	workers.Wait()
}

func (m *Manager) runPlug(ctx context.Context, c *connection) {
	var delay time.Duration
	for ctx.Err() == nil {
		start := time.Now()
		c.op.Lock()
		err := m.refresh(ctx, c)
		c.op.Unlock()
		if err == nil {
			delay = 0
		} else if ctx.Err() == nil {
			delay = min(30*time.Second, max(m.interval, 2*delay))
			m.logger.Warn("Poll failed", "plug_id", c.status.ID, "issue", err, "reconnect_in", delay.String())
		}
		wait := max(m.interval-time.Since(start), delay)
		timer := time.NewTimer(wait)
		select {
		case <-ctx.Done():
			timer.Stop()
			return
		case <-timer.C:
		}
	}
}

func (m *Manager) refresh(ctx context.Context, c *connection) error {
	pollCtx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	reading, err := c.unit.Poll(pollCtx)
	if err != nil {
		m.change(c, func(s *Status) { s.Connected = false })
		return err
	}
	m.change(c, func(s *Status) {
		s.On, s.Voltage, s.Current = reading.On, reading.Voltage, reading.Current
		s.TotalEnergy = reading.TotalEnergy
		s.ReportedIP, s.SSID, s.RelayOnSince = reading.ReportedIP, reading.SSID, reading.RelayOnSince
		s.Power, s.Updated, s.Connected = 0, clockNow(), true
		available := reading.Power != nil
		s.PowerAvailable = &available
		if available {
			s.Power = *reading.Power
		}
	})
	return nil
}

func (m *Manager) change(c *connection, update func(*Status)) {
	c.mu.Lock()
	previous := c.status
	update(&c.status)
	current := c.status
	c.mu.Unlock()
	if m.observe != nil && (current.Connected != previous.Connected || current.On != previous.On) {
		m.observe(current)
	}
}

func (c *connection) snapshot() Status {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return c.status
}

func (m *Manager) List() []Status {
	result := make([]Status, 0, len(m.order))
	for _, c := range m.order {
		result = append(result, c.snapshot())
	}
	return result
}

func (m *Manager) Status(id string) (Status, bool) {
	c, ok := m.byID[id]
	if !ok {
		return Status{}, false
	}
	return c.snapshot(), true
}

func (m *Manager) Control(ctx context.Context, id, action string) (ControlResult, error) {
	c, ok := m.byID[id]
	if !ok {
		return ControlResult{}, errors.New("Smart plug not found")
	}
	c.op.Lock()
	defer c.op.Unlock()
	if ctx.Err() != nil || (!c.snapshot().Connected && m.refresh(ctx, c) != nil) {
		return ControlResult{}, errors.New("Smart plug is unavailable")
	}
	on := action == "on"
	result := ControlResult{ID: id, Action: action, On: on}
	command, cancel := context.WithTimeout(ctx, 5*time.Second)
	err := c.unit.Set(command, on)
	cancel()
	if err == nil {
		m.change(c, func(s *Status) {
			s.On = on
			s.RelayOnSince = nil
		})
		return result, nil
	}
	if errors.Is(err, errUncertainWrite) {
		if m.refresh(ctx, c) == nil && c.snapshot().On == on {
			return result, nil
		}
	} else {
		m.change(c, func(s *Status) { s.Connected = false })
	}
	return ControlResult{}, fmt.Errorf("Could not turn smart plug %s", action)
}

func clockNow() time.Time {
	return time.Now().UTC().Truncate(time.Microsecond)
}
