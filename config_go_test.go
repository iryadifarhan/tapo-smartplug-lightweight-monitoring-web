package main

import (
	"os"
	"testing"
	"time"
)

func TestConfigPrecedenceAndExplicitReload(t *testing.T) {
	t.Chdir(t.TempDir())
	t.Setenv("CONFIG_FILE", "settings.yaml")
	t.Setenv("SMART_PLUGS", "[{name: Desk Lamp, ip: desk.test}, {name: Desk Lamp, ip: spare.test}]")
	t.Setenv("TAPO_USERNAME", "fixture-user")
	t.Setenv("POLLING_INTERVAL", "2.5")
	if value, set := os.LookupEnv("WEB_PORT"); set {
		t.Setenv("WEB_PORT", value)
		if err := os.Unsetenv("WEB_PORT"); err != nil {
			t.Fatal(err)
		}
	}
	write := func(path, data string) {
		t.Helper()
		if err := os.WriteFile(path, []byte(data), 0600); err != nil {
			t.Fatal(err)
		}
	}
	write(".env", "TAPO_PASSWORD=fixture-$pass\nPOLLING_INTERVAL=5\nWEB_PORT=8181\n")
	write("settings.yaml", "polling_interval: 8\nweb_port: 8282\n")

	first, err := loadSettings()
	if err != nil {
		t.Fatal(err)
	}
	if first.interval() != 2500*time.Millisecond || first.Port != 8181 || first.password != "fixture-$pass" {
		t.Fatal("unexpected settings precedence or dotenv value")
	}
	if len(first.devices) != 2 || first.devices[0].ID != "desk-lamp" || first.devices[1].ID != "desk-lamp-2" {
		t.Fatalf("unexpected plug IDs: %+v", first.devices)
	}

	write(".env", "TAPO_PASSWORD=fixture-$pass\nPOLLING_INTERVAL=5\n")
	write("settings.yaml", "polling_interval: 8\nweb_port: 8383\n")
	second, err := loadSettings()
	if err != nil || second.Port != 8383 || first.Port != 8181 {
		t.Fatalf("configuration reload did not preserve the old snapshot: %v", err)
	}
}
