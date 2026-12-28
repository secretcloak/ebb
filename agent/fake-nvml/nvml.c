// A stand-in for NVIDIA's management library, for tests on machines without a GPU.
//
// The agent opens it in place of libnvidia-ml.so.1 and cannot tell the difference. Its GPUs live in
// the folder $EBB_FAKE_GPUS, one file each: `gpu0.energy` holds the energy counter in millijoules,
// and `gpu0.clock` appears with a clock in MHz while the clock is limited. `ebb stand-ins` keeps the
// first up to date and obeys the second. `gpu0.limit` holds the power limit in milliwatts, once it was set.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { SUCCESS = 0, INVALID_ARGUMENT = 2, INSUFFICIENT_SIZE = 7, GPU_IS_LOST = 15, UNKNOWN = 999 };
enum { USUAL_LIMIT = 700000, LEAST_LIMIT = 200000, MOST_LIMIT = 700000 };
enum { MOST_GPUS = 16, CLOCK_STEP = 15, LOWEST_CLOCK = 210, HIGHEST_CLOCK = 1980, MEMORY_CLOCK = 2619 };

typedef struct gpu {
  int index;
} gpu;
static gpu gpus[MOST_GPUS];

static void path(char* out, size_t size, int index, const char* kind) {
  const char* folder = getenv("EBB_FAKE_GPUS");
  snprintf(out, size, "%s/gpu%d.%s", folder ? folder : ".", index, kind);
}

static int energy(int index, unsigned long long* millijoules) {
  char name[4096];
  path(name, sizeof name, index, "energy");
  FILE* file = fopen(name, "r");
  if (!file) return GPU_IS_LOST;
  int found = fscanf(file, "%llu", millijoules);
  fclose(file);
  return found == 1 ? SUCCESS : UNKNOWN;
}

int nvmlInit_v2(void) {
  for (int i = 0; i < MOST_GPUS; ++i) gpus[i].index = i;
  return SUCCESS;
}

int nvmlShutdown(void) { return SUCCESS; }

const char* nvmlErrorString(int code) {
  switch (code) {
    case SUCCESS: return "Success";
    case INVALID_ARGUMENT: return "Invalid Argument";
    case GPU_IS_LOST: return "GPU is lost";
    default: return "Unknown Error";
  }
}

int nvmlDeviceGetCount_v2(unsigned int* count) {
  unsigned long long unused;
  *count = 0;
  while (*count < MOST_GPUS && energy((int)*count, &unused) == SUCCESS) ++*count;
  return SUCCESS;
}

int nvmlDeviceGetHandleByIndex_v2(unsigned int index, gpu** device) {
  if (index >= MOST_GPUS) return INVALID_ARGUMENT;
  *device = &gpus[index];
  return SUCCESS;
}

int nvmlDeviceGetUUID(gpu* device, char* uuid, unsigned int length) {
  int needed = snprintf(uuid, length, "GPU-00000000-0000-0000-0000-%012d", device->index);
  return needed < (int)length ? SUCCESS : INSUFFICIENT_SIZE;
}

int nvmlDeviceGetTotalEnergyConsumption(gpu* device, unsigned long long* millijoules) {
  return energy(device->index, millijoules);
}

int nvmlDeviceGetMaxClockInfo(gpu* device, int type, unsigned int* clock) {
  (void)device;
  if (type < 0 || type > 3) return INVALID_ARGUMENT;
  *clock = type == 2 ? MEMORY_CLOCK : HIGHEST_CLOCK;
  return SUCCESS;
}

int nvmlDeviceGetSupportedGraphicsClocks(gpu* device, unsigned int memory, unsigned int* count,
                                         unsigned int* clocks) {
  (void)device;
  if (memory != MEMORY_CLOCK) return INVALID_ARGUMENT;
  const unsigned int have = (HIGHEST_CLOCK - LOWEST_CLOCK) / CLOCK_STEP + 1;
  const unsigned int room = *count;
  if (room < have) return INSUFFICIENT_SIZE;
  for (unsigned int i = 0; i < have; ++i) clocks[i] = HIGHEST_CLOCK - i * CLOCK_STEP;
  *count = have;
  return SUCCESS;
}

static int keep(int index, const char* kind, unsigned int number) {
  char name[4096], next[4100];
  path(name, sizeof name, index, kind);
  snprintf(next, sizeof next, "%s.new", name);
  FILE* file = fopen(next, "w");
  if (!file) return UNKNOWN;
  fprintf(file, "%u\n", number);
  if (fclose(file) != 0 || rename(next, name) != 0) return UNKNOWN;
  return SUCCESS;
}

int nvmlDeviceSetGpuLockedClocks(gpu* device, unsigned int lowest, unsigned int highest) {
  return lowest > highest ? INVALID_ARGUMENT : keep(device->index, "clock", highest);
}

int nvmlDeviceGetPowerManagementLimit(gpu* device, unsigned int* milliwatts) {
  char name[4096];
  path(name, sizeof name, device->index, "limit");
  *milliwatts = USUAL_LIMIT;
  FILE* file = fopen(name, "r");
  if (!file) return SUCCESS;
  int found = fscanf(file, "%u", milliwatts);
  fclose(file);
  return found == 1 ? SUCCESS : UNKNOWN;
}

int nvmlDeviceGetPowerManagementLimitConstraints(gpu* device, unsigned int* least,
                                                 unsigned int* most) {
  (void)device;
  *least = LEAST_LIMIT;
  *most = MOST_LIMIT;
  return SUCCESS;
}

int nvmlDeviceSetPowerManagementLimit(gpu* device, unsigned int milliwatts) {
  if (milliwatts < LEAST_LIMIT || milliwatts > MOST_LIMIT) return INVALID_ARGUMENT;
  return keep(device->index, "limit", milliwatts);
}

int nvmlDeviceResetGpuLockedClocks(gpu* device) {
  char name[4096];
  path(name, sizeof name, device->index, "clock");
  remove(name);
  return SUCCESS;
}
