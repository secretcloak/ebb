"""The public data that Ebb is built on, and a downloader that checks every byte."""

from __future__ import annotations

import hashlib
import os
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

_CHUNK = 1 << 20

Progress = Callable[[int, int], None]


@dataclass(frozen=True)
class Source:
    """One public file, with the exact contents that Ebb's results depend on."""

    name: str
    filename: str
    url: str
    sha256: str
    bytes: int
    license: str
    about: str


_AZURE = "https://github.com/Azure/AzurePublicDataset/releases/download/dataset-llm-2024"
_BURST = "https://github.com/HPMLL/BurstGPT/releases/download/v2.0"

SOURCES: dict[str, Source] = {
    source.name: source
    for source in (
        Source(
            name="azure-code",
            filename="AzureLLMInferenceTrace_code_1week.csv",
            url=f"{_AZURE}/AzureLLMInferenceTrace_code_1week.csv",
            sha256="71de5c55cbc35f8f1ed0b6b7806b4cd1e9764b0058469725a6aac98023a1448f",
            bytes=691_989_454,
            license="CC-BY 4.0",
            about="16.8 million coding requests to Azure's AI service, 10 to 16 May 2024",
        ),
        Source(
            name="azure-conversation",
            filename="AzureLLMInferenceTrace_conv_1week.csv",
            url=f"{_AZURE}/AzureLLMInferenceTrace_conv_1week.csv",
            sha256="a0cc9b969a9bbf0fd811802cbf4323edd3a209ace791e3799ad4f9207f213941",
            bytes=1_135_195_393,
            license="CC-BY 4.0",
            about="27.3 million chat requests to Azure's AI service, 12 to 18 May 2024",
        ),
        Source(
            name="burstgpt-2",
            filename="BurstGPT_2.csv",
            url=f"{_BURST}/BurstGPT_2.csv",
            sha256="44bf5942b03fca42c01a226a545ad3a750ec62688faecd67b6831c56a8928bf7",
            bytes=144_819_209,
            license="CC-BY 4.0",
            about="ChatGPT and GPT-4 requests from a university campus, second period",
        ),
        Source(
            name="burstgpt-3",
            filename="BurstGPT_3.csv",
            url=f"{_BURST}/BurstGPT_3.csv",
            sha256="2299986a07388aa303ec2c41d1131e756db650a39ed6ef9dfe7cc3d7f9a43b8f",
            bytes=231_682_327,
            license="CC-BY 4.0",
            about="ChatGPT and GPT-4 requests from a university campus, third period, 110 days",
        ),
    )
}


class ChecksumError(RuntimeError):
    """The downloaded file is not the file that Ebb's results were made from."""


def data_dir() -> Path:
    """Where raw downloads live: ``$EBB_DATA_DIR``, or ``data/raw`` in the current folder."""
    return Path(os.environ.get("EBB_DATA_DIR", "data/raw"))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(source: Source, folder: Path | None = None, progress: Progress | None = None) -> Path:
    """Download ``source`` unless a correct copy is already there, and return its path.

    The file appears under its final name only after its checksum matches, so an interrupted or
    altered download can never be mistaken for good data.
    """
    folder = data_dir() if folder is None else folder
    target = folder / source.filename
    if target.exists():
        if target.stat().st_size == source.bytes and file_sha256(target) == source.sha256:
            return target
        raise ChecksumError(f"{target} exists but its contents are not {source.name}; move it away")

    folder.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    digest = hashlib.sha256()
    done = 0
    try:
        with urllib.request.urlopen(source.url) as response, partial.open("wb") as file:
            while chunk := response.read(_CHUNK):
                file.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, source.bytes)
        if digest.hexdigest() != source.sha256:
            raise ChecksumError(
                f"{source.name}: expected sha256 {source.sha256}, got {digest.hexdigest()}"
            )
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target
