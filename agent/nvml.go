package main

import (
	"fmt"
	"math"
	"slices"

	"github.com/NVIDIA/go-nvml/pkg/nvml"
)

// nvidia is a GPU behind NVIDIA's management library, NVML.
type nvidia struct {
	device  nvml.Device
	name    string
	lowest  uint32 // In MHz.
	highest uint32

	// In milliwatts: the limit when the agent started, and what the card accepts.
	usual, least, most uint32
}

func openNVML(path string) (gpus []GPU, stop func(), err error) {
	var options []nvml.LibraryOption
	if path != "" {
		options = append(options, nvml.WithLibraryPath(path))
	}
	library := nvml.New(options...)
	if code := library.Init(); code != nvml.SUCCESS {
		return nil, nil, fmt.Errorf("cannot open NVIDIA's library: %w", code)
	}
	shutdown := func() { library.Shutdown() }
	defer func() {
		if err != nil {
			shutdown()
		}
	}()
	count, code := library.DeviceGetCount()
	if code != nvml.SUCCESS {
		return nil, nil, fmt.Errorf("cannot count the GPUs: %w", code)
	}
	if count == 0 {
		return nil, nil, fmt.Errorf("this machine has no NVIDIA GPU")
	}
	for i := range count {
		gpu, err := openGPU(library, i)
		if err != nil {
			return nil, nil, fmt.Errorf("GPU %d: %w", i, err)
		}
		gpus = append(gpus, gpu)
	}
	return gpus, shutdown, nil
}

func openGPU(library nvml.Interface, index int) (*nvidia, error) {
	device, code := library.DeviceGetHandleByIndex(index)
	if code != nvml.SUCCESS {
		return nil, code
	}
	name, code := device.GetUUID()
	if code != nvml.SUCCESS {
		return nil, code
	}
	gpu := &nvidia{device: device, name: name}
	if _, code = device.GetTotalEnergyConsumption(); code != nvml.SUCCESS {
		return nil, fmt.Errorf("no energy counter, which needs a Volta GPU or newer: %w", code)
	}
	if gpu.highest, code = device.GetMaxClockInfo(nvml.CLOCK_GRAPHICS); code != nvml.SUCCESS {
		return nil, code
	}
	memory, code := device.GetMaxClockInfo(nvml.CLOCK_MEM)
	if code != nvml.SUCCESS {
		return nil, code
	}
	clocks, code := device.GetSupportedGraphicsClocks(int(memory))
	if code != nvml.SUCCESS || len(clocks) == 0 {
		return nil, fmt.Errorf("no list of clocks: %w", code)
	}
	gpu.lowest = slices.Min(clocks)
	if gpu.usual, code = device.GetPowerManagementLimit(); code != nvml.SUCCESS {
		return nil, fmt.Errorf("no power limit: %w", code)
	}
	if gpu.least, gpu.most, code = device.GetPowerManagementLimitConstraints(); code != nvml.SUCCESS {
		return nil, fmt.Errorf("no range for the power limit: %w", code)
	}
	return gpu, nil
}

func (g *nvidia) Name() string { return g.name }

func (g *nvidia) Joules() (float64, float64, error) {
	millijoules, code := g.device.GetTotalEnergyConsumption()
	if code != nvml.SUCCESS {
		return 0, 0, code
	}
	return float64(millijoules) / 1e3, 0, nil
}

func (g *nvidia) LimitClock(share float64) error {
	var code nvml.Return
	if share == 1 {
		code = g.device.ResetGpuLockedClocks()
	} else {
		// The GPU picks the nearest speed that it supports.
		most := max(g.lowest, uint32(math.Round(share*float64(g.highest))))
		code = g.device.SetGpuLockedClocks(g.lowest, most)
	}
	if code != nvml.SUCCESS {
		return code
	}
	return nil
}

func (g *nvidia) LimitPower(watts float64) error {
	wanted := g.usual
	if watts != 0 {
		wanted = uint32(min(max(watts*1e3, float64(g.least)), float64(g.most)))
	}
	if code := g.device.SetPowerManagementLimit(wanted); code != nvml.SUCCESS {
		return code
	}
	return nil
}

func counters(gpus []GPU) []Counter {
	found := make([]Counter, len(gpus))
	for i, gpu := range gpus {
		found[i] = gpu
	}
	return found
}
