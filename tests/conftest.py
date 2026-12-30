import pytest


@pytest.fixture(autouse=True)
def isolated_working_dir(tmp_path, monkeypatch):
    """The trade log path is relative, so keep test trades out of the real data/ folder."""
    monkeypatch.chdir(tmp_path)
