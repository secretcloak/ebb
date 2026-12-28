# The gateway and the practice programs: docker build -f deploy/gateway.Dockerfile .
FROM python:3.13-trixie AS build
COPY . /ebb
RUN pip wheel --no-cache-dir --wheel-dir /wheels '/ebb[gateway]'

FROM python:3.13-slim-trixie
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links /wheels 'ebb-grid[gateway]' && rm -r /wheels
COPY data/replays/azure-2024.ebbr /data/replays/azure-2024.ebbr
WORKDIR /
USER 65532:65532
ENTRYPOINT ["ebb"]
