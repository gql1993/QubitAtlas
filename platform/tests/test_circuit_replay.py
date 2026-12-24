from hashlib import sha256
import io
import json
import pytest
from reportlab.pdfgen.canvas import Canvas
from app.v2 import circuit_bridge, circuit_model, circuit_replay, draft_topology, drawing_entities
from app.v2.device_solver import digest


def _page():
    stream = io.BytesIO()
    c = Canvas(stream, pagesize=(300, 300))
    c.drawString(40, 20, "Cover")
    c.showPage()
    c.line(80, 60, 80, 147)
    for y in (147, 153):
        c.rect(68, y, 24, 1, stroke=0, fill=1)
    c.line(80, 154, 80, 240)
    c.drawString(48, 143, "Cr")
    coil = c.beginPath()
    coil.moveTo(180, 120)
    for y in range(120, 180, 10):
        coil.curveTo(195, y, 195, y+10, 180, y+10)
    c.drawPath(coil)
    c.line(180, 60, 180, 120)
    c.line(180, 180, 180, 240)
    c.drawString(199, 148, "Lr")
    c.line(80, 60, 180, 60)
    c.line(80, 240, 180, 240)
    c.showPage()
    c.save()
    return stream.getvalue()


def _model_digest(report):
    return digest({k: report[k] for k in ("source", "object_revision_id", "mode", "candidate_sha256", "model")})


def _report(raw, kind, mode="source", dwg=None):
    graph = draft_topology.analyze(raw, kind, 2 if kind == "pdf" else 1)
    candidate, = circuit_model.discover(graph)["candidates"]
    choice = dict(candidate_id=candidate["id"], confirmed=True, origin="example",
                  parameters={f["key"]: f["example"] for f in candidate["fields"]})
    model = circuit_model.simulate(graph, choice)
    sha = sha256(raw).hexdigest()
    primary = sha256(dwg).hexdigest() if dwg else sha
    source = dict(page=graph["page"], sha256=primary if mode == "source" else "a"*64,
                  filename="A.dwg" if dwg else "A."+kind)
    files = {}
    if dwg:
        files["source.dxf"] = sha if mode == "source" else "b"*64
    if mode != "source":
        files["candidate.dxf"] = sha
        if dwg:
            files["candidate.dwg"] = primary
    data = dict(schema="QA-CIRCUIT-ARCHIVE/1", source=source, object_revision_id="obj1", files=files,
                mode=mode, candidate_sha256=primary if mode != "source" else None, model=model,
                result=graph, selection=choice, vector_sha256=sha)
    if mode == "station":
        data["station_report"] = dict(simulation_ready=True, candidate_sha256=primary, after_dxf_sha256=sha)
    data["model_sha256"] = _model_digest(data)
    return json.loads(json.dumps(data, sort_keys=True, allow_nan=False))


@pytest.fixture(scope="module")
def vectors():
    pdf = _page()
    report = _report(pdf, "pdf")
    dxf = circuit_bridge.equivalent(report["result"], report["model"], report["model_sha256"])
    return {"pdf": pdf, "dxf": dxf}


@pytest.mark.parametrize("kind,mode", [("pdf", "source"), ("dxf", "source"), ("dxf", "preview"),
                                       ("dxf", "station")])
def test_check_archive_and_external_vector(tmp_path, vectors, capsys, kind, mode):
    data = _report(vectors[kind], kind, mode, b"AC1032-standin" if mode == "station" else None)
    file = tmp_path / "circuit.json"
    file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    vector = tmp_path / ("A." + kind.upper())
    vector.write_bytes(vectors[kind])
    assert circuit_replay.verify(file) == data["model"]
    assert circuit_replay.verify(file, vector) == data["model"]
    archive_hash = sha256(file.read_bytes()).hexdigest()
    circuit_replay.main([str(file), "--sha256", archive_hash, "--vector", str(vector)])
    output = capsys.readouterr().out
    assert "重新识别" in output and "谐振频率" in output
    with pytest.raises(ValueError, match="SHA-256"):
        circuit_replay.verify(file, expected_sha256="f"*64)
    vector.write_bytes(vector.read_bytes() + b" ")
    with pytest.raises(ValueError, match="摘要"):
        circuit_replay.verify(file, vector)


