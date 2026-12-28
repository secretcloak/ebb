// The agent runs on every machine with GPUs. It tells the gateway how much energy the machine has
// used, and slows the GPUs down when the gateway asks.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"
)

func main() {
	if err := run(); err != nil {
		slog.Error(err.Error())
		os.Exit(1)
	}
}

func run() error {
	address := flag.String("listen", ":9101", "address to listen on")
	library := flag.String("nvml", "", "path of libnvidia-ml.so.1 (default: let the system find it)")
	powercap := flag.String("powercap", "/sys/class/powercap", "where Linux keeps the processors' energy counters")
	other := flag.Float64("other-watts", 0, "constant power of parts without a meter, such as fans")
	lease := flag.Duration("lease", time.Minute, "full speed returns if the gateway is silent for this long")
	patience := flag.Duration("wait", time.Minute, "how long the GPU driver may take to appear")
	flag.Parse()

	gpus, stop, err := openNVML(*library)
	for wait := time.Now().Add(*patience); err != nil && time.Now().Before(wait); {
		slog.Warn("waiting for the GPUs", "reason", err)
		time.Sleep(2 * time.Second)
		gpus, stop, err = openNVML(*library)
	}
	if err != nil {
		return err
	}
	defer stop()
	processors, err := findProcessors(*powercap)
	if err != nil {
		return err
	}
	if len(processors) == 0 {
		slog.Warn("no energy counter for the processors, so their power is missing", "folder", *powercap)
	}

	meter := NewMeter(append(counters(gpus), processors...), *other)
	clocks := NewClocks(gpus, *lease)
	// An agent that crashed may have left the GPUs slow.
	if err := clocks.Release(); err != nil {
		return fmt.Errorf("cannot set the GPU clocks, is the agent running as root? %w", err)
	}

	ctx, cancel := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer cancel()
	go meter.Run(ctx, time.Second)
	go clocks.Run(ctx, time.Second)

	server := &http.Server{
		Addr:              *address,
		Handler:           Handler(meter, clocks, os.Getenv("EBB_AGENT_KEY")),
		ReadHeaderTimeout: 5 * time.Second,
	}
	failed := make(chan error, 1)
	go func() { failed <- server.ListenAndServe() }()
	slog.Info("ready", "address", *address, "gpus", len(gpus), "processors", len(processors))

	select {
	case err = <-failed:
	case <-ctx.Done():
		deadline, done := context.WithTimeout(context.Background(), 3*time.Second)
		defer done()
		err = server.Shutdown(deadline)
	}
	return errors.Join(err, clocks.Release())
}
