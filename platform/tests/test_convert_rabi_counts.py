"""Synthetic fixture tests for the local conversion adapter only."""

import hashlib
import json

import numpy as np
import pytest

from app.v2.rabi_analysis import CHECK_HEADER, SCAN_HEADER, _rows
from scripts.convert_rabi_counts import main


SCAN_IQ = "sample_serial,run_id,block_id,drive_hz,duration_ns,shot_index,shots,I,Q"
CHECK_IQ = "sample_serial,run_id,block_id,sequence,pulse_ns_per_X,shot_index,shots,I,Q"


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "classifier.json").write_text(json.dumps({
        "sample_serial": "S1", "calibration_run_id": "C1", "w_i": -1, "w_q": 2,
        "threshold": 0.5,
    }))
    (tmp_path / "a.csv").write_text(
        SCAN_IQ + "\nS1,A1,b,5000000000,25,0,2,1,0\nS1,A1,b,5000000000,25,1,2,0.5,0.5\n"
    )
    return tmp_path


def _a():
    main(["scan", "a.csv", "scan.csv", "--format", "iq-csv", "--classifier", "classifier.json"])


def _b():
    main(["check", "b.csv", "check.csv", "--format", "iq-csv",
          "--frozen-scan", "scan.csv.json"])


def test_csv_projection_tie_frozen_classifier_and_hashes(work):
    _a()
    raw = (work / "scan.csv").read_bytes()
    counts = _rows(raw, SCAN_HEADER)[0]
    assert (counts["n0"], counts["n1"], counts["n_other"], counts["shots"]) == (1, 1, 0, 2)
    a = json.loads((work / "scan.csv.json").read_bytes())
    assert a["source_sha256"] == hashlib.sha256((work / "a.csv").read_bytes()).hexdigest()
    assert a["output_sha256"] == hashlib.sha256(raw).hexdigest()
    (work / "b.csv").write_text(CHECK_IQ + "\n" + "".join(
        f"S1,B1,b,{seq},{pulse},{index},2,0,{q}\n"
        for seq, pulse, q in [("I", 0, 0), ("X", 25, 1), ("XX", 25, 0)]
        for index in range(2)
    ))
    (work / "classifier.json").write_text("{}")  # B reads only the frozen A record.
    _b()
    check = _rows((work / "check.csv").read_bytes(), CHECK_HEADER)
    assert [row["n1"] for row in check] == [0, 2, 0]
    b = json.loads((work / "check.csv.json").read_bytes())
    assert b["classifier"] == a["classifier"]
    assert b["frozen_scan_sha256"] == a["output_sha256"]


@pytest.mark.parametrize("detail", [
    "0,1,0,0", "0,2,0,0", "0,2,0,0\nS1,A1,b,1,10,0,2,1,0",
    "0,2,nan,1", "0,2,1,0\nS1,A1,b,1,10,1,3,1,0",
])
def test_reject_averages_missing_or_duplicate_shots(work, detail):
    (work / "a.csv").write_text(f"{SCAN_IQ}\nS1,A1,b,1,10,{detail}\n")
    with pytest.raises(SystemExit):
        _a()
    assert not (work / "scan.csv").exists()
    assert not (work / "scan.csv.json").exists()


def test_reject_classifier_replacement_stale_scan_and_reused_run(work):
    _a()
    (work / "b.csv").write_text(CHECK_IQ + "\nS1,A1,b,I,0,0,2,0,0\nS1,A1,b,I,0,1,2,1,0\n")
    with pytest.raises(SystemExit):
        main(["check", "b.csv", "b_out.csv", "--format", "iq-csv",
              "--classifier", "classifier.json"])
    with pytest.raises(SystemExit):
        _b()
    (work / "scan.csv").write_bytes(b"edited")
    with pytest.raises(SystemExit):
        _b()
    assert not (work / "check.csv").exists()


def test_reject_modified_frozen_classifier(work):
    _a()
    path = work / "scan.csv.json"
    frozen = json.loads(path.read_bytes())
    frozen["classifier"]["threshold"] = 123
    path.write_text(json.dumps(frozen))
    (work / "b.csv").write_text(CHECK_IQ + "\nS1,B1,b,I,0,0,2,0,0\nS1,B1,b,I,0,1,2,1,0\n")
    with pytest.raises(SystemExit):
        _b()


@pytest.mark.parametrize("name", ["scan.csv", "scan.csv.json"])
def test_never_overwrite_existing_files(work, name):
    (work / name).write_bytes(b"keep")
    with pytest.raises(SystemExit):
        _a()
    assert (work / name).read_bytes() == b"keep"


def test_hdf5_counts_preserve_other(work):
    h5py = pytest.importorskip("h5py")
    dtype = list(zip(CHECK_HEADER.split(","), ["S8"] * 4 + ["f8"] + ["i8"] * 4))
    rows = np.array([(b"S1", b"B1", b"b", seq, t, 8, 1, 1, 10)
                     for seq, t in [(b"I", 0), (b"X", 25), (b"XX", 25)]], dtype=dtype)
    with h5py.File("x.h5", "w") as f:
        f.create_dataset("records", data=rows)
    main(["check", "x.h5", "out.csv", "--format", "counts-h5"])
    counts = _rows((work / "out.csv").read_bytes(), CHECK_HEADER)
    assert [r["n_other"] for r in counts] == [1, 1, 1]
    assert json.loads((work / "out.csv.json").read_bytes())["dataset"] == "/records"


def test_hdf5_iq_matches_csv(work):
    h5py = pytest.importorskip("h5py")
    _a()
    dtype = list(zip(SCAN_IQ.split(","), ["S8"] * 3 + ["i8", "f8", "i8", "i8", "f8", "f8"]))
    rows = np.array([(b"S1", b"A1", b"b", 5000000000, 25, i, 2, x, y)
                     for i, x, y in [(0, 1, 0), (1, 0.5, 0.5)]], dtype=dtype)
    with h5py.File("x.h5", "w") as file:
        file.create_dataset("records", data=rows)
    main(["scan", "x.h5", "out.csv", "--format", "iq-h5", "--classifier", "classifier.json"])
    assert _rows((work / "out.csv").read_bytes(), SCAN_HEADER) == _rows(
        (work / "scan.csv").read_bytes(), SCAN_HEADER
    )


def test_reject_hdf5_external_and_averaged_inputs(work):
    h5py = pytest.importorskip("h5py")
    for item in [h5py.ExternalLink("other.h5", "data"), np.zeros((10, 2))]:
        with h5py.File("x.h5", "w") as file:
            file["records"] = item
        with pytest.raises(SystemExit):
            main(["scan", "x.h5", "out.csv", "--format", "iq-h5",
                  "--classifier", "classifier.json"])
    assert not (work / "out.csv").exists()
