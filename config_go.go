package main

import (
	"errors"
	"fmt"
	"log/slog"
	"math"
	"net/netip"
	"net/url"
	"os"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"

	"github.com/joho/godotenv"
	"go.yaml.in/yaml/v3"
	"golang.org/x/text/cases"

	"smart-plug-monitor/internal/plug"
)

type plugConfig struct {
	Name string
	IP   string
	Type *string
}

type schedule struct {
	ID       string `yaml:"plug_id"`
	At       string
	Action   string
	Weekdays []int
}

type webAuth struct{ username, password string }

type settings struct {
	Plugs              []plugConfig `yaml:"smart_plugs"`
	Seconds            float64      `yaml:"polling_interval"`
	Port               int          `yaml:"web_port"`
	LogLevel           string       `yaml:"log_level"`
	LogDirectory       string       `yaml:"log_directory"`
	DataDirectory      string       `yaml:"data_directory"`
	History            bool         `yaml:"energy_history"`
	ScheduleZone       string       `yaml:"schedule_timezone"`
	Schedules          []schedule
	zone               *time.Location
	devices            []plug.Definition
	username, password string
	auth               webAuth
	webhook            *url.URL
}

var hostLabel = regexp.MustCompile(`^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$`)

func loadSettings() (settings, error) {
	cfg := settings{Seconds: 10, Port: 8080, LogLevel: "INFO", LogDirectory: "logs", DataDirectory: "data", ScheduleZone: "UTC"}
	env, err := readDotenv()
	if err != nil {
		return cfg, err
	}
	for _, item := range os.Environ() {
		if key, value, ok := strings.Cut(item, "="); ok {
			env[key] = value
		}
	}
	path := env["CONFIG_FILE"]
	if path == "" {
		path = "config/settings.yaml"
	}
	raw, err := os.ReadFile(path)
	switch {
	case errors.Is(err, os.ErrNotExist) && env["CONFIG_FILE"] != "":
		return cfg, errors.New("Selected configuration file was not found")
	case err != nil && !errors.Is(err, os.ErrNotExist):
		return cfg, errors.New("Unable to read the settings file")
	case err == nil:
		if err := yaml.Unmarshal(raw, &cfg); err != nil {
			return cfg, errors.New("Invalid YAML in settings file")
		}
	}
	cfg.username, cfg.password = env["TAPO_USERNAME"], env["TAPO_PASSWORD"]
	cfg.auth = webAuth{env["WEB_AUTH_USERNAME"], env["WEB_AUTH_PASSWORD"]}
	for key, dst := range map[string]*string{
		"LOG_LEVEL": &cfg.LogLevel, "LOG_DIR": &cfg.LogDirectory,
		"DATA_DIR": &cfg.DataDirectory, "SCHEDULE_TIMEZONE": &cfg.ScheduleZone,
	} {
		if value, ok := env[key]; ok {
			*dst = value
		}
	}
	if value, ok := env["SMART_PLUGS"]; ok {
		cfg.Plugs = nil
		if err := yaml.Unmarshal([]byte(value), &cfg.Plugs); err != nil {
			return cfg, errors.New("Invalid YAML in SMART_PLUGS")
		}
	}
	if value, ok := env["POLLING_INTERVAL"]; ok {
		cfg.Seconds, err = strconv.ParseFloat(strings.TrimSpace(value), 64)
		if err != nil {
			return cfg, errors.New("Invalid application setting: polling_interval")
		}
	}
	if value, ok := env["WEB_PORT"]; ok {
		cfg.Port, err = strconv.Atoi(strings.TrimSpace(value))
		if err != nil {
			return cfg, errors.New("Invalid application setting: web_port")
		}
	}
	if value, ok := env["ENERGY_HISTORY"]; ok {
		switch strings.ToLower(strings.TrimSpace(value)) {
		case "true", "1", "t", "yes", "y", "on":
			cfg.History = true
		case "false", "0", "f", "no", "n", "off":
			cfg.History = false
		default:
			return cfg, errors.New("Invalid application setting: energy_history")
		}
	}
	if value := env["WEBHOOK_URL"]; value != "" {
		cfg.webhook, err = url.Parse(value)
		if err != nil || (cfg.webhook.Scheme != "http" && cfg.webhook.Scheme != "https") ||
			cfg.webhook.Hostname() == "" || cfg.webhook.User != nil || cfg.webhook.Fragment != "" ||
			cfg.webhook.Port() == "0" {
			return cfg, errors.New("WEBHOOK_URL must be an absolute HTTP(S) URL")
		}
	}
	err = cfg.validate()
	return cfg, err
}

func readDotenv() (map[string]string, error) {
	raw, err := os.ReadFile(".env")
	if errors.Is(err, os.ErrNotExist) {
		return make(map[string]string), nil
	}
	if err != nil {
		return nil, errors.New("Unable to read .env")
	}
	// Unlike Compose interpolation, direct Python execution reads literal dotenv values.
	text, marker := string(raw), "\ue000"
	for strings.Contains(text, marker) {
		marker += "\ue000"
	}
	values, err := godotenv.Unmarshal(strings.ReplaceAll(text, "$", marker))
	if err != nil {
		return nil, errors.New("Invalid .env settings")
	}
	for key, value := range values {
		values[key] = strings.ReplaceAll(value, marker, "$")
	}
	return values, nil
}

