package main

import (
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"maps"
	"net/http"
	"slices"
	"strings"
)

// Handler answers the gateway and Prometheus. With a key, only those who have it may read the power
// or set the clocks.
func Handler(meter *Meter, clocks *Clocks, key string) http.Handler {
	mux := http.NewServeMux()
	guarded := func(next http.HandlerFunc) http.HandlerFunc {
		return func(w http.ResponseWriter, r *http.Request) {
			given, _ := strings.CutPrefix(r.Header.Get("Authorization"), "Bearer ")
			if key != "" && subtle.ConstantTimeCompare([]byte(given), []byte(key)) != 1 {
				http.Error(w, "wrong key", http.StatusUnauthorized)
				return
			}
			next(w, r)
		}
	}

	mux.HandleFunc("GET /power", guarded(func(w http.ResponseWriter, _ *http.Request) {
		reading, err := meter.Read()
		if err != nil {
			http.Error(w, err.Error(), http.StatusServiceUnavailable)
			return
		}
		answer(w, map[string]float64{
			"seconds": reading.Seconds,
			"joules":  reading.Joules,
			"clock":   clocks.Share(),
			"limit":   clocks.Watts(),
		})
	}))

	mux.HandleFunc("POST /clock", guarded(func(w http.ResponseWriter, r *http.Request) {
		var wanted struct {
			Share *float64 `json:"share"`
			Watts float64  `json:"watts"` // For each GPU. Without it, their power is left alone.
			Term  uint64   `json:"term"`
		}
		err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1024)).Decode(&wanted)
		if err != nil || wanted.Share == nil || *wanted.Share < 0.1 || *wanted.Share > 1 || wanted.Watts < 0 {
			http.Error(w, "share has to be between 0.1 and 1, and watts cannot be negative", http.StatusBadRequest)
			return
		}
		err = clocks.Set(*wanted.Share, wanted.Watts, wanted.Term)
		if errors.Is(err, ErrOldTerm) {
			http.Error(w, err.Error(), http.StatusConflict)
			return
		}
		if err != nil {
			slog.Error("could not set the GPU clocks", "error", err)
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		answer(w, map[string]float64{"clock": clocks.Share(), "limit": clocks.Watts()})
	}))

	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		if _, err := meter.Read(); err != nil {
			http.Error(w, err.Error(), http.StatusServiceUnavailable)
			return
		}
		fmt.Fprintln(w, "ok")
	})

	mux.HandleFunc("GET /metrics", func(w http.ResponseWriter, _ *http.Request) {
		working := 1
		if _, err := meter.Read(); err != nil {
			working = 0
		}
		w.Header().Set("Content-Type", "text/plain; version=0.0.4")
		fmt.Fprint(w, "# HELP ebb_agent_joules_total Energy used since the agent started.\n",
			"# TYPE ebb_agent_joules_total counter\n")
		parts := meter.Parts()
		for _, part := range slices.Sorted(maps.Keys(parts)) {
			fmt.Fprintf(w, "ebb_agent_joules_total{part=%q} %.3f\n", part, parts[part])
		}
		fmt.Fprintf(w, "# HELP ebb_agent_meter_working Whether every counter can be read.\n"+
			"# TYPE ebb_agent_meter_working gauge\nebb_agent_meter_working %d\n", working)
		fmt.Fprintf(w, "# HELP ebb_agent_clock_share Highest GPU clock allowed, as a share.\n"+
			"# TYPE ebb_agent_clock_share gauge\nebb_agent_clock_share %g\n", clocks.Share())
		fmt.Fprintf(w, "# HELP ebb_agent_limit_watts Highest power allowed for each GPU, or 0.\n"+
			"# TYPE ebb_agent_limit_watts gauge\nebb_agent_limit_watts %g\n", clocks.Watts())
	})
	return mux
}

func answer(w http.ResponseWriter, body any) {
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(body); err != nil {
		slog.Warn("an answer got lost", "error", err)
	}
}
