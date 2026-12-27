"""validate_yaaddi_file must not crash on a bad meta value and must require every file the app's zip reader needs."""
import importlib.util
import io
import zipfile
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "validate_course", Path(__file__).parent.parent / "python-basics" / "validate_course.py"
)
vc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vc)


def make(tmp_path, names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for n in names:
            zf.writestr(n, "x")
    (tmp_path / "c.yaaddi").write_bytes(b"YADI\x01\x01" + buf.getvalue())


def errors(tmp_path, value):
    report = vc.Report("t")
    vc.validate_yaaddi_file(str(tmp_path), {"yaaddiFile": value}, report)
    return report.errors


@pytest.mark.parametrize("value", [123, True, ["c.yaaddi"], {"a": 1}])
def test_a_non_string_yaaddi_file_is_skipped_not_a_crash(tmp_path, value):
    assert errors(tmp_path, value) == []


@pytest.mark.parametrize("missing", ["meta.csv", "units.csv", "cards.csv", "glossary.csv"])
def test_each_required_csv_is_checked(tmp_path, missing):
    make(tmp_path, [n for n in ("meta.csv", "units.csv", "cards.csv", "glossary.csv") if n != missing])
    assert any(missing in e for e in errors(tmp_path, "c.yaaddi"))


def test_a_complete_payload_passes(tmp_path):
    make(tmp_path, ["meta.csv", "units.csv", "cards.csv", "glossary.csv"])
    assert errors(tmp_path, "c.yaaddi") == []
