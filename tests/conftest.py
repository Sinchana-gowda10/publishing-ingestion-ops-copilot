import pytest

from inkwell.generator import make_submissions
from inkwell.pipeline import local_pipeline


@pytest.fixture
def pipe(monkeypatch, tmp_path):
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("STOREFRONT_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    monkeypatch.setenv("INKWELL_OUTPUT_DIR", str(tmp_path / "out"))
    with local_pipeline() as p:
        yield p


@pytest.fixture
def subs():
    return make_submissions(12, seed=3)
