"""SQ-01 Rabi case archive. Keep the A snapshot separate from later B observations.

The server always derives results and ZIP contents from original count tables.
No untrusted ZIP, executable, or native instrument file is opened by a parser.
"""
from __future__ import annotations

from datetime import datetime, timezone
import io
import json
import math
from typing import Annotated
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, field_validator
from sqlalchemy import select

from . import device_chain, models as m, rabi_replay as replay
from .measurement_import import _parse_timestamp, demo_label
from .rabi_review import build_review
from .readiness_study import PROJECT, _samples


SCHEMA = "sq01-rabi-archive-v1"
ROLE = "rabi_case_card"
PACKAGE = "rabi_review_zip"
Probability = Annotated[StrictFloat, Field(ge=0, le=1)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Conditions(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)
    measured_at: str = Field(min_length=1, max_length=64)
    temperature_k: StrictFloat = Field(gt=0)
    power_dbm: StrictFloat
    reference_plane: str = Field(min_length=1, max_length=200)
    flux_phi0: StrictFloat

    @field_validator("measured_at")
    @classmethod
    def timestamp(cls, value):
        return _parse_timestamp(value).isoformat()


class Freeze(Conditions):
    sample_id: str = Field(min_length=1, max_length=80)
    recipe_revision_id: str = Field(min_length=1, max_length=80)
    calibration_at: str = Field(min_length=1, max_length=64)
    frozen_at: str = Field(min_length=1, max_length=64)
    scan_sha256: Digest
    pulse_ns: StrictFloat = Field(gt=0, le=1_000_000)
    clock_ns: StrictFloat = Field(gt=0)
    min_contrast: Probability
    max_return_error: Probability
    max_other_fraction: Probability
    decision_rule: str = Field(min_length=1, max_length=1200)

    @field_validator("calibration_at", "frozen_at")
    @classmethod
    def timestamps(cls, value):
        return _parse_timestamp(value).isoformat()


class Check(Conditions):
    frozen_zip_sha256: Digest
    check_sha256: Digest


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _json(raw):
    try:
        value = json.loads(raw)
        require(isinstance(value, dict), "须提供 JSON 对象")
        replay.encode(value)  # reject non-finite numbers
        return value
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ValueError("JSON 格式无效，请核对仪器记录和数字") from exc


def _recipe(session, store):
    rows = session.execute(select(m.TestRecipeRevision, m.DrawingRevision, m.Drawing, m.TestRecipe)
        .join(m.TestRecipe, m.TestRecipe.id == m.TestRecipeRevision.recipe_id)
        .join(m.DrawingRevision, m.DrawingRevision.id == m.TestRecipeRevision.drawing_revision_id)
        .join(m.Drawing, m.Drawing.id == m.DrawingRevision.drawing_id)
        .where(m.TestRecipe.project_id == PROJECT, m.TestRecipe.kind == "rabi", m.TestRecipe.status == "active",
               m.TestRecipeRevision.status.in_(("candidate", "current")), m.Drawing.project_id == PROJECT,
               m.Drawing.status != "withdrawn", m.DrawingRevision.status.in_(("candidate", "verified")))
        .order_by(m.TestRecipe.id, m.TestRecipeRevision.revision_no.desc()))
    result = []
    for rev, source, drawing, recipe in rows:
        if rev.status == "current" and rev.id != recipe.current_revision_id:
            continue
        if (source.id not in (drawing.current_revision_id, drawing.candidate_revision_id)
                or not device_chain._verified_file(store, source.artifact_sha)):
            continue
        result.append({"recipe_id": recipe.id, "name": recipe.name, "revision_id": rev.id,
                       "revision_no": rev.revision_no, "status": rev.status, "drawing_id": drawing.id,
                       "drawing_revision_id": source.id, "drawing_status": source.status,
                       "drawing_sha256": source.artifact_sha, "number": drawing.number,
                       "content_sha256": replay.digest(replay.encode(rev.content))})
    return result


def _asset(session, store, data, filename, media):
    upload = store.save_bytes(data, filename, media)
    require(device_chain._verified_file(store, upload.sha256), "已有原件损坏，请恢复后再归档")
    if session.get(m.Artifact, upload.sha256) is None:
        session.add(m.Artifact(sha256=upload.sha256, byte_size=upload.byte_size, media_type=media))
        session.flush()
    return upload.sha256


def _link(session, mid, actor_id, role, name, digest):
    session.add(m.ArtifactLink(id="ART-"+uuid4().hex, owner_type="measurement_run", owner_id=mid,
                               artifact_sha=digest, role=role, filename=name, created_by=actor_id))


def _measurement_id(sid, run_id):
    return "MEA-RB-" + replay.digest(replay.encode([PROJECT, sid, run_id]))[:48]


def _entries(session, mid=None):
    statement = (select(m.MeasurementRun, m.Sample, m.ArtifactLink)
        .join(m.Sample, m.Sample.id == m.MeasurementRun.sample_id)
        .join(m.ArtifactLink, m.ArtifactLink.owner_id == m.MeasurementRun.id)
        .where(m.Sample.project_id == PROJECT, m.Sample.object_id == "OBJ-CHIP",
               m.MeasurementRun.object_id == "OBJ-Q1", m.MeasurementRun.kind == "rabi",
               m.ArtifactLink.owner_type == "measurement_run", m.ArtifactLink.role == ROLE))
    if mid:
        statement = statement.where(m.MeasurementRun.id == mid)
    return session.execute(statement.order_by(m.MeasurementRun.created_at.desc(), m.MeasurementRun.id)).all()


def _summary(session, store, run, sample, link):
    path = device_chain._verified_file(store, link.artifact_sha)
    require(path and path.stat().st_size <= 1_048_576, "归档卡片缺失、过大或摘要不符")
    card = _json(path.read_bytes())
    require(card.get("schema") == SCHEMA and card.get("id") == run.id
            and card.get("sample_id") == sample.id and card.get("sample_serial") == sample.serial_number
            and card.get("counts_sha256") == run.raw_artifact_sha
            and card["recipe"]["drawing_revision_id"] == run.drawing_revision_id, "归档卡与样品、测次或图纸不符")
    observed = card["conditions"]
    measured = run.measured_at
    if measured.tzinfo is None:
        measured = measured.replace(tzinfo=timezone.utc)
    require(_parse_timestamp(observed["measured_at"]) == measured
            and all(observed[k] == getattr(run,k) for k in ("temperature_k","power_dbm","reference_plane")),
            "登记工况与原始归档卡发生冲突")
    saved = session.scalars(select(m.MeasurementCondition).where(
        m.MeasurementCondition.measurement_id == run.id, m.MeasurementCondition.name == "flux_phi0")).all()
    require(len(saved) == 1 and saved[0].value == observed["flux_phi0"] and saved[0].unit == "Φ0",
            "登记磁通与归档卡发生冲突")
    packages = session.scalars(select(m.ArtifactLink.artifact_sha).where(
        m.ArtifactLink.owner_type == "measurement_run", m.ArtifactLink.owner_id == run.id,
        m.ArtifactLink.role == PACKAGE)).all()
    require(packages == [card.get("zip_sha256")], "归档复算包引用不一致")
    return card


def inventory(session, store):
    items = []
    for entry in _entries(session):
        try:
            card = _summary(session, store, *entry)
            items.append({**card, "measurement_status": entry[0].status,
                          "sample_status": entry[1].status, "card_sha256": entry[2].artifact_sha})
        except ValueError as exc:
            items.append({"id": entry[0].id, "error": str(exc)})
    return {"items": items, "samples": [{"id": s.id, "serial_number": s.serial_number}
            for s in _samples(session).values()], "recipes": _recipe(session, store)}


def _read_blob(store, digest):
    path = device_chain._verified_file(store, digest)
    require(path, "归档原件或复算包缺失、摘要不符")
    return path.read_bytes()


def _load(session, store, mid):
    entries = _entries(session, mid)
    require(len(entries) == 1, "未找到唯一的 SQ-01 归档测次")
    card = _summary(session, store, *entries[0])
    counts = _read_blob(store, card["counts_sha256"])
    package = _read_blob(store, card["zip_sha256"])
    return card, counts, package, entries[0][0]


def _unpack(raw, card):
    # The ZIP is created here on the server and checked against its stored SHA-256.
    try:
        with ZipFile(io.BytesIO(raw)) as z:
            result = _json(z.read("expected/results.json"))
            missing = [key for key in card["files"] if key not in {"scan", "check"}]
            files = {key: z.read("evidence/"+key+(".json" if key.endswith("_json") else ".bin"))
                     for key in missing}
            for key, content in files.items():
                require(replay.digest(content) == card["files"][key]["sha256"], "归档附件摘要不一致")
            copy = _json(z.read("evidence/case_card.json"))
            require(copy == {k:v for k,v in card.items() if k != "zip_sha256"}, "归档卡片与包内记录不一致")
            return result, files
    except (KeyError, OSError, BadZipFile) as exc:
        raise ValueError("归档包缺件或无法读取") from exc


def _recalculate(card, scan, check, package):
    expected, files = _unpack(package, card)
    require(card["files"]["scan"]["sha256"] == replay.digest(scan)
            and (not check or card["files"]["check"]["sha256"] == replay.digest(check)),
            "归档卡片与原始计数摘要不一致")
    with ZipFile(io.BytesIO(package)) as z:
        require(z.read("raw/scan.csv") == scan and (not check or z.read("raw/check.csv") == check),
                "包内计数与归档原件不一致")
    computed = replay.analyze_counts(scan, check, card["freeze"]["pulse_ns"], card["freeze"]["scan_sha256"])
    replay.compare(expected, computed)
    return computed, files


def open_case(session, store, mid):
    card, raw, bundle, run = _load(session, store, mid)
    check = None
    scan = raw
    if card["stage"] == "B":
        prior, scan, a_package, _ = _load(session, store, card["parent_id"])
        require(prior["stage"] == "A" and prior["zip_sha256"] == card["conditions"]["frozen_zip_sha256"]
                and prior["freeze"] == card["freeze"], "未能核对原冻结 A 记录")
        _recalculate(prior, scan, None, a_package)
        check = raw
    result, _ = _recalculate(card, scan, check, bundle)
    return card, result, bundle, scan, check


def _check_classifier(files, serial):
    obj = _json(files["classifier_json"])
    run = obj.get("calibration_run_id")
    require(obj.get("sample_serial") == serial and isinstance(run, str) and 0 < len(run.strip()) <= 96
            and run == run.strip() and not demo_label(run), "分类器须注明相同样品和独立的读出标定测次编号")
    if not (isinstance(obj.get("rule"), str) and obj["rule"].strip()):
        require(all(type(obj.get(k)) in (float, int) and math.isfinite(obj[k]) for k in ("w_i", "w_q", "threshold"))
                and bool(obj["w_i"] or obj["w_q"]), "分类器需注明判别规则或线性 IQ 权重和阈值")
    if obj.get("calibration_sha256"):
        require(obj["calibration_sha256"] == replay.digest(files["calibration"]), "判别器与读出标定原件摘要不符")
    return run


def _conversion(stage, serial, run_id, files, raw, prior):
    key = "scan" if stage == "A" else "check"
    source, audit = files.get(key+"_source"), files.get(key+"_conversion_json")
    require(bool(source) == bool(audit), "转换后的计数须同时附采集原件和转换 JSON")
    if stage == "B":
        require(bool(prior.get("scan_source")) == bool(source), "A、B 的输入途径不同，请核对计数原件")
    if not source:
        return
    record = _json(audit)
    if stage == "B":
        require(_json(prior["scan_conversion_json"]).get("format") == record.get("format"),
                "A、B 的原始格式不同，请核对转换记录")
    require(record.get("stage") == key and record.get("format") in ("counts-h5", "iq-h5", "iq-csv")
            and record.get("source_sha256") == replay.digest(source)
            and record.get("output_sha256") == replay.digest(raw)
            and record.get("sample_serial") == serial and record.get("run_id") == run_id,
            "转换记录中的批次、样品、输入或计数摘要不一致")
    if record["format"].startswith("iq"):
        classifier = (prior if prior else files)["classifier_json"]
        require(record.get("classifier_sha256") == replay.digest(classifier)
                and record.get("classifier") == _json(classifier), "IQ 分类器已变更")
        if stage == "B":
            require(record.get("frozen_scan_sha256") == prior["counts_sha256"]
                    and record.get("frozen_sidecar_sha256") == replay.digest(prior["scan_conversion_json"]),
                    "B 的 IQ 转换记录未引用原冻结 A")


def _file_meta(files, names):
    return {key: {"filename": names[key], "sha256": replay.digest(data), "bytes": len(data)}
            for key, data in files.items()}


def _validate_recipe(recipes, revision_id):
    recipe = next((r for r in recipes if r["revision_id"] == revision_id), None)
    require(recipe, "所选 Rabi 配方修订或关联图纸无效，须核对配方、修订及原件")
    return recipe


def _unique(session, sample_id, run_id, digest):
    mid = _measurement_id(sample_id, run_id)
    require(not demo_label(run_id), "演示批次不能归档为待查实验")
    require(not session.get(m.MeasurementRun, mid), "同样品及采集编号已经归档")
    require(not session.scalar(select(m.MeasurementRun.id).where(m.MeasurementRun.raw_artifact_sha == digest)),
            "该计数文件已入库，不能重复登记")
    return mid


def _persist(session, store, actor, card, result, scan, check, files, count_name):
    stage, mid = card["stage"], card["id"]
    metadata = card["conditions"] if stage == "B" else card["freeze"]
    package = build_review(result, scan=scan, check=check, evidence={**files,"case_card":replay.encode(card)})
    package_sha = _asset(session, store, package, mid+".zip", "application/zip")
    card["zip_sha256"] = package_sha
    card_sha = _asset(session, store, replay.encode(card), mid+".json", "application/json")
    sha = _asset(session, store, check if check is not None else scan, count_name, "text/csv")
    record = m.MeasurementRun(id=mid, sample_id=card["sample_id"], object_id="OBJ-Q1", kind="rabi",
        measured_at=_parse_timestamp(metadata["measured_at"]), temperature_k=metadata["temperature_k"],
        power_dbm=metadata["power_dbm"], reference_plane=metadata["reference_plane"], filename=count_name,
        raw_artifact_sha=sha, drawing_revision_id=card["recipe"]["drawing_revision_id"], status="recorded",
        notes=f"Rabi {stage} · {card['run_id']} · 归档待复核", created_by=actor.principal_id)
    session.add(record)
    session.flush()
    _link(session, mid, actor.principal_id, "raw", count_name, sha)
    _link(session, mid, actor.principal_id, ROLE, mid+".json", card_sha)
    _link(session, mid, actor.principal_id, PACKAGE, mid+".zip", package_sha)
    for field, value, unit in (("flux_phi0",metadata["flux_phi0"],"Φ0"),
                                ("pulse_ns",card["freeze"]["pulse_ns"],"ns"),
                                ("drive_hz",result["drive_hz"],"Hz")):
        session.add(m.MeasurementCondition(id="COND-"+uuid4().hex,measurement_id=mid,name=field,
                                          value=value,unit=unit,source=SCHEMA))
    inputs = [("test_recipe",card["recipe"]["recipe_id"],card["recipe"]["revision_id"],card["recipe"]["drawing_sha256"]),
              ("measurement_run",mid,None,sha)]
    if stage == "B":
        inputs.append(("measurement_run", card["parent_id"], None, card["conditions"]["frozen_zip_sha256"]))
    for kind, identifier, rev, digest in inputs:
        session.add(m.ProvenanceEdge(id="PROV-"+uuid4().hex, input_type=kind, input_id=identifier,
            input_revision=rev, output_type="rabi_review", output_id=mid, artifact_sha=digest,relation="produced_from"))
    session.add(m.AuditEvent(id="EVT-"+uuid4().hex, actor_id=actor.principal_id,
        actor_role=",".join(sorted(actor.roles))[:80] if actor.authenticated else "system",
        action="archive_rabi_"+stage.lower(), entity_type="measurement_run", entity_id=mid,
        metadata_={"package_sha256": package_sha, "card_sha256":card_sha, "parent_id":card.get("parent_id")}))
    session.commit()
    return card


def archive(session, store, actor, config, uploads, parent_id=None):
    stage = "B" if parent_id else "A"
    info = config.model_dump()
    now = datetime.now(timezone.utc)
    measured = _parse_timestamp(config.measured_at)
    require(measured <= now, "采集时间不能在未来")
    key = "check" if parent_id else "scan"
    names = {k: name for k, (name, _) in uploads.items()}
    files = {k: data for k, (_, data) in uploads.items()}
    raw = files.pop(key)
    require(all(not demo_label(n) for n in names.values()), "演示文件不能归档为待查实验")
    samples = _samples(session)
    previous = {}
    warnings = ["样品、采集时间、判别与实发波形由提交方提供，摘要仅核对内容，待独立审查。"]
    if parent_id:
        a, scan, package, run = _load(session, store, parent_id)
        require(a["stage"] == "A" and run.status != "rejected" and config.frozen_zip_sha256 == a["zip_sha256"],
                "请选择有效、摘要一致的冻结 A 记录")
        freeze = a["freeze"]
        old = a["recipe"]
        recipe = _validate_recipe(_recipe(session, store), old["revision_id"])
        require(all(recipe[k] == old[k] for k in ("content_sha256","drawing_revision_id","drawing_sha256")),
                "配方或关联图纸已改变")
        require(measured > _parse_timestamp(freeze["frozen_at"]), "B 采集时间须晚于 A 冻结时间")
        if measured <= _parse_timestamp(a["archived_at"]):
            warnings.append("B 的申报采集时间早于 A 的服务器归档时间，须另核验当时独立留存的冻结证据。")
        require(replay.digest(raw) == config.check_sha256, "B 计数摘要与页面不一致")
        _, previous = _recalculate(a, scan, None, package)
        previous["counts_sha256"] = a["counts_sha256"]
        for k in ("temperature_k","power_dbm","reference_plane","flux_phi0"):
            if info[k] != freeze[k]:
                warnings.append(k + " 与 A 工况不同，先核对条件映射。")
        check = raw
    else:
        freeze = info
        recipe = _validate_recipe(_recipe(session, store), config.recipe_revision_id)
        require(_parse_timestamp(config.calibration_at) < measured <= _parse_timestamp(config.frozen_at) <= now,
                "请核对读出标定、扫描、冻结和当前时间的先后顺序")
        ticks = config.pulse_ns / config.clock_ns
        require(math.isfinite(ticks) and ticks >= 1 and math.isclose(ticks, round(ticks), rel_tol=0, abs_tol=1e-7),
                "实发脉宽须为时钟分辨率的整数倍")
        scan, check = raw, None
    sample = samples.get(freeze["sample_id"])
    require(sample, "需选择在用的 SQ-01 芯片样品，初始化样品或演示数据不得入库")
    result = replay.analyze_counts(scan, check, freeze["pulse_ns"], freeze["scan_sha256"])
    require(result["sample_serial"] == sample.serial_number, "计数中的样品序列号与登记样品不符")
    identifier = result["validation"]["run_id"] if check else result["run_id"]
    calibration = _check_classifier(previous or files, sample.serial_number)
    require(calibration not in {result["run_id"], identifier}
            and not session.get(m.MeasurementRun, _measurement_id(sample.id, calibration)),
            "读出标定、A 和 B 必须是不同的采集编号")
    _conversion(stage, sample.serial_number, identifier, files, raw, previous)
    attached = {**{k:v for k,v in previous.items() if k != "counts_sha256"}, **files}
    digests = [replay.digest(x) for x in [scan, *attached.values()] + ([check] if check else [])]
    require(len(set(digests)) == len(digests), "不同角色文件或采集原件摘要重复")
    mid = _unique(session, sample.id, identifier, replay.digest(raw))
    if recipe["status"] != "current" or recipe["drawing_status"] != "verified":
        warnings.append("配方或图纸为候选修订，须工程师复核。")
    card = {"schema": SCHEMA, "id":mid, "project_id":PROJECT, "sample_id":sample.id,
            "sample_serial":sample.serial_number, "run_id":identifier, "stage":stage,
            "counts_sha256":replay.digest(raw), "parent_id":parent_id, "archived_at":now.isoformat(),
            "recipe":recipe, "freeze":freeze, "conditions":info, "calibration_run_id":calibration,
            "warnings":warnings, "files":{**(a["files"] if parent_id else {}), **_file_meta({key:raw,**files}, names)}}
    return _persist(session, store, actor, card, result, scan, check, attached, names[key])
