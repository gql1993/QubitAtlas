"""No real project files are read by these boundary checks."""
from zipfile import ZipFile

import pytest

from scripts import pack_source as pack


@pytest.mark.parametrize("name", [
    "platform/.env", "platform/data/local.sqlite3", "platform/tmp/sample.py",
    "platform/scripts/local.json", "platform/static/v2/wafer.gds", "../platform/app/unsafe.py",
    "platform/tests/secrets.txt", "platform/app/private.dxf", "output/results.html",
])
def test_closed_package_scope(name):
    with pytest.raises(ValueError):
        pack.validate(name, b"example")


def test_reject_embedded_credentials_and_non_public_data():
    with pytest.raises(ValueError):
        pack.validate("platform/app/example.py", b"endpoint = 'https:" + b"//user:example@internal.invalid/'")
    with pytest.raises(ValueError):
        pack.validate(pack.Q3, b"{}")
    with pytest.raises(ValueError):
        pack.validate(pack.RABI+"templates/check.csv", b"private,counts")


def test_reproducible_zip_rejects_unexpected_extra_members(tmp_path):
    source = {"platform/app/example.py": b"print(1)"}
    a, b = tmp_path / "a.zip", tmp_path / "b.zip"
    pack.archive(a, source)
    pack.archive(b, source)
    assert a.read_bytes() == b.read_bytes()
    pack.extract_verified(a, source, tmp_path / "good")
    with ZipFile(b, "a") as archive:
        archive.writestr("../unexpected.dat", b"anything")
    with pytest.raises(ValueError):
        pack.extract_verified(b, source, tmp_path / "bad")
    assert not (tmp_path / "unexpected.dat").exists()
