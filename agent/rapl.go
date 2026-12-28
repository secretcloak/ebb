package main

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// rapl is the energy counter that processors by Intel and AMD offer through Linux.
type rapl struct {
	name    string
	file    string
	wrapsAt float64
}

// findProcessors returns a counter for each processor, and for memory where it is counted apart.
func findProcessors(folder string) ([]Counter, error) {
	zones, err := filepath.Glob(filepath.Join(folder, "intel-rapl:*"))
	if err != nil {
		return nil, err
	}
	var found []Counter
	for _, zone := range zones {
		name, err := readText(filepath.Join(zone, "name"))
		if err != nil {
			return nil, err
		}
		// The other zones are parts of a processor and would be counted twice.
		if !strings.HasPrefix(name, "package") && name != "dram" {
			continue
		}
		most, err := readMicrojoules(filepath.Join(zone, "max_energy_range_uj"))
		if err != nil {
			return nil, err
		}
		id := strings.TrimPrefix(filepath.Base(zone), "intel-rapl:")
		counter := &rapl{name + " " + id, filepath.Join(zone, "energy_uj"), most}
		if _, _, err := counter.Joules(); err != nil {
			return nil, err // Only root may read it.
		}
		found = append(found, counter)
	}
	return found, nil
}

func (r *rapl) Name() string { return r.name }

func (r *rapl) Joules() (float64, float64, error) {
	now, err := readMicrojoules(r.file)
	return now, r.wrapsAt, err
}

func readText(file string) (string, error) {
	content, err := os.ReadFile(file)
	return strings.TrimSpace(string(content)), err
}

func readMicrojoules(file string) (float64, error) {
	text, err := readText(file)
	if err != nil {
		return 0, err
	}
	value, err := strconv.ParseUint(text, 10, 64)
	return float64(value) / 1e6, err
}