func (cfg *settings) validate() error {
	if math.IsNaN(cfg.Seconds) || cfg.Seconds <= 0 || cfg.Seconds > 10 || cfg.interval() <= 0 {
		return errors.New("polling_interval must be between 0 and 10 seconds (exclusive of 0)")
	}
	if cfg.Port < 1 || cfg.Port > 65535 {
		return errors.New("web_port must be between 1 and 65535")
	}
	switch strings.ToUpper(cfg.LogLevel) {
	case "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL":
	default:
		return errors.New("log_level must be DEBUG, INFO, WARNING, ERROR, or CRITICAL")
	}
	if len(cfg.Plugs) != 0 && (strings.TrimSpace(cfg.username) == "" || cfg.password == "") {
		return errors.New("Set TAPO_USERNAME and TAPO_PASSWORD for configured plugs")
	}
	if (cfg.auth != webAuth{}) && (strings.TrimSpace(cfg.auth.username) == "" ||
		strings.Contains(cfg.auth.username, ":") || cfg.auth.password == "") {
		return errors.New("Set both WEB_AUTH_USERNAME and WEB_AUTH_PASSWORD")
	}
	if cfg.LogDirectory == "" {
		cfg.LogDirectory = "logs"
	}
	if cfg.DataDirectory == "" {
		cfg.DataDirectory = "data"
	}
	cfg.zone, _ = time.LoadLocation(cfg.ScheduleZone)
	if cfg.zone == nil {
		return errors.New("schedule_timezone must be an IANA time zone")
	}
	used := make(map[string]bool)
	for i, p := range cfg.Plugs {
		if strings.TrimSpace(p.Name) == "" {
			return fmt.Errorf("smart_plugs.%d.name must not be blank", i)
		}
		if p.Type != nil && *p.Type != "p115" {
			return fmt.Errorf("smart_plugs.%d.type must be p115", i)
		}
		if !validHost(p.IP) {
			return fmt.Errorf("smart_plugs.%d.ip must be an IPv4 address or hostname", i)
		}
		parts := strings.FieldsFunc(cases.Fold().String(p.Name), func(r rune) bool {
			return !unicode.IsLetter(r) && !unicode.IsNumber(r)
		})
		base := strings.Join(parts, "-")
		if base == "" {
			base = "plug"
		}
		id := base
		for suffix := 2; used[id]; suffix++ {
			id = fmt.Sprintf("%s-%d", base, suffix)
		}
		used[id] = true
		cfg.devices = append(cfg.devices, plug.Definition{ID: id, Name: p.Name, Address: p.IP})
	}
	slots := make(map[string]bool)
	for i := range cfg.Schedules {
		rule := &cfg.Schedules[i]
		if !used[rule.ID] {
			return fmt.Errorf("schedules.%d.plug_id must refer to a configured plug", i)
		}
		at, err := time.Parse("15:04", rule.At)
		if err != nil || at.Format("15:04") != rule.At {
			return fmt.Errorf("schedules.%d.at must use local HH:MM time", i)
		}
		if rule.Action != "on" && rule.Action != "off" {
			return fmt.Errorf("Invalid application setting: schedules.%d.action", i)
		}
		if rule.Weekdays == nil {
			rule.Weekdays = []int{0, 1, 2, 3, 4, 5, 6}
		}
		if len(rule.Weekdays) == 0 {
			return fmt.Errorf("schedules.%d.weekdays must contain values from 0 to 6", i)
		}
		seenDays := make(map[int]bool)
		for _, day := range rule.Weekdays {
			if day < 0 || day > 6 {
				return fmt.Errorf("schedules.%d.weekdays must contain values from 0 to 6", i)
			}
			if seenDays[day] {
				continue
			}
			seenDays[day] = true
			key := fmt.Sprintf("%s/%s/%d", rule.ID, rule.At, day)
			if slots[key] {
				return fmt.Errorf("schedules.%d overlaps another schedule for the same plug", i)
			}
			slots[key] = true
		}
	}
	return nil
}

func validHost(host string) bool {
	if ip, err := netip.ParseAddr(host); err == nil {
		return ip.Is4()
	}
	host = strings.TrimSuffix(host, ".")
	if len(host) == 0 || len(host) > 253 || strings.Trim(host, "0123456789.") == "" {
		return false
	}
	for _, label := range strings.Split(host, ".") {
		if !hostLabel.MatchString(label) {
			return false
		}
	}
	return true
}

func (cfg settings) interval() time.Duration {
	return time.Duration(cfg.Seconds * float64(time.Second))
}

func (cfg settings) level() slog.Level {
	switch strings.ToUpper(cfg.LogLevel) {
	case "DEBUG":
		return slog.LevelDebug
	case "WARNING":
		return slog.LevelWarn
	case "ERROR":
		return slog.LevelError
	case "CRITICAL":
		return slog.LevelError + 4
	default:
		return slog.LevelInfo
	}
}
