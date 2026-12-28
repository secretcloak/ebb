package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type fake struct {
	joules  float64
	wraps   float64
	share   float64
	watts   float64
	limits  int // How often its power was limited or released.
	failure error
}

func (f *fake) Name() string                      { return "fake" }
func (f *fake) Joules() (float64, float64, error) { return f.joules, f.wraps, f.failure }
func (f *fake) LimitClock(share float64) error {
	if f.failure == nil {
		f.share = share
	}
	return f.failure
}

func (f *fake) LimitPower(watts float64) error {
	if f.failure == nil {
		f.watts = watts
		f.limits++
	}
	return f.failure
}

func joules(t *testing.T, m *Meter) float64 {
	t.Helper()
	reading, err := m.Read()
	if err != nil {
		t.Fatal(err)
	}
	return reading.Joules
}

func TestMeterAddsUpWhatWasUsedSinceItStarted(t *testing.T) {
	gpu, cpu := &fake{joules: 5000}, &fake{joules: 90, wraps: 100}
	m := NewMeter([]Counter{gpu, cpu}, 0)
	if got := joules(t, m); got != 0 {
		t.Errorf("a new meter shows %v J", got)
	}
	gpu.joules += 700
	cpu.joules = 5 // It went past 100 and began again at 0.
	if got := joules(t, m); got != 715 {
		t.Errorf("got %v J, want 715", got)
	}
	gpu.joules = 30 // The driver was loaded again.
	if got := joules(t, m); got != 745 {
		t.Errorf("got %v J, want 745", got)
	}
}

func TestMeterCountsPartsWithoutACounter(t *testing.T) {
	m := NewMeter(nil, 200)
	m.started = time.Now().Add(-10 * time.Second)
	if got := joules(t, m); math.Abs(got-2000) > 5 {
		t.Errorf("got %v J, want 2000", got)
	}
}

func TestMeterNeverLeavesOutABrokenPart(t *testing.T) {
	good, bad := &fake{}, &fake{}
	m := NewMeter([]Counter{good, bad}, 0)
	joules(t, m)
	good.joules, bad.joules = 100, 100
	bad.failure = errors.New("gone")
	if _, err := m.Read(); err == nil {
		t.Error("a sum with a part missing looks like a cut in power")
	}
	bad.failure = nil
	if got := joules(t, m); got != 200 {
		t.Errorf("got %v J, want 200", got)
	}
}

func TestMeterDoesNotTrustACounterThatIsStuck(t *testing.T) {
	good, stuck, absent := &fake{joules: 10}, &fake{joules: 10}, &fake{}
	m := NewMeter([]Counter{good, stuck, absent}, 0)
	m.patience = 20 * time.Millisecond
	good.joules, stuck.joules = 20, 20
	joules(t, m) // Some processors have a counter that always shows 0. That is fine.
	time.Sleep(30 * time.Millisecond)
	good.joules = 30
	if _, err := m.Read(); err == nil {
		t.Error("a machine that is switched on uses some power all the time")
	}
	stuck.joules = 50
	good.joules = 50
	if got := joules(t, m); got != 80 {
		t.Errorf("got %v J, want 80", got)
	}
}

func TestClocksReturnToFullSpeedWhenTheGatewayFallsSilent(t *testing.T) {
	gpu := &fake{}
	c := NewClocks([]GPU{gpu}, 40*time.Millisecond)
	ctx, stop := context.WithCancel(context.Background())
	defer stop()
	go c.Run(ctx, 5*time.Millisecond)
	for range 10 { // As long as it repeats itself, the limit stays.
		if err := c.Set(0.6, 0, 0); err != nil {
			t.Fatal(err)
		}
		time.Sleep(10 * time.Millisecond)
		if c.Share() != 0.6 {
			t.Fatal("the limit ended too early")
		}
	}
	time.Sleep(120 * time.Millisecond)
	if c.Share() != 1 {
		t.Error("the GPUs stayed slow")
	}
}

func TestOneBrokenGPUDoesNotKeepTheOthersFast(t *testing.T) {
	bad, good := &fake{failure: errors.New("gone")}, &fake{share: 1}
	c := NewClocks([]GPU{bad, good}, time.Minute)
	if err := c.Set(0.5, 0, 0); err == nil {
		t.Error("the failure was hidden")
	}
	if good.share != 0.5 {
		t.Error("the working GPU was not set")
	}
}

func TestAReplacedGatewayIsRefused(t *testing.T) {
	gpu := &fake{}
	h := Handler(NewMeter(nil, 0), NewClocks([]GPU{gpu}, 50*time.Millisecond), "")
	for _, step := range []struct {
		body  string
		code  int
		share float64
	}{
		{`{"share": 0.8, "term": 4}`, 200, 0.8},
		{`{"share": 0.6, "term": 5}`, 200, 0.6},
		{`{"share": 0.9, "term": 4}`, 409, 0.6},
		{`{"share": 0.9}`, 409, 0.6},
		{`{"share": 0.7, "term": 5}`, 200, 0.7},
	} {
		if got := ask(h, "POST", "/clock", "", step.body).Code; got != step.code {
			t.Errorf("%s was answered with %d, want %d", step.body, got, step.code)
		}
		if gpu.share != step.share {
			t.Errorf("after %s the clock is %v, want %v", step.body, gpu.share, step.share)
		}
	}
	time.Sleep(60 * time.Millisecond)
	if got := ask(h, "POST", "/clock", "", `{"share": 0.9, "term": 1}`).Code; got != 200 {
		t.Errorf("after a silence a gateway that counts from 1 was answered with %d", got)
	}
}

