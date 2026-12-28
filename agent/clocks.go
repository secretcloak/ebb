package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"math"
	"sync"
	"time"
)

// A GPU whose clock can be limited.
type GPU interface {
	Counter
	// LimitClock keeps the clock at or below this share of its highest speed. 1 removes the limit.
	LimitClock(share float64) error
	// LimitPower keeps the card at or below this many watts. 0 returns to the limit that it had when
	// the agent started.
	LimitPower(watts float64) error
}

// Clocks holds the GPUs at the speed, and below the power, that the gateway asked for. The gateway has to repeat itself
// from time to time. If it falls silent, the GPUs go back to full speed.
type Clocks struct {
	mu    sync.Mutex
	gpus  []GPU
	lease time.Duration
	share float64
	watts float64 // For each GPU. 0 if the gateway does not care.
	ends  time.Time

	// The newest gateway that has spoken, and until when older ones are ignored.
	term     uint64
	termEnds time.Time
}

// ErrOldTerm means that another copy of the gateway has taken over from the one that asked.
var ErrOldTerm = errors.New("a newer gateway is in charge")

func NewClocks(gpus []GPU, lease time.Duration) *Clocks {
	return &Clocks{gpus: gpus, lease: lease, share: 1}
}

// Set limits all GPUs. Their power is left alone if watts is 0. If one of them refuses, the others are still set.
//
// Of several copies of the gateway only one is in charge, and each new one has a higher term. A copy
// that has been replaced without noticing is refused. The term is forgotten along with the limit
// when the gateway falls silent, so that a gateway that starts counting again is not shut out.
func (c *Clocks) Set(share, watts float64, term uint64) error {
	if math.IsNaN(share) || share < 0.1 || share > 1 {
		return fmt.Errorf("a clock share of %v is not between 0.1 and 1", share)
	}
	if math.IsNaN(watts) || watts < 0 {
		return fmt.Errorf("a limit of %v watts makes no sense", watts)
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	now := time.Now()
	if term < c.term && now.Before(c.termEnds) {
		return ErrOldTerm
	}
	c.term, c.termEnds = term, now.Add(c.lease)
	return c.set(share, watts)
}

func (c *Clocks) set(share, watts float64) error {
	var failures []error
	for _, gpu := range c.gpus {
		if err := gpu.LimitClock(share); err != nil {
			failures = append(failures, fmt.Errorf("%s: %w", gpu.Name(), err))
		}
		// A limit that the owner of the machine has set stays, unless the gateway has asked for one.
		if watts != c.watts {
			if err := gpu.LimitPower(watts); err != nil {
				failures = append(failures, fmt.Errorf("%s: %w", gpu.Name(), err))
			}
		}
	}
	if share != c.share || watts != c.watts {
		slog.Info("GPU limits", "clock share", share, "watts", watts)
	}
	c.share, c.watts = share, watts
	c.ends = time.Now().Add(c.lease)
	return errors.Join(failures...)
}

// Release ends all limits, whoever is in charge.
func (c *Clocks) Release() error {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.set(1, 0)
}

func (c *Clocks) Share() float64 {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.share
}

// Watts is the limit that the gateway has set for each GPU, or 0.
func (c *Clocks) Watts() float64 {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.watts
}

// Run ends limits that the gateway no longer stands behind.
func (c *Clocks) Run(ctx context.Context, every time.Duration) {
	ticker := time.NewTicker(every)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
			c.expire()
		}
	}
}

func (c *Clocks) expire() {
	c.mu.Lock()
	defer c.mu.Unlock()
	if (c.share == 1 && c.watts == 0) || time.Now().Before(c.ends) {
		return
	}
	slog.Warn("the gateway fell silent, so the GPUs return to full speed")
	share, watts := c.share, c.watts
	if err := c.set(1, 0); err != nil {
		slog.Error("could not release the GPU clocks", "error", err)
		c.share, c.watts, c.ends = share, watts, time.Now() // Try again.
	}
}
