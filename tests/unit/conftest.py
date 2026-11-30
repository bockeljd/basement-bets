import pytest


@pytest.fixture(autouse=True)
def _raw_winprob_by_default(monkeypatch):
    """Existing model tests assume raw probabilities when no calibration curve is loaded.

    Production defaults to a 0.4 shrink in that case (NCAAM_WINPROB_FALLBACK_SHRINK);
    tests that cover the shrink set the env var explicitly.
    """
    monkeypatch.setenv("NCAAM_WINPROB_FALLBACK_SHRINK", "1.0")
