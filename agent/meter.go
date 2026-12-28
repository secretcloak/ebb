package main

import (
	"context"
	"fmt"
	"log/slog"
	"sync"
	"time"
)

// A Counter is an energy counter in the hardware. It only goes up, except when it starts again.
type Counter interface {
	Name() string
	// Joules returns the counter and the value at which it wraps around to zero, or 0 if it never
	// does.
	Joules() (now, wrapsAt float64, err error)
}

type tally struct {
	counter Counter
	last    float64
	seen    bool
	moved   time.Time
	total   float64
}

// A Meter adds up the energy of the whole machine since the agent started.
type Meter struct {
	mu         sync.Mutex
	tallies    []*tally
	otherWatts float64
	started    time.Time
	patience   time.Duration // A counter that has not moved for so long is stuck.
}

// A Reading says how many joules the machine used in the first so many seconds.
type Reading struct {
	Seconds float64
	Joules  float64
}

func NewMeter(counters []Counter, otherWatts float64) *Meter {
	m := &Meter{otherWatts: otherWatts, started: time.Now(), patience: 3 * time.Second}
	for _, counter := range counters {
		m.tallies = append(m.tallies, &tally{counter: counter})
	}
	_, _ = m.Read() // Counting starts now. If a counter fails, the next reading says so.
	return m
}

// Read brings the sum up to date. It fails if any counter fails, because a sum with a part missing
// looks just like a real cut in power. A counter that has stopped moving has failed too: even an idle
// GPU uses some power. Only one that has always been 0 is left alone, as some processors have those.
func (m *Meter) Read() (Reading, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	joules := 0.0
	var failure error
	for _, t := range m.tallies {
		now, wrapsAt, err := t.counter.Joules()
		if err != nil {
			failure = fmt.Errorf("%s: %w", t.counter.Name(), err)
			continue
		}
		switch {
		case !t.seen || now != t.last:
			t.moved = time.Now()
		case now != 0 && time.Since(t.moved) > m.patience:
			failure = fmt.Errorf("%s: stuck at %.0f J", t.counter.Name(), now)
		}
		switch {
		case !t.seen:
			t.seen = true
		case now >= t.last:
			t.total += now - t.last
		case wrapsAt > 0:
			t.total += now + wrapsAt - t.last
		default:
			// The driver was loaded again. What was used in between is lost.
			t.total += now
		}
		t.last = now
		joules += t.total
	}
	if failure != nil {
		return Reading{}, failure
	}
	seconds := time.Since(m.started).Seconds()
	return Reading{seconds, joules + m.otherWatts*seconds}, nil
}

// Parts returns the energy of each counter so far.
func (m *Meter) Parts() map[string]float64 {
	m.mu.Lock()
	defer m.mu.Unlock()
	parts := make(map[string]float64, len(m.tallies))
	for _, t := range m.tallies {
		parts[t.counter.Name()] = t.total
	}
	return parts
}

// Run reads often enough that no counter wraps around twice unseen, even if nobody asks.
func (m *Meter) Run(ctx context.Context, every time.Duration) {
	ticker := time.NewTicker(every)
	defer ticker.Stop()
	working := true
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
		_, err := m.Read()
		if err != nil && working {
			slog.Error("the meter failed", "error", err)
		} else if err == nil && !working {
			slog.Info("the meter works again")
		}
		working = err == nil
	}
}
