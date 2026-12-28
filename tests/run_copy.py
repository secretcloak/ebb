"""One copy of the gateway in a process of its own, so that a test can kill or freeze it."""

import json
import logging
import sys
from pathlib import Path

from ebb.cli import serve_gateway
from ebb.gateway.config import ClusterConfig, Config

if __name__ == "__main__":
    cluster = json.loads(sys.argv[1])
    cluster["credentials"] = Path(cluster["credentials"])
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    config = Config(
        cluster=ClusterConfig(**cluster),
        operator_key=sys.argv[2],
        agent_key="agent-key",
        copies_key="copies-key",
    )
    serve_gateway(config, sys.argv[3], config.cluster.copy_port if config.cluster else 0)
