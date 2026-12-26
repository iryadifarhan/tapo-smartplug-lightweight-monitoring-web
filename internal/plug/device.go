package plug

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"

	tapo "github.com/tess1o/tapo-go"
)

var (
	errSessionRejected = errors.New("device rejected the session with HTTP 403")
	errUncertainWrite  = errors.New("relay command did not return a usable acknowledgment")
)

type session interface {
	ExecuteMethod(context.Context, string, json.RawMessage, any) error
}

// Device operations are serialized by the manager for each plug.
type Device struct {
	connect func(context.Context) (session, error)
	current session
}

type Reading struct {
	On           bool
	Power        *float64
	Voltage      *float64
	Current      *float64
	TotalEnergy  *float64
	ReportedIP   *string
	SSID         *string
	RelayOnSince *time.Time
}

func NewDevice(address, username, password string, client *http.Client) *Device {
	return &Device{connect: func(ctx context.Context) (opened session, err error) {
		defer func() {
			if recover() != nil {
				err = errors.New("library could not process the handshake response")
			}
		}()
		plug, err := tapo.NewSmartPlug(ctx, address, username, password, tapo.Options{
			HttpClient:  client,
			RetryConfig: &tapo.RetryConfig{RetryCount: 0},
		})
		if err != nil {
			return nil, errors.New("KLAP connection or authentication failed")
		}
		return plug, nil
	}}
}

func NewClient() *http.Client {
	dialer := &net.Dialer{Timeout: 2 * time.Second}
	return &http.Client{
		Transport: &http.Transport{
			DialContext: func(ctx context.Context, _, address string) (net.Conn, error) {
				return dialer.DialContext(ctx, "tcp4", address)
			},
			ResponseHeaderTimeout: 2 * time.Second,
			IdleConnTimeout:       30 * time.Second,
		},
		Timeout: 3 * time.Second,
		CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
}

func (d *Device) ensureSession(ctx context.Context) error {
	if d.current != nil {
		return nil
	}
	var err error
	d.current, err = d.connect(ctx)
	return err
}

func (d *Device) Poll(ctx context.Context) (Reading, error) {
	if err := d.ensureSession(ctx); err != nil {
		return Reading{}, err
	}
	reading, err := d.read(ctx)
	if errors.Is(err, errSessionRejected) {
		d.current = nil
		if err := d.ensureSession(ctx); err != nil {
			return Reading{}, err
		}
		reading, err = d.read(ctx)
	}
	if err != nil {
		d.current = nil
	}
	return reading, err
}

func (d *Device) Set(ctx context.Context, on bool) error {
	if err := d.ensureSession(ctx); err != nil {
		return err
	}
	reply, err := call[struct{}](ctx, d.current, "set_device_info", json.RawMessage(fmt.Sprintf(`{"device_on":%t}`, on)))
	if err != nil || reply.ErrorCode == nil {
		d.current = nil
		return errUncertainWrite
	}
	return nil
}

type envelope[T any] struct {
	Result    *T   `json:"result"`
	ErrorCode *int `json:"error_code"`
}

func call[T any](ctx context.Context, s session, name string, params json.RawMessage) (reply envelope[T], err error) {
	defer func() {
		if recover() != nil {
			err = fmt.Errorf("%s: malformed device response", name)
		}
	}()
	if err := s.ExecuteMethod(ctx, name, params, &reply); err != nil {
		if strings.HasPrefix(err.Error(), "request exited with failed status: 403,") {
			return reply, fmt.Errorf("%s: %w", name, errSessionRejected)
		}
		return reply, fmt.Errorf("%s: no usable response", name)
	}
	if reply.ErrorCode != nil && *reply.ErrorCode != 0 {
		return reply, fmt.Errorf("%s: device error %d", name, *reply.ErrorCode)
	}
	return reply, nil
}

func read[T any](ctx context.Context, s session, name string) (T, error) {
	reply, err := call[T](ctx, s, name, nil)
	if err == nil && reply.Result == nil {
		err = fmt.Errorf("%s: missing device result", name)
	}
	if err != nil {
		var zero T
		return zero, err
	}
	return *reply.Result, nil
}

func (d *Device) read(ctx context.Context) (Reading, error) {
	info, err := read[struct {
		On     *bool   `json:"device_on"`
		OnTime *int64  `json:"on_time"`
		IP     *string `json:"ip"`
		SSID   *string `json:"ssid"`
	}](ctx, d.current, "get_device_info")
	if err != nil {
		return Reading{}, err
	}
	if info.On == nil {
		return Reading{}, errors.New("device response omitted relay state")
	}
	result := Reading{On: *info.On, ReportedIP: info.IP}
	if info.SSID != nil {
		decoded, err := base64.StdEncoding.DecodeString(*info.SSID)
		if raw := string(decoded); err == nil && utf8.Valid(decoded) && strings.TrimSpace(raw) != "" &&
			!strings.EqualFold(raw, "unknown") && !strings.EqualFold(raw, "none") {
			result.SSID = &raw
		}
	}
	if result.On && info.OnTime != nil && *info.OnTime >= 0 && *info.OnTime <= int64((1<<63-1)/time.Second) {
		since := time.Now().UTC().Add(-time.Duration(*info.OnTime) * time.Second)
		result.RelayOnSince = &since
	}

	meter, err := read[struct {
		Power   *float64 `json:"power_mw"`
		Voltage *float64 `json:"voltage_mv"`
		Current *float64 `json:"current_ma"`
	}](ctx, d.current, "get_emeter_data")
	if errors.Is(err, errSessionRejected) {
		return Reading{}, err
	}
	result.Power, result.Voltage, result.Current = milli(meter.Power), milli(meter.Voltage), milli(meter.Current)
	if result.Power != nil {
		return result, nil
	}
	type powerResponse struct {
		Power *float64 `json:"current_power"`
	}
	usage, err := read[powerResponse](ctx, d.current, "get_energy_usage")
	if errors.Is(err, errSessionRejected) {
		return Reading{}, err
	}
	result.Power = milli(usage.Power)
	if result.Power == nil {
		live, err := read[powerResponse](ctx, d.current, "get_current_power")
		if errors.Is(err, errSessionRejected) {
			return Reading{}, err
		}
		result.Power = live.Power
	}
	return result, ctx.Err()
}

func milli(value *float64) *float64 {
	if value == nil {
		return nil
	}
	result := *value / 1000
	return &result
}
