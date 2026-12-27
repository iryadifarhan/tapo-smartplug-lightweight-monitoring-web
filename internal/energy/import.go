package energy

import (
	"bytes"
	"context"
	"database/sql"
	"errors"
	"fmt"
	"io"
	"math"
	"math/big"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/shakinm/xlsReader/xls"
	"github.com/shakinm/xlsReader/xls/record"
	_ "modernc.org/sqlite"
)

type Bucket struct {
	Start, End time.Time
	KWh        string
}

type Sheet struct {
	Kind    string
	End     time.Time
	Buckets []Bucket
}

const exportTime = "2006/01/02 15:04:05"

func ParseWorkbook(input io.Reader, zone *time.Location) (sheets []Sheet, err error) {
	const maxBytes = 1 << 20
	data, err := io.ReadAll(io.LimitReader(input, maxBytes+1))
	if err != nil {
		return nil, err
	}
	if len(data) > maxBytes {
		return nil, errors.New("workbook exceeds the 1 MiB import limit")
	}
	if !bytes.HasPrefix(data, []byte{0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1}) {
		return nil, errors.New("expected a binary .xls energy export")
	}
	defer func() {
		if recover() != nil {
			sheets, err = nil, errors.New("invalid binary .xls workbook")
		}
	}()
	workbook, err := xls.OpenReader(bytes.NewReader(data))
	if err != nil {
		return nil, err
	}
	count := 0
	for _, sheet := range workbook.GetSheets() {
		var kind, layout string
		var step time.Duration
		switch sheet.GetName() {
		case "Hari":
			kind, layout, step = "hour", exportTime, time.Hour
		case "Bulan":
			kind, layout, step = "day", "2006/01/02", 24*time.Hour
		default:
			continue
		}
		parsed, err := readSheet(&sheet, kind, layout, step, zone)
		if err != nil {
			return nil, fmt.Errorf("sheet %q: %w", sheet.GetName(), err)
		}
		count += len(parsed.Buckets)
		sheets = append(sheets, parsed)
	}
	if count == 0 {
		return nil, errors.New("no hourly or daily kWh totals found in Hari or Bulan")
	}
	return sheets, nil
}

func readSheet(sheet *xls.Sheet, kind, layout string, step time.Duration, zone *time.Location) (Sheet, error) {
	const energyHeader = "Penggunaan Energi (kWh)"
	count := sheet.GetNumberRows()
	if count < 1 || count > 10_000 {
		return Sheet{}, errors.New("unsupported size or layout")
	}
	header, err := sheet.GetRow(0)
	if err != nil {
		return Sheet{}, err
	}
	left, err := header.GetCol(0)
	if err != nil {
		return Sheet{}, err
	}
	right, err := header.GetCol(1)
	if err != nil || right.GetString() != energyHeader {
		return Sheet{}, fmt.Errorf("must contain %s", energyHeader)
	}
	rawStart, rawEnd, ok := strings.Cut(left.GetString(), " - ")
	first, firstErr := time.Parse(exportTime, rawStart)
	last, lastErr := time.Parse(exportTime, rawEnd)
	if !ok || firstErr != nil || lastErr != nil || !last.After(first) {
		return Sheet{}, errors.New("invalid export range")
	}
	end, err := localUTC(last, zone)
	if err != nil {
		return Sheet{}, err
	}
	parsed := Sheet{Kind: kind, End: end}
	seen := make(map[time.Time]bool)
	for i := 1; i < count; i++ {
		row, err := sheet.GetRow(i)
		if err != nil {
			continue
		}
		date, _ := row.GetCol(0)
		amount, _ := row.GetCol(1)
		rawDate, rawAmount := date.GetString(), amount.GetString()
		missing := rawAmount == "" || rawAmount == "/"
		if rawDate == "" && missing {
			continue
		}
		local, err := time.Parse(layout, rawDate)
		if err != nil || seen[local] || local.Minute() != 0 || local.Second() != 0 ||
			local.Before(first) || local.After(last) {
			return Sheet{}, fmt.Errorf("row %d: invalid, duplicate, or out-of-range interval", i+1)
		}
		seen[local] = true
		if missing {
			continue
		}
		switch amount.(type) {
		case *record.Number, *record.Rk:
		default:
			return Sheet{}, fmt.Errorf("row %d: expected a kWh number", i+1)
		}
		kwh := amount.GetFloat64()
		if math.IsNaN(kwh) || math.IsInf(kwh, 0) || kwh < 0 {
			return Sheet{}, fmt.Errorf("row %d: invalid kWh amount", i+1)
		}
		until := local.Add(step)
		if until.After(last) {
			until = last
		}
		if until.Equal(local) && kwh == 0 {
			continue
		}
		if !until.After(local) {
			return Sheet{}, fmt.Errorf("row %d: empty interval with usage", i+1)
		}
		startUTC, err := localUTC(local, zone)
		if err != nil {
			return Sheet{}, err
		}
		endUTC, err := localUTC(until, zone)
		if err != nil {
			return Sheet{}, err
		}
		parsed.Buckets = append(parsed.Buckets, Bucket{Start: startUTC, End: endUTC, KWh: floatText(kwh)})
	}
	sort.Slice(parsed.Buckets, func(i, j int) bool { return parsed.Buckets[i].Start.Before(parsed.Buckets[j].Start) })
	return parsed, nil
}

