import ebb
from ebb import _engine


def test_engine_is_loaded_and_matches_the_package_version() -> None:
    assert ebb.__version__ == "0.1.0"


def test_hash_is_the_same_as_in_the_browser_build() -> None:
    # splitmix64's published first output for a zero seed.
    assert _engine.mix64(0) == 0xE220A8397B1DCDAF