func TestPowerIsLimitedOnlyIfTheGatewayAsks(t *testing.T) {
	gpu := &fake{}
	c := NewClocks([]GPU{gpu}, time.Minute)
	if err := errors.Join(c.Release(), c.Set(0.6, 0, 1), c.Release()); err != nil {
		t.Fatal(err)
	}
	if gpu.limits != 0 {
		t.Error("a limit that the owner may have set was changed")
	}
	h := Handler(NewMeter(nil, 0), c, "")
	for _, step := range []struct {
		body  string
		code  int
		watts float64
	}{
		{`{"share": 1, "watts": 400, "term": 1}`, 200, 400},
		{`{"share": 1, "watts": 400, "term": 1}`, 200, 400},
		{`{"share": 1, "watts": -5, "term": 1}`, 400, 400},
		{`{"share": 1, "watts": 700, "term": 0}`, 409, 400},
		{`{"share": 1, "watts": 700, "term": 1}`, 200, 700},
	} {
		if got := ask(h, "POST", "/clock", "", step.body).Code; got != step.code || gpu.watts != step.watts {
			t.Errorf("%s: %d and %v W, want %d and %v W", step.body, got, gpu.watts, step.code, step.watts)
		}
	}
	if gpu.limits != 2 {
		t.Errorf("the limit was set %d times", gpu.limits)
	}
	c.ends = time.Now().Add(-time.Second)
	c.expire()
	if gpu.watts != 0 || c.Watts() != 0 {
		t.Error("the limit stayed when the gateway fell silent")
	}
}

func ask(h http.Handler, method, path, key, body string) *httptest.ResponseRecorder {
	request := httptest.NewRequest(method, path, strings.NewReader(body))
	if key != "" {
		request.Header.Set("Authorization", "Bearer "+key)
	}
	answer := httptest.NewRecorder()
	h.ServeHTTP(answer, request)
	return answer
}

func TestHandler(t *testing.T) {
	gpu := &fake{}
	h := Handler(NewMeter([]Counter{gpu}, 0), NewClocks([]GPU{gpu}, time.Minute), "secret")
	for _, c := range []struct {
		method, path, key, body string
		want                    int
	}{
		{"GET", "/power", "secret", "", 200},
		{"GET", "/power", "", "", 401},
		{"GET", "/power", "wrong", "", 401},
		{"POST", "/clock", "", `{"share": 0.5}`, 401},
		{"POST", "/clock", "secret", `{"share": 0.5}`, 200},
		{"POST", "/clock", "secret", `{"share": 0}`, 400},
		{"POST", "/clock", "secret", `{"share": 1.5}`, 400},
		{"POST", "/clock", "secret", `{}`, 400},
		{"POST", "/clock", "secret", `nonsense`, 400},
		{"GET", "/healthz", "", "", 200},
		{"GET", "/metrics", "", "", 200},
	} {
		if got := ask(h, c.method, c.path, c.key, c.body); got.Code != c.want {
			t.Errorf("%s %s %q %s: %d, want %d", c.method, c.path, c.key, c.body, got.Code, c.want)
		}
	}
	gpu.joules = 42
	var power struct{ Seconds, Joules, Clock float64 }
	if err := json.NewDecoder(ask(h, "GET", "/power", "secret", "").Body).Decode(&power); err != nil {
		t.Fatal(err)
	}
	if power.Joules != 42 || power.Clock != 0.5 || power.Seconds <= 0 {
		t.Errorf("got %+v", power)
	}
	metrics := ask(h, "GET", "/metrics", "", "").Body.String()
	for _, line := range []string{
		`ebb_agent_joules_total{part="fake"} 42.000`, "ebb_agent_clock_share 0.5", "ebb_agent_meter_working 1",
	} {
		if !strings.Contains(metrics, line+"\n") {
			t.Errorf("%q is missing in\n%s", line, metrics)
		}
	}
	gpu.failure = errors.New("gone")
	for _, path := range []string{"/power", "/healthz"} {
		if got := ask(h, "GET", path, "secret", ""); got.Code != 503 {
			t.Errorf("%s with a broken meter: %d", path, got.Code)
		}
	}
}

