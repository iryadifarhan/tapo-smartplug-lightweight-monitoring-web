package energy

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/big"
	"os"
	"path/filepath"
	"regexp"
)

const TariffInputError = "Enter a tariff greater than 0 and up to 1.000.000 Rp/kWh, with at most two decimal places."
const tariffKey = "tariff_idr_per_kwh"

var tariffPattern = regexp.MustCompile(`^[0-9]{1,7}(\.[0-9]{1,2})?$`)

func ParseTariff(input string) (*big.Rat, error) {
	if tariffPattern.MatchString(input) {
		rate, ok := new(big.Rat).SetString(input)
		if ok && rate.Sign() > 0 && rate.Cmp(big.NewRat(1_000_000, 1)) <= 0 {
			return rate, nil
		}
	}
	return nil, errors.New(TariffInputError)
}

func ReadTariff(path string) (*big.Rat, error) {
	file, err := os.Open(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, 257))
	if err != nil {
		return nil, err
	}
	var values map[string]string
	if len(data) > 256 || json.Unmarshal(data, &values) != nil || len(values) != 1 {
		return nil, errors.New("invalid tariff file")
	}
	return ParseTariff(values[tariffKey])
}

func WriteTariff(path string, rate *big.Rat) error {
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0755); err != nil {
		return err
	}
	file, err := os.CreateTemp(dir, ".tariff-*")
	if err != nil {
		return err
	}
	defer os.Remove(file.Name())
	_, writeErr := fmt.Fprintf(file, "{%q: %q}\n", tariffKey, rate.FloatString(2))
	syncErr := file.Sync()
	closeErr := file.Close()
	if err := errors.Join(writeErr, syncErr, closeErr); err != nil {
		return err
	}
	return os.Rename(file.Name(), path)
}
