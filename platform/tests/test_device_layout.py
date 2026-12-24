"""Only synthetic masks in isolated databases. No private layout is needed."""

import json

import gdstk
import pytest
from sqlalchemy.orm import Session

from app.storage import ArtifactStore
from app.v2 import device_layout as layout
from app.v2 import models as m
from app.v2.db import create_engine_for_url, create_schema
from app.v2.seed import seed_golden_cases


PROJECT = "PRJ-SQ01"
USER = "USR-SYSTEM"
DEVICE = "OBJ-Q1"


@pytest.fixture
def env(tmp_path):
    db = create_engine_for_url("sqlite://")
    create_schema(db)
    with Session(db) as session:
        seed_golden_cases(session)
        yield session, ArtifactStore(tmp_path), PROJECT
    db.dispose()


def _sample(tmp_path, *, other_root=False, repeats=2):
    # Deliberately use a non-micron GDS user unit.
    library = gdstk.Library(unit=2e-6, precision=1e-9)
    top = library.new_cell("CHIP")
    resonator = library.new_cell("RES")
    resonator.add(gdstk.rectangle((0, 0), (1, 2), layer=10, datatype=4))
    resonator.add(gdstk.Label("label only", (0, 0), layer=37))
    top.add(gdstk.rectangle((-1, -1), (3, 2), layer=10, datatype=0))
    top.add(gdstk.Reference(resonator, origin=(0, 10), columns=repeats, rows=1, spacing=(4, 0)))
    if other_root:
        library.new_cell("ISOLATED").add(gdstk.rectangle((0, 0), (5, 7), layer=61))
    path = tmp_path / "synthetic.gds"
    library.write_gds(path)
    return path.read_bytes()


def _upload(env, data, topcell="CHIP"):
    session, store, project = env
    blob = store.save_bytes(data, "synthetic.gds")
    session.add(m.Artifact(
        sha256=blob.sha256, byte_size=blob.byte_size, media_type=blob.media_type
    ))
    session.add(m.DesignDelivery(
        id="DLV-SYNTH", project_id=project, name="Synthetic", object_id="OBJ-CHIP",
        candidate_revision_id="REV-SYNTH", status="in_review",
    ))
    session.flush()
    session.add(m.DesignDeliveryRevision(
        id="REV-SYNTH", delivery_id="DLV-SYNTH", revision_no=1, external_revision="A",
        topcell=topcell, status="candidate", created_by=USER,
    ))
    session.flush()
    file = m.DeliveryFile(
        id="FILE-SYNTH", filename=blob.filename, byte_size=blob.byte_size, role="gds",
        delivery_revision_id="REV-SYNTH", artifact_sha=blob.sha256, media_type=blob.media_type,
    )
    session.add(file)
    session.commit()
    return file


def test_real_file_required_and_hierarchical_extents(env, tmp_path):
    assert layout.list_layouts(*env) == []
    file = _upload(env, _sample(tmp_path), topcell="")
    item, = layout.list_layouts(*env)
    assert item["sha256"] == file.artifact_sha
    assert item["status"] == "candidate"
    assert item["topcell"] == "CHIP"
    assert item["cells"] == ["CHIP", "RES"]
    assert item["cell_layers"]["RES"] == [{"layer": 10, "datatype": 4}]
    view = layout.preview(*env, file.id, "CHIP", 10, 4)
    assert view["unit"] == "µm"
    assert view["bbox"] == [[0, 20], [10, 24]]
    assert len(view["polygons"]) == view["polygon_count"] == 2
    assert not view["truncated"]
    json.dumps(view, allow_nan=False)
    assert layout.preview(*env, file.id, "RES", 10, 4)["bbox"] == [[0, 0], [2, 4]]


def test_repetition_truncation_preserves_full_bbox(env, tmp_path, monkeypatch):
    file = _upload(env, _sample(tmp_path, repeats=501))
    monkeypatch.setattr(layout, "MAX_VERTICES", 18)
    view = layout.preview(*env, file.id, "CHIP", 10, 4)
    assert view["polygon_count"] == 501 and view["truncated"]
    assert len(view["polygons"]) == 4
    assert view["bbox"] == [[0, 20], [4002, 24]]


def test_unreachable_root_and_bad_layer_not_selectable(env, tmp_path):
    file = _upload(env, _sample(tmp_path, other_root=True))
    item, = layout.list_layouts(*env)
    assert "ISOLATED" not in item["cells"]
    for invalid in [("ISOLATED", 61, 0), ("RES", 10, 0), ("RES", 37, 0),
                    ("RES", -1, 4), ("RES", 10, 65536), ("RES", True, 4)]:
        with pytest.raises(ValueError):
            layout.bind(*env, DEVICE, file.id, *invalid, USER)
    assert layout.bindings(*env) == []


