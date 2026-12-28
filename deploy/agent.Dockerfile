# The agent for machines with GPUs: docker build -f deploy/agent.Dockerfile .
FROM golang:1.27-trixie AS build
WORKDIR /agent
COPY agent/go.mod agent/go.sum ./
RUN go mod download
COPY agent .
ENV CGO_CFLAGS="-O2 -Wno-deprecated-declarations"
RUN go build -trimpath -ldflags="-s -w" -o /ebb-agent . \
  && gcc -Wall -Wextra -Werror -O2 -shared -fPIC -o /libnvidia-fake.so fake-nvml/nvml.c

# NVIDIA's container runtime adds the real library when the agent starts on a machine with GPUs.
FROM debian:trixie-slim
COPY --from=build /ebb-agent /usr/local/bin/ebb-agent
COPY --from=build /libnvidia-fake.so /opt/ebb/libnvidia-fake.so
ENTRYPOINT ["ebb-agent"]
