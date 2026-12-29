import pytest

from inkwell.api import app
from test_api import client  # noqa: F401 - fixture

URL = "/month-end/2026-11/files/"


@pytest.fixture
def files(client):  # noqa: F811
    root = app.state.month_end.output_dir("2026-11")
    (root / "statements").mkdir(parents=True)
    (root / "statements" / "a.csv").write_bytes(b"line,usd\n")
    (root.parent.parent / "outside.txt").write_text("not for download")
    return client


def test_listed_files_can_be_downloaded(files):
    assert files.get(URL + "statements/a.csv").text == "line,usd\n"
    assert files.get(URL + "nope.csv").status_code == 404


@pytest.mark.parametrize(
    "name",
    [
        "..%2f..%2foutside.txt",
        "%2e%2e/%2e%2e/outside.txt",
        "statements%2f..%2f..%2f..%2foutside.txt",
        "..%5c..%5coutside.txt",
    ],
)
def test_path_traversal_is_refused(files, name):
    res = files.get(URL + name)
    assert res.status_code == 404 and "not for download" not in res.text


def test_absolute_path_is_refused(files):
    outside = app.state.month_end.output_dir("2026-11").parent.parent / "outside.txt"
    res = files.get(URL + str(outside.resolve()).replace("\\", "/").replace("/", "%2f"))
    assert res.status_code == 404