@pytest.mark.parametrize("topcell", ["", "MISSING", "RES"])
def test_topcell_must_be_unambiguous_and_top_level(env, tmp_path, topcell):
    file = _upload(env, _sample(tmp_path, other_root=True), topcell=topcell)
    warnings = []
    assert layout.list_layouts(*env, warnings=warnings) == []
    assert "顶层" in warnings[0]
    with pytest.raises(ValueError, match="顶层"):
        layout.preview(*env, file.id, "CHIP", 10, 4)


def test_replacing_binding_is_transactional_and_preserves_history(env, tmp_path):
    session, store, _ = env
    file = _upload(env, _sample(tmp_path))
    first = layout.bind(*env, DEVICE, file.id, "RES", 10, 4, USER)
    assert "polygons" not in first
    assert first["object_revision_id"] == session.get(m.Object, DEVICE).current_revision_id
    session.commit()
    assert layout.bindings(*env) == [first]
    assert layout.bind(*env, DEVICE, file.id, "RES", 10, 4, USER) == first
    with pytest.raises(ValueError):
        layout.bind(*env, DEVICE, file.id, "RES", 10, 0, USER)
    assert layout.bindings(*env) == [first]
    second = layout.bind(*env, DEVICE, file.id, "CHIP", 10, 0, USER)
    assert second["edge_id"] != first["edge_id"]
    assert session.get(m.DependencyEdge, first["edge_id"]).status == "retired"
    assert layout.bindings(*env) == [second]
    session.rollback()
    assert layout.bindings(*env) == [first]
    assert layout.unbind(session, PROJECT, DEVICE) == 1
    assert layout.unbind(session, PROJECT, DEVICE) == 0
    assert layout.bindings(*env) == []
    assert store.path_for(file.artifact_sha).is_file()


def test_file_owner_target_and_edge_scoped_to_project(env, tmp_path):
    session, store, _ = env
    file = _upload(env, _sample(tmp_path))
    assert layout.list_layouts(session, store, "OTHER") == []
    with pytest.raises(ValueError):
        layout.bind(session, store, "OTHER", DEVICE, file.id, "RES", 10, 4, USER)
    with pytest.raises(ValueError):
        layout.bind(*env, "UNKNOWN", file.id, "RES", 10, 4, USER)
    layout.bind(*env, DEVICE, file.id, "RES", 10, 4, USER)
    assert layout.bindings(session, store, "OTHER") == []
    with pytest.raises(ValueError):
        layout.unbind(session, "OTHER", DEVICE)
    session.get(m.Object, "OBJ-CHIP").project_id = "OTHER"
    assert layout.list_layouts(*env) == []
    assert layout.bindings(*env)[0]["stale"]


def test_object_and_revision_changes_and_file_drift(env, tmp_path):
    session, store, _ = env
    file = _upload(env, _sample(tmp_path))
    first = layout.bind(*env, DEVICE, file.id, "CHIP", 10, 0, USER)
    session.commit()
    obj = session.get(m.Object, DEVICE)
    obj.current_revision_id = "REV-NEW"
    assert "对象修订" in layout.bindings(*env)[0]["reason"]
    with pytest.raises(ValueError, match="当前修订"):
        layout.bind(*env, DEVICE, file.id, "RES", 10, 4, USER)
    obj.current_revision_id = first["object_revision_id"]
    rev = session.get(m.DesignDeliveryRevision, "REV-SYNTH")
    delivery = session.get(m.DesignDelivery, "DLV-SYNTH")
    rev.status = delivery.status = "verified"
    delivery.current_revision_id = rev.id
    delivery.candidate_revision_id = None
    assert not layout.bindings(*env)[0]["stale"]
    assert layout.bindings(*env)[0]["status"] == "verified"
    rev.status = "superseded"
    assert layout.bindings(*env)[0]["stale"]
    rev.status = "verified"
    path = store.path_for(file.artifact_sha)
    path.write_bytes(b"x" * file.byte_size)
    assert "SHA-256" in layout.bindings(*env)[0]["reason"]
    with pytest.raises(ValueError, match="SHA-256"):
        layout.preview(*env, file.id, "CHIP", 10, 0)
    path.unlink()
    assert layout.list_layouts(*env) == []
    assert layout.bindings(*env)[0]["stale"]


@pytest.mark.parametrize("data", [b"not a mask", b"\x00\x06\x00\x02\x02Xjunk"])
def test_corrupt_gds_omitted(env, data):
    file = _upload(env, data)
    assert layout.list_layouts(*env) == []
    with pytest.raises(ValueError):
        layout.preview(*env, file.id, "CHIP", 10, 0)
