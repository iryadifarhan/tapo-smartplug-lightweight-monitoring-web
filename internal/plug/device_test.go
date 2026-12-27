package plug

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"testing"
	"time"
)

type scriptedSession func(context.Context, string, json.RawMessage, any) error

func (s scriptedSession) ExecuteMethod(ctx context.Context, method string, params json.RawMessage, result any) error {
	return s(ctx, method, params, result)
}

func TestPollReauthenticatesOnceAndPreservesMeasuredZero(t *testing.T) {
	connections := 0
	device := &Device{connect: func(context.Context) (session, error) {
		connections++
		return scriptedSession(func(_ context.Context, method string, _ json.RawMessage, result any) error {
			if connections == 1 {
				return errors.New("request exited with failed status: 403, simulated rejection")
			}
			switch method {
			case "get_device_info":
				return json.Unmarshal([]byte(`{"error_code":0,"result":{"device_on":false}}`), result)
			case "get_emeter_data":
				return json.Unmarshal([]byte(`{"error_code":0,"result":{"power_mw":0,"voltage_mv":230123}}`), result)
			default:
				t.Fatalf("unexpected method %s", method)
				return nil
			}
		}), nil
	}}
	reading, err := device.Poll(t.Context())
	if err != nil || connections != 2 || reading.Power == nil || *reading.Power != 0 ||
		reading.Current != nil || reading.Voltage == nil || *reading.Voltage != 230.123 {
		t.Fatalf("reading=%+v connects=%d err=%v", reading, connections, err)
	}
}

func TestPersistent403StopsAfterOneReconnect(t *testing.T) {
	connections := 0
	device := &Device{connect: func(context.Context) (session, error) {
		connections++
		return scriptedSession(func(context.Context, string, json.RawMessage, any) error {
			return errors.New("request exited with failed status: 403, simulated rejection")
		}), nil
	}}
	if _, err := device.Poll(t.Context()); !errors.Is(err, errSessionRejected) || connections != 2 {
		t.Fatalf("connects=%d err=%v", connections, err)
	}
}

type fakeUnit struct {
	poll func(context.Context) (Reading, error)
	set  func(context.Context, bool) error
}

func (u fakeUnit) Poll(ctx context.Context) (Reading, error) { return u.poll(ctx) }
func (u fakeUnit) Set(ctx context.Context, on bool) error    { return u.set(ctx, on) }

func TestUncertainWriteUsesReadbackWithoutSecondCommand(t *testing.T) {
	on, writes, reads := false, 0, 0
	unit := fakeUnit{
		poll: func(context.Context) (Reading, error) {
			reads++
			return Reading{On: on}, nil
		},
		set: func(_ context.Context, state bool) error {
			writes++
			on = state
			return errUncertainWrite
		},
	}
	m := NewManager([]Definition{{ID: "desk"}}, time.Second, func(Definition) Unit { return unit }, quiet(), nil)
	if result, err := m.Control(t.Context(), "desk", "on"); err != nil || !result.On || writes != 1 || reads != 2 {
		t.Fatalf("result=%+v writes=%d reads=%d err=%v", result, writes, reads, err)
	}
}

func TestUnavailablePlugDoesNotBlockOtherWorkers(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	good := make(chan struct{}, 1)
	blocked := make(chan struct{}, 1)
	m := NewManager([]Definition{{ID: "bad"}, {ID: "good"}}, time.Second, func(def Definition) Unit {
		return fakeUnit{poll: func(ctx context.Context) (Reading, error) {
			if def.ID == "bad" {
				blocked <- struct{}{}
				<-ctx.Done()
				return Reading{}, ctx.Err()
			}
			good <- struct{}{}
			return Reading{}, nil
		}}
	}, quiet(), nil)
	done := make(chan struct{})
	go func() { m.Run(ctx); close(done) }()
	deadline := time.After(time.Second)
	for _, started := range []chan struct{}{blocked, good} {
		select {
		case <-started:
		case <-deadline:
			t.Fatal("a plug worker failed to start independently")
		}
	}
	cancel()
	<-done
}

func quiet() *slog.Logger { return slog.New(slog.NewTextHandler(io.Discard, nil)) }
