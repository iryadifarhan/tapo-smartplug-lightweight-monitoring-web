package energy

import (
	"bytes"
	"encoding/json"
	"math/big"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"testing"
	"time"

	"smart-plug-monitor/internal/plug"
)

var fixtureDir = filepath.Join("..", "..", "tests", "fixtures", "go-migration")

func TestPythonEstimateAndRecordedHistoryFixtures(t *testing.T) {
	var expected map[string]json.RawMessage
	raw, err := os.ReadFile(filepath.Join(fixtureDir, "contract.json"))
	if err != nil || json.Unmarshal(raw, &expected) != nil {
		t.Fatalf("read fixture: %v", err)
	}
	assertBody := func(key string, result any) {
		t.Helper()
		got, err := json.Marshal(result)
		var fixture struct{ Body json.RawMessage }
		var decoded, want any
		if err != nil || json.Unmarshal(got, &decoded) != nil || json.Unmarshal(expected[key], &fixture) != nil || json.Unmarshal(fixture.Body, &want) != nil ||
			!reflect.DeepEqual(decoded, want) {
			t.Fatalf("%s: got %s, want %s (err=%v)", key, got, fixture.Body, err)
		}
	}
	end := time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC)
	history := NewHistory(fixtureDir)
	rate, err := ReadTariff(filepath.Join(fixtureDir, "electricity-tariff.json"))
	if err != nil {
		t.Fatal(err)
	}
	for id, fixture := range map[string]string{"desk": "partial_imported", "spare": "insufficient"} {
		got, err := EstimateCost(t.Context(), history, filepath.Join(fixtureDir, "imported-energy.sqlite3"), id, "daily", end, rate)
		if err != nil {
			t.Fatal(err)
		}
		assertBody(fixture, got)
	}
	stats, err := history.Statistics("desk", end, 24)
	if err != nil {
		t.Fatal(err)
	}
	assertBody("energy", stats)
	var output bytes.Buffer
	if err := history.Export(&output, "desk", end, 24); err != nil {
		t.Fatal(err)
	}
	assertBody("recorded_csv", output.String())
}

func TestImportDryRunIdempotencyAndPythonReadback(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "imported-energy.sqlite3")
	data, err := os.ReadFile(filepath.Join(fixtureDir, "valid.xls"))
	if err != nil {
		t.Fatal(err)
	}
	for i, check := range []struct {
		dry  bool
		want int64
	}{{true, 0}, {false, 2}, {false, 0}} {
		sheets, changed, err := Import(t.Context(), path, "desk", bytes.NewReader(data), time.UTC, check.dry)
		if err != nil || changed != check.want || len(sheets) != 1 {
			t.Fatalf("run %d: sheets=%d changed=%d err=%v", i, len(sheets), changed, err)
		}
		if check.dry {
			if _, err := os.Stat(path); !os.IsNotExist(err) {
				t.Fatalf("dry run changed storage: %v", err)
			}
		}
	}
	bad, err := os.ReadFile(filepath.Join(fixtureDir, "invalid.xls"))
	if err != nil {
		t.Fatal(err)
	}
	if _, _, err := Import(t.Context(), path, "desk", bytes.NewReader(bad), time.UTC, false); err == nil {
		t.Fatal("invalid workbook was accepted")
	}
	if err := WriteTariff(filepath.Join(dir, "electricity-tariff.json"), big.NewRat(150025, 100)); err != nil {
		t.Fatal(err)
	}
	at := time.Date(2026, 1, 2, 11, 0, 0, 0, time.UTC)
	history := NewHistory(dir)
	if err := history.Record(at, []plug.Status{{ID: "desk", Connected: true, Power: 23, Updated: at}}); err != nil {
		t.Fatal(err)
	}
	reopened, err := NewHistory(dir).Statistics("desk", at, 24)
	if err != nil || reopened.Count != 1 {
		t.Fatalf("reopen: %+v, %v", reopened, err)
	}
	if python := os.Getenv("GO_TEST_PYTHON"); python != "" {
		command := exec.Command(python, "-c", `
import csv
import json
import sqlite3
import sys
from pathlib import Path
from decimal import Decimal

p = Path(sys.argv[1])
db = sqlite3.connect((p / "imported-energy.sqlite3").as_uri() + "?mode=ro", uri=True)
with db:
    rows = db.execute(
        "SELECT kind, start_utc, end_utc, kwh FROM energy_buckets "
        "WHERE plug_id = ? ORDER BY start_utc", ("desk",)
    ).fetchall()
    assert db.execute("SELECT plug_id, zone FROM source_zones").fetchall() == [("desk", "UTC")]
db.close()
assert [(kind, start, end, Decimal(kwh)) for kind, start, end, kwh in rows] == [
    ("hour", "2026-01-02T08:00:00+00:00", "2026-01-02T09:00:00+00:00", Decimal(".125")),
    ("hour", "2026-01-02T09:00:00+00:00", "2026-01-02T10:00:00+00:00", Decimal("0")),
]
assert json.loads((p / "electricity-tariff.json").read_text()) == {"tariff_idr_per_kwh": "1500.25"}
with (p / "power-2026-01-02.csv").open(newline="") as source:
    assert list(csv.reader(source)) == [["2026-01-02T11:00:00+00:00", "desk", "23.0"]]
`, dir)
		if out, err := command.CombinedOutput(); err != nil {
			t.Fatalf("Python readback: %v\n%s", err, out)
		}
	}
}

func TestFailedTariffWriteCanBeRetried(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "electricity-tariff.json")
	if err := os.Mkdir(path, 0755); err != nil {
		t.Fatal(err)
	}
	if err := WriteTariff(path, big.NewRat(1, 1)); err == nil {
		t.Fatal("expected a directory to block the write")
	}
	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) != 1 {
		t.Fatalf("temporary file left behind: %v %v", entries, err)
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	if err := WriteTariff(path, big.NewRat(3, 2)); err != nil {
		t.Fatal(err)
	}
	if value, err := ReadTariff(path); err != nil || value.FloatString(2) != "1.50" {
		t.Fatalf("value=%v err=%v", value, err)
	}
}
