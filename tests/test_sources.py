import hashlib
from pathlib import Path

import pytest
from ebb.cli import main
from ebb.sources import SOURCES, ChecksumError, Source, fetch

CONTENT = b"TIMESTAMP,ContextTokens,GeneratedTokens\n" * 1000


def source_for(path: Path, content: bytes = CONTENT) -> Source:
    path.write_bytes(CONTENT)
    return Source(
        name="sample",
        filename="sample.csv",
        url=path.as_uri(),
        sha256=hashlib.sha256(content).hexdigest(),
        bytes=len(content),
        license="CC0",
        about="",
    )


def test_fetch_downloads_once_and_reports_progress(tmp_path: Path) -> None:
    origin = tmp_path / "origin.csv"
    source = source_for(origin)
    seen: list[int] = []
    path = fetch(source, tmp_path / "raw", lambda done, _: seen.append(done))
    assert path.read_bytes() == CONTENT
    assert seen[-1] == len(CONTENT)

    origin.unlink()  # A second call must not need the network.
    assert fetch(source, tmp_path / "raw") == path


def test_altered_download_is_rejected_and_leaves_nothing_behind(tmp_path: Path) -> None:
    source = source_for(tmp_path / "origin.csv", content=CONTENT + b"x")
    with pytest.raises(ChecksumError, match="expected sha256"):
        fetch(source, tmp_path / "raw")
    assert list((tmp_path / "raw").iterdir()) == []


def test_wrong_local_file_is_reported_not_overwritten(tmp_path: Path) -> None:
    source = source_for(tmp_path / "origin.csv")
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / source.filename).write_bytes(b"someone's own file")
    with pytest.raises(ChecksumError, match="move it away"):
        fetch(source, raw)
    assert (raw / source.filename).read_bytes() == b"someone's own file"


def test_every_source_is_complete() -> None:
    for name, source in SOURCES.items():
        assert source.name == name
        assert source.url.startswith("https://")
        assert len(source.sha256) == 64
        assert source.license


def test_list_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["data", "list"]) == 0
    assert "azure-conversation" in capsys.readouterr().out
