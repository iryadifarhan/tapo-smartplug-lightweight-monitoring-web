package energy

import (
	"context"
	"errors"
	"math/big"
	"time"
)

type Estimate struct {
	Period          string    `json:"period"`
	Start           time.Time `json:"window_start"`
	End             time.Time `json:"window_end"`
	Status          string    `json:"data_status"`
	CoveredSeconds  float64   `json:"covered_seconds"`
	KWh             *float64  `json:"energy_kwh"`
	Tariff          *string   `json:"tariff_idr_per_kwh"`
	Cost            *big.Int  `json:"estimated_cost_idr"`
	ImportedSeconds float64   `json:"imported_seconds"`
}

const wattMicrosPerKWh = 3_600_000_000_000

func EstimateCost(ctx context.Context, h *History, db, id, period string, end time.Time, tariff *big.Rat) (Estimate, error) {
	var hours int
	switch period {
	case "daily":
		hours = 24
	case "weekly":
		hours = 168
	case "monthly":
		hours = 720
	default:
		return Estimate{}, errors.New("invalid estimate period")
	}
	result := Estimate{Period: period, Start: end.Add(-time.Duration(hours) * time.Hour), End: end}
	if tariff != nil {
		text := tariff.FloatString(2)
		result.Tariff = &text
	}
	buckets, err := imported(ctx, db, id, result.Start, end)
	if err != nil {
		return result, err
	}
	if h == nil && len(buckets) == 0 {
		result.Status = "history_disabled"
		return result, nil
	}
	var coverageStart, coverageEnd time.Time
	var coveredMicros, importedMicros int64
	partial := false
	wattMicros := new(big.Rat)
	add := func(start, end time.Time, value *big.Rat, fromImport bool) {
		micros := end.Sub(start).Microseconds()
		coveredMicros += micros
		if fromImport {
			importedMicros += micros
			micros = wattMicrosPerKWh
		}
		wattMicros.Add(wattMicros, new(big.Rat).Mul(value, big.NewRat(micros, 1)))
		if coverageStart.IsZero() {
			coverageStart = start
		}
		if !coverageEnd.IsZero() && start.After(coverageEnd) {
			partial = true
		}
		coverageEnd = end
	}
	next := 0
	importedThrough := time.Time{}
	addBucket := func(b Bucket) {
		kwh, _ := decimal(b.KWh)
		add(b.Start, b.End, kwh, true)
		importedThrough = b.End
	}
	if h != nil {
		var previous time.Time
		var previousPower *big.Rat
		err = h.rows(id, result.Start.Add(-maxGap), end, func(at time.Time, text string) error {
			if !at.After(previous) {
				return nil
			}
			from, watts := previous, previousPower
			previous = at
			current, ok := decimal(text)
			if !ok || current.Sign() < 0 {
				current = nil
			}
			previousPower = current
			if from.IsZero() || watts == nil || current == nil || !at.After(result.Start) || at.Sub(from) > maxGap {
				return nil
			}
			from = later(from, later(result.Start, importedThrough))
			for next < len(buckets) && buckets[next].Start.Before(at) {
				bucket := buckets[next]
				if from.Before(bucket.Start) {
					add(from, bucket.Start, watts, false)
				}
				addBucket(bucket)
				from = later(from, bucket.End)
				next++
			}
			if from.Before(at) {
				add(from, at, watts, false)
			}
			return ctx.Err()
		})
		if err != nil {
			return result, err
		}
	}
	for _, bucket := range buckets[next:] {
		addBucket(bucket)
	}
	if coverageStart.IsZero() {
		result.Status = "insufficient_data"
		return result, nil
	}
	result.Status = "available"
	if partial || coverageStart.Sub(result.Start) > maxGap || end.Sub(coverageEnd) > maxGap {
		result.Status = "partial"
	}
	result.CoveredSeconds = float64(coveredMicros) / 1e6
	result.ImportedSeconds = float64(importedMicros) / 1e6
	exactKWh := new(big.Rat).Quo(wattMicros, big.NewRat(wattMicrosPerKWh, 1))
	kwh, _ := exactKWh.Float64()
	result.KWh = &kwh
	if tariff != nil {
		cost := new(big.Rat).Mul(exactKWh, tariff)
		rounded := new(big.Rat).Add(cost, big.NewRat(1, 2))
		result.Cost = new(big.Int).Quo(rounded.Num(), rounded.Denom())
	}
	return result, nil
}

func later(a, b time.Time) time.Time {
	if a.Before(b) {
		return b
	}
	return a
}