func write(t *testing.T, folder string, files map[string]string) {
	t.Helper()
	for name, content := range files {
		file := filepath.Join(folder, name)
		if err := os.MkdirAll(filepath.Dir(file), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(file, []byte(content), 0o644); err != nil {
			t.Fatal(err)
		}
	}
}

func TestProcessorsCountEachPartOnce(t *testing.T) {
	folder := t.TempDir()
	zone := func(id, name string, microjoules int) map[string]string {
		return map[string]string{
			id + "/name":                name + "\n",
			id + "/energy_uj":           fmt.Sprintln(microjoules),
			id + "/max_energy_range_uj": "262143328850\n",
		}
	}
	write(t, folder, zone("intel-rapl:0", "package-0", 1_000_000))
	write(t, folder, zone("intel-rapl:0:0", "core", 600_000)) // A part of the package.
	write(t, folder, zone("intel-rapl:0:1", "dram", 500_000))
	write(t, folder, zone("intel-rapl:1", "package-1", 2_000_000))
	write(t, folder, zone("intel-rapl:2", "psys", 9_000_000)) // The whole board, once more.
	found, err := findProcessors(folder)
	if err != nil {
		t.Fatal(err)
	}
	total := 0.0
	for _, counter := range found {
		now, wrapsAt, err := counter.Joules()
		if err != nil || wrapsAt != 262143.32885 {
			t.Errorf("%s: wraps at %v, %v", counter.Name(), wrapsAt, err)
		}
		total += now
	}
	if len(found) != 3 || total != 3.5 {
		t.Errorf("%d counters with %v J, want 3 with 3.5 J", len(found), total)
	}
}

func fakeLibrary(t *testing.T) string {
	t.Helper()
	library := filepath.Join(t.TempDir(), "libnvidia-ml.so.1")
	out, err := exec.Command("cc", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", "-o", library,
		"fake-nvml/nvml.c").CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	return library
}

func TestGPUsBehindNVIDIAsLibrary(t *testing.T) {
	library, folder := fakeLibrary(t), t.TempDir()
	t.Setenv("EBB_FAKE_GPUS", folder)
	if _, _, err := openNVML(library); err == nil {
		t.Error("a machine without a GPU was accepted")
	}
	write(t, folder, map[string]string{"gpu0.energy": "1500", "gpu1.energy": "2000"})
	gpus, stop, err := openNVML(library)
	if err != nil {
		t.Fatal(err)
	}
	defer stop()
	if len(gpus) != 2 || gpus[0].Name() == gpus[1].Name() {
		t.Fatalf("found %v", gpus)
	}
	if now, _, err := gpus[0].Joules(); now != 1.5 || err != nil {
		t.Errorf("got %v J, %v", now, err)
	}
	if err := gpus[1].LimitClock(0.6); err != nil {
		t.Fatal(err)
	}
	limit := filepath.Join(folder, "gpu1.clock")
	if got, _ := os.ReadFile(limit); string(got) != "1188\n" { // 60% of 1980 MHz.
		t.Errorf("the limit is %q", got)
	}
	if err := gpus[1].LimitClock(1); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(limit); !os.IsNotExist(err) {
		t.Error("the limit is still there")
	}
	power := filepath.Join(folder, "gpu0.limit")
	for _, step := range []struct {
		watts float64
		want  string
	}{{400, "400000\n"}, {50, "200000\n"}, {0, "700000\n"}} {
		if err := gpus[0].LimitPower(step.watts); err != nil {
			t.Fatal(err)
		}
		if got, _ := os.ReadFile(power); string(got) != step.want {
			t.Errorf("a limit of %v W became %q mW", step.watts, got)
		}
	}
	if err := os.Remove(filepath.Join(folder, "gpu0.energy")); err != nil {
		t.Fatal(err)
	}
	if _, _, err := gpus[0].Joules(); err == nil || err.Error() != "GPU is lost" {
		t.Errorf("a lost GPU gave %v", err)
	}
}

func TestTheProgramReleasesTheClocksWhenItStops(t *testing.T) {
	folder := t.TempDir()
	write(t, folder, map[string]string{"gpu0.energy": "0", "gpu0.clock": "600"})
	program := filepath.Join(t.TempDir(), "agent")
	if out, err := exec.Command("go", "build", "-o", program, ".").CombinedOutput(); err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	command := exec.Command(program, "-nvml", fakeLibrary(t), "-listen", "127.0.0.1:19101")
	command.Env = append(os.Environ(), "EBB_FAKE_GPUS="+folder)
	if err := command.Start(); err != nil {
		t.Fatal(err)
	}
	defer command.Process.Kill()
	limit := filepath.Join(folder, "gpu0.clock")
	set := func() bool {
		answer, err := http.Post("http://127.0.0.1:19101/clock", "application/json",
			strings.NewReader(`{"share": 0.5}`))
		return err == nil && answer.StatusCode == 200
	}
	for tries := 0; !set(); tries++ {
		if tries > 100 {
			t.Fatal("the agent did not start")
		}
		time.Sleep(20 * time.Millisecond)
	}
	if got, _ := os.ReadFile(limit); string(got) != "990\n" {
		t.Errorf("the limit is %q", got)
	}
	command.Process.Signal(os.Interrupt)
	if err := command.Wait(); err != nil {
		t.Error(err)
	}
	if _, err := os.Stat(limit); !os.IsNotExist(err) {
		t.Error("the GPUs were left slow")
	}
}
