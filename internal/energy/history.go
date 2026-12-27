package energy

import (
	"bytes"
	"encoding/csv"
	"errors"
	"io"
	"math"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"smart-plug-monitor/internal/plug"
)

const (
	MaxHours      = 168
	retentionDays = 31
	maxGap        = 20 * time.Second
)

type History struct {
	dir    string
	mu     sync.RWMutex
	latest map[string]time.Time
	pruned time.Time
}

func NewHistory(dir string) *History {
	return &History{dir: dir, latest: make(map[string]time.Time)}
}

type Sample struct {
	At    time.Time `json:"timestamp"`
	Watts float64   `json:"power_watts"`
}

type Statistics struct {
	Count   int      `json:"sample_count"`
	Average *float64 `json:"average_watts"`
	Peak    *float64 `json:"peak_watts"`
	KWh     float64  `json:"estimated_kwh"`
	Recent  []Sample `json:"recent_samples"`
}

func stamp(t time.Time) string {
	t = t.UTC().Truncate(time.Microsecond)
	if t.Nanosecond() == 0 {
		return t.Format("2006-01-02T15:04:05-07:00")
	}
	return t.Format("2006-01-02T15:04:05.000000-07:00")
}

func floatText(value float64) string {
	text := strconv.FormatFloat(value, 'g', -1, 64)
	if !strings.ContainsAny(text, ".e") {
		text += ".0"
	}
	return text
}

func utcDay(t time.Time) time.Time { return t.UTC().Truncate(24 * time.Hour) }

func (h *History) path(day time.Time) string {
	return filepath.Join(h.dir, "power-"+day.Format(time.DateOnly)+".csv")
}

func (h *History) Record(now time.Time, statuses []plug.Status) error {
	h.mu.Lock()
	defer h.mu.Unlock()
	if err := os.MkdirAll(h.dir, 0755); err != nil {
		return err
	}
	today := utcDay(now)
	if today != h.pruned {
		if err := h.prune(today); err != nil {
			return err
		}
		h.pruned = today
	}
	rows := make(map[time.Time][]plug.Status)
	for _, s := range statuses {
		if s.Connected && !math.IsNaN(s.Power) && !math.IsInf(s.Power, 0) && s.Updated.After(h.latest[s.ID]) {
			day := utcDay(s.Updated)
			rows[day] = append(rows[day], s)
		}
	}
	for day, batch := range rows {
		var buffer bytes.Buffer
		writer := csv.NewWriter(&buffer)
		writer.UseCRLF = true
		for _, s := range batch {
			if err := writer.Write([]string{stamp(s.Updated), s.ID, floatText(s.Power)}); err != nil {
				return err
			}
		}
		writer.Flush()
		if err := writer.Error(); err != nil {
			return err
		}
		if err := appendBlock(h.path(day), buffer.Bytes()); err != nil {
			return err
		}
		for _, s := range batch {
			h.latest[s.ID] = s.Updated
		}
	}
	return nil
}

func appendBlock(path string, data []byte) error {
	file, err := os.OpenFile(path, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0644)
	if err != nil {
		return err
	}
	defer file.Close()
	before, err := file.Stat()
	if err != nil {
		return err
	}
	if _, err := file.Write(data); err != nil {
		return errors.Join(err, file.Truncate(before.Size()))
	}
	return nil
}

func (h *History) prune(today time.Time) error {
	entries, err := os.ReadDir(h.dir)
	if err != nil {
		return err
	}
	earliest := today.AddDate(0, 0, -retentionDays)
	for _, entry := range entries {
		name := entry.Name()
		if entry.IsDir() || !strings.HasPrefix(name, "power-") || !strings.HasSuffix(name, ".csv") {
			continue
		}
		day, err := time.Parse(time.DateOnly, strings.TrimSuffix(strings.TrimPrefix(name, "power-"), ".csv"))
		if err == nil && day.Before(earliest) {
			if err := os.Remove(filepath.Join(h.dir, name)); err != nil && !errors.Is(err, os.ErrNotExist) {
				return err
			}
		}
	}
	return nil
}

func (h *History) rows(id string, first, last time.Time, consume func(time.Time, string) error) error {
	h.mu.RLock()
	defer h.mu.RUnlock()
	for day := utcDay(first); !day.After(last); day = day.AddDate(0, 0, 1) {
		file, err := os.Open(h.path(day))
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			return err
		}
		reader := csv.NewReader(file)
		reader.FieldsPerRecord = -1
		for {
			row, err := reader.Read()
			if err == io.EOF {
				break
			}
			if err != nil {
				file.Close()
				return err
			}
			if len(row) == 3 && row[1] == id {
				at, err := time.Parse(time.RFC3339Nano, row[0])
				if err == nil && !at.Before(first) && !at.After(last) {
					if err := consume(at, row[2]); err != nil {
						file.Close()
						return err
					}
				}
			}
		}
		file.Close()
	}
	return nil
}

func (h *History) samples(id string, now time.Time, hours int, consume func(Sample) error) error {
	return h.rows(id, now.Add(-time.Duration(hours)*time.Hour), now, func(at time.Time, text string) error {
		watts, err := strconv.ParseFloat(text, 64)
		if err == nil && !math.IsNaN(watts) && !math.IsInf(watts, 0) {
			return consume(Sample{At: at, Watts: watts})
		}
		return nil
	})
}

func (h *History) Statistics(id string, now time.Time, hours int) (Statistics, error) {
	result := Statistics{Recent: make([]Sample, 0, 60)}
	var total, previousWatts float64
	var previous time.Time
	err := h.samples(id, now, hours, func(s Sample) error {
		if elapsed := s.At.Sub(previous); elapsed > 0 && elapsed <= maxGap {
			result.KWh += previousWatts * elapsed.Seconds()
		}
		previous, previousWatts = s.At, s.Watts
		total += s.Watts
		result.Count++
		if result.Peak == nil || s.Watts > *result.Peak {
			result.Peak = &s.Watts
		}
		if len(result.Recent) == 60 {
			copy(result.Recent, result.Recent[1:])
			result.Recent[59] = s
		} else {
			result.Recent = append(result.Recent, s)
		}
		return nil
	})
	result.KWh /= 3_600_000
	if result.Count > 0 {
		average := total / float64(result.Count)
		result.Average = &average
	}
	return result, err
}

func (h *History) Export(dst io.Writer, id string, now time.Time, hours int) error {
	out := csv.NewWriter(dst)
	out.UseCRLF = true
	if err := out.Write([]string{"timestamp", "plug_id", "power_watts"}); err != nil {
		return err
	}
	err := h.samples(id, now, hours, func(s Sample) error {
		return out.Write([]string{stamp(s.At), id, floatText(s.Watts)})
	})
	out.Flush()
	return errors.Join(err, out.Error())
}