func localUTC(wall time.Time, zone *time.Location) (time.Time, error) {
	candidate := time.Date(wall.Year(), wall.Month(), wall.Day(), wall.Hour(), wall.Minute(), wall.Second(), 0, zone)
	if candidate.Format(exportTime) == wall.Format(exportTime) {
		_, offset := candidate.Zone()
		for _, nearby := range []time.Time{candidate.Add(-24 * time.Hour), candidate.Add(24 * time.Hour)} {
			_, other := nearby.Zone()
			if other != offset && candidate.Add(time.Duration(offset-other)*time.Second).Format(exportTime) == wall.Format(exportTime) {
				return time.Time{}, fmt.Errorf("ambiguous export time %s in %s", wall.Format(exportTime), zone)
			}
		}
		return candidate.UTC(), nil
	}
	return time.Time{}, fmt.Errorf("nonexistent export time %s in %s", wall.Format(exportTime), zone)
}

func openDB(path, mode string) (*sql.DB, error) {
	abs, err := filepath.Abs(path)
	if err != nil {
		return nil, err
	}
	name := filepath.ToSlash(abs)
	if !strings.HasPrefix(name, "/") {
		name = "/" + name
	}
	uri := url.URL{Scheme: "file", Path: name}
	query := url.Values{"mode": {mode}, "_pragma": {"busy_timeout(5000)"}}
	if mode != "ro" {
		query.Set("_txlock", "immediate")
	}
	uri.RawQuery = query.Encode()
	db, err := sql.Open("sqlite", uri.String())
	return db, err
}

func SaveImport(ctx context.Context, path, id, zone string, sheets []Sheet) (int64, error) {
	if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
		return 0, err
	}
	db, err := openDB(path, "rwc")
	if err != nil {
		return 0, err
	}
	defer db.Close()
	tx, err := db.BeginTx(ctx, nil)
	if err != nil {
		return 0, err
	}
	defer tx.Rollback()
	for _, statement := range []string{
		`CREATE TABLE IF NOT EXISTS source_zones (plug_id TEXT PRIMARY KEY, zone TEXT NOT NULL)`,
		`CREATE TABLE IF NOT EXISTS energy_buckets (plug_id TEXT NOT NULL, kind TEXT NOT NULL,
start_utc TEXT NOT NULL, end_utc TEXT NOT NULL, kwh TEXT NOT NULL, export_end TEXT NOT NULL,
PRIMARY KEY (plug_id, kind, start_utc))`,
	} {
		if _, err := tx.ExecContext(ctx, statement); err != nil {
			return 0, err
		}
	}
	if _, err := tx.ExecContext(ctx, "INSERT OR IGNORE INTO source_zones VALUES (?, ?)", id, zone); err != nil {
		return 0, err
	}
	var saved string
	if err := tx.QueryRowContext(ctx, "SELECT zone FROM source_zones WHERE plug_id = ?", id).Scan(&saved); err != nil {
		return 0, err
	}
	if saved != zone {
		return 0, fmt.Errorf("plug %q already has imports in %s", id, saved)
	}
	statement, err := tx.PrepareContext(ctx, `INSERT INTO energy_buckets VALUES (?, ?, ?, ?, ?, ?)
ON CONFLICT (plug_id, kind, start_utc) DO UPDATE SET end_utc = excluded.end_utc,
kwh = excluded.kwh, export_end = excluded.export_end WHERE excluded.export_end > energy_buckets.export_end`)
	if err != nil {
		return 0, err
	}
	defer statement.Close()
	var changed int64
	for _, sheet := range sheets {
		for _, bucket := range sheet.Buckets {
			result, err := statement.ExecContext(ctx, id, sheet.Kind, stamp(bucket.Start), stamp(bucket.End), bucket.KWh, stamp(sheet.End))
			if err != nil {
				return 0, err
			}
			rows, err := result.RowsAffected()
			if err != nil {
				return 0, err
			}
			changed += rows
		}
	}
	return changed, tx.Commit()
}