@pytest.mark.parametrize("mode", ["source", "preview", "station"])
def test_native_input_requires_both_dwg_and_exchange_digests(tmp_path, vectors, monkeypatch, mode):
    path = tmp_path / "input.dwg"
    path.write_bytes(b"AC1032-standin")
    data = _report(vectors["dxf"], "dxf", mode, path.read_bytes())
    monkeypatch.setattr(drawing_entities, "to_dxf", lambda raw: vectors["dxf"])
    assert circuit_replay.replay(data, path) == data["model"]
    monkeypatch.setattr(drawing_entities, "to_dxf", lambda raw: vectors["dxf"]+b" ")
    with pytest.raises(ValueError, match="candidate.dxf" if mode == "station" else "摘要"):
        circuit_replay.replay(data, path)

    def unavailable(raw):
        raise RuntimeError("CAD not installed")

    monkeypatch.setattr(drawing_entities, "to_dxf", unavailable)
    with pytest.raises(ValueError, match="转换"):
        circuit_replay.replay(data, path)
    path.write_bytes(b"AC1032-wrong")
    with pytest.raises(ValueError, match="DWG 与本次分析"):
        circuit_replay.replay(data, path)


@pytest.mark.parametrize("changed", ["source", "graph", "hash", "parameters", "curve", "mode", "page"])
def test_reject_inconsistent_archive_even_without_external_file(vectors, changed):
    report = _report(vectors["pdf"], "pdf")
    if changed == "source":
        report["source"]["filename"] = "replaced.pdf"
    elif changed == "graph":
        report["result"]["components"][0]["label"] = "Edited"
    elif changed == "hash":
        report["vector_sha256"] = "0"*64
    elif changed == "parameters":
        report["selection"]["parameters"]["capacitance_ff"] += 5
    elif changed == "mode":
        report["mode"] = "station"
        report["model_sha256"] = _model_digest(report)
    elif changed == "page":
        report["source"]["page"] = 1
        report["model_sha256"] = _model_digest(report)
    else:
        report["model"]["curve"]["points"][3]["y"] += .1
        report["model_sha256"] = _model_digest(report)
    with pytest.raises(ValueError):
        circuit_replay.replay(report)


def test_external_reanalysis_checks_topology_not_only_source_bytes(tmp_path, vectors):
    data = _report(vectors["pdf"], "pdf")
    path = tmp_path / "source.pdf"
    path.write_bytes(vectors["pdf"])
    data["result"]["nets"][0]["segments"][0][0] += .1
    with pytest.raises(ValueError, match="重新识别"):
        circuit_replay.replay(data, path)


def test_reject_station_status_and_missing_projection_index(vectors):
    data = _report(vectors["dxf"], "dxf", "station", b"AC1032-standin")
    data["station_report"]["simulation_ready"] = False
    with pytest.raises(ValueError, match="工作站"):
        circuit_replay.replay(data)
    data["station_report"]["simulation_ready"] = True
    del data["files"]["candidate.dxf"]
    with pytest.raises(ValueError, match="候选图"):
        circuit_replay.replay(data)


@pytest.mark.parametrize("raw", [b"{}", b"{", b'{"key": 0, "key": 1}', b""])
def test_invalid_report_does_not_succeed(tmp_path, raw):
    path = tmp_path / "circuit.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        circuit_replay.verify(path)
    with pytest.raises(SystemExit) as exc:
        circuit_replay.main([str(path)])
    assert exc.value.code != 0


def test_size_limits_for_archive_and_vector(tmp_path, vectors, monkeypatch):
    path = tmp_path / "input.pdf"
    monkeypatch.setattr(circuit_replay, "_MIB", 1)
    path.write_bytes(b"x"*97)
    with pytest.raises(ValueError, match="96 MiB"):
        circuit_replay.verify(path)
    with pytest.raises(ValueError, match="32 MiB"):
        circuit_replay.replay(_report(vectors["pdf"], "pdf"), path)