func imported(ctx context.Context, path, id string, start, end time.Time) ([]Bucket, error) {
	if _, err := os.Stat(path); errors.Is(err, os.ErrNotExist) {
		return nil, nil
	} else if err != nil {
		return nil, err
	}
	db, err := openDB(path, "ro")
	if err != nil {
		return nil, err
	}
	defer db.Close()
	var found string
	if err := db.QueryRowContext(ctx, "SELECT name FROM sqlite_master WHERE type='table' AND name='energy_buckets'").Scan(&found); errors.Is(err, sql.ErrNoRows) {
		return nil, nil
	} else if err != nil {
		return nil, err
	}
	rows, err := db.QueryContext(ctx, `SELECT kind, start_utc, end_utc, kwh FROM energy_buckets
WHERE plug_id = ? AND start_utc >= ? AND start_utc < ? AND end_utc <= ? ORDER BY start_utc`,
		id, stamp(start), stamp(end), stamp(end))
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var hours, days []Bucket
	for rows.Next() {
		var kind, first, last string
		var b Bucket
		if err := rows.Scan(&kind, &first, &last, &b.KWh); err != nil {
			return nil, err
		}
		b.Start, err = time.Parse(time.RFC3339Nano, first)
		if err != nil {
			return nil, err
		}
		b.End, err = time.Parse(time.RFC3339Nano, last)
		if err != nil || !b.Start.Before(b.End) {
			return nil, errors.New("invalid saved energy interval")
		}
		if kwh, ok := decimal(b.KWh); !ok || kwh.Sign() < 0 {
			return nil, errors.New("invalid saved kWh")
		}
		switch kind {
		case "hour":
			hours = append(hours, b)
		case "day":
			days = append(days, b)
		}
	}
	return selectBuckets(hours, days), rows.Err()
}

func selectBuckets(hours, days []Bucket) []Bucket {
	var selected []Bucket
	index := 0
	for _, day := range days {
		for index < len(hours) && !hours[index].End.After(day.Start) {
			selected = append(selected, hours[index])
			index++
		}
		first, covered := index, day.Start
		for index < len(hours) && hours[index].Start.Before(day.End) {
			hour := hours[index]
			if !hour.Start.After(covered) && hour.End.After(covered) {
				covered = hour.End
			}
			index++
		}
		if covered.Before(day.End) {
			selected = append(selected, day)
		} else {
			selected = append(selected, hours[first:index]...)
		}
	}
	return append(selected, hours[index:]...)
}

func Summarize(sheets []Sheet) ([]Bucket, *big.Rat, int, int) {
	var hours, days []Bucket
	for _, sheet := range sheets {
		if sheet.Kind == "hour" {
			hours = append(hours, sheet.Buckets...)
		} else {
			days = append(days, sheet.Buckets...)
		}
	}
	selected := selectBuckets(hours, days)
	total := new(big.Rat)
	for _, b := range selected {
		kwh, _ := decimal(b.KWh)
		total.Add(total, kwh)
	}
	return selected, total, len(hours), len(days)
}

func Import(ctx context.Context, path, id string, source io.Reader, zone *time.Location, dryRun bool) ([]Sheet, int64, error) {
	sheets, err := ParseWorkbook(source, zone)
	if err != nil || dryRun {
		return sheets, 0, err
	}
	changed, err := SaveImport(ctx, path, id, zone.String(), sheets)
	return sheets, changed, err
}

func decimal(value string) (*big.Rat, bool) {
	watts, err := strconv.ParseFloat(value, 64)
	if err != nil || math.IsNaN(watts) || math.IsInf(watts, 0) {
		return nil, false
	}
	number, ok := new(big.Rat).SetString(value)
	return number, ok && (watts != 0 || number.Sign() == 0)
}
