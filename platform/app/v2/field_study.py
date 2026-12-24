"""Validate the SQ-01 planar extraction and keep every link of a read-only study."""

from __future__ import annotations

from hashlib import sha256
from importlib.metadata import version
from threading import BoundedSemaphore
from typing import Annotated, Literal

from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, model_validator

from . import device_solver, field_solver


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class A01(Data):
    source: Literal["a01"] = "a01"
    r1_q1_gap_um: StrictInt = Field(130, ge=50, le=250)
    xy_q1_gap_um: StrictInt = Field(120, ge=50, le=250)
    r1_width_um: StrictInt = Field(84, ge=30, le=180)
    q1_arm_pct: StrictInt = Field(100, ge=20, le=140)


LayerIndex = Annotated[StrictInt, Field(ge=0, le=65535)]
Layer = tuple[LayerIndex, LayerIndex]


class Mapping(Data):
    q1: Layer
    r1: Layer
    xy: Layer
    ground: Layer | None = None

    @model_validator(mode="after")
    def distinct(self):
        selected = [v for v in self.model_dump().values() if v is not None]
        if len(set(selected)) != len(selected):
            raise ValueError("各电极及地必须选择不同的层和数据类型组合")
        return self


class GDS(Data):
    source: Literal["gds"]
    file_id: str = Field(min_length=1, max_length=80)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    layers: Mapping


class Medium(Data):
    epsilon_r: StrictFloat = Field(11.7, ge=1, le=30)
    substrate_um: StrictFloat = Field(430., ge=20, le=3000)
    lid_um: StrictFloat = Field(2000., ge=50, le=20000)


class Circuit(Data):
    ic1_na: StrictFloat = Field(20., ge=.01, le=500)
    ic2_na: StrictFloat = Field(18., ge=.01, le=500)
    flux_phi0: StrictFloat = Field(.1, ge=-1, le=1)
    junction_ff: StrictFloat = Field(0., ge=0, le=1000)
    termination: Literal["grounded", "floating_r1", "floating_both"] = "grounded"


class FieldRequest(Data):
    project_id: Literal["PRJ-SQ01"]
    geometry: A01 | GDS = Field(discriminator="source")
    medium: Medium
    grid: StrictInt
    circuit: Circuit

    @model_validator(mode="after")
    def mesh(self):
        if self.grid not in (256, 384, 512, 768):
            raise ValueError("请选择 256、384、512 或 768 网格")
        return self


def defaults():
    return {"geometry": A01().model_dump(), "medium": Medium().model_dump(),
            "grid": 512, "circuit": Circuit().model_dump()}


_CAPACITY = BoundedSemaphore(2)


def _level(shape, settings, n, display):
    from . import field_geometry, field_energy

    mask = field_geometry.rasterize(shape, n)
    calc = field_solver.solve(mask, shape["side_um"], settings["medium"], display=display)
    calc["mask_sha256"] = sha256(mask.astype("uint8").tobytes()).hexdigest()
    calc["energy"] = field_energy.predict(calc["matrix_ff"], settings["circuit"])
    return calc


def assemble(shape, settings, *, _archived=None):
    n = settings["grid"]
    if _archived is None:
        fine = _level(shape, settings, n, True)
    else:
        from .field_energy import predict
        mesh = _archived["mesh"]
        if not mesh.get("coarse_matrix_ff"):
            raise ValueError("历史粗网格矩阵缺失，请重新求解")
        fine = {k:v for k,v in mesh.items() if not k.startswith(("coarse_", "delta_"))}
        fine.update(field=_archived["field"], matrix_ff=_archived["matrix_ff"],
                    energy=predict(_archived["matrix_ff"], settings["circuit"]))
    field = fine.pop("field")
    energy = fine.pop("energy")
    matrix = fine.pop("matrix_ff")
    warnings = list(shape.get("warnings", [])) + list(energy["warnings"])
    coarse = None
    if _archived is None:
        try:
            coarse = _level(shape, settings, n//2, False)
        except ValueError as exc:
            warnings.append(f"粗网格无法复核，不能据此判断收敛。{exc}")
    else:
        coarse = {"matrix_ff":mesh["coarse_matrix_ff"], "max_residual":mesh["coarse_max_residual"],
                  "mask_sha256":mesh["coarse_mask_sha256"],
                  "energy":predict(mesh["coarse_matrix_ff"], settings["circuit"])}
    mesh = {
        **fine, "coarse_grid": n//2, "coarse_matrix_ff": None,
        "delta_c_percent": None, "delta_mutual_percent": None, "delta_f_mhz": None,
    }
    if coarse:
        lower = coarse["energy"]
        cap = energy["capacitance_ff"]
        mutual = energy["mutual_ff"]["q1_r1"]
        mesh.update(
            coarse_matrix_ff=coarse["matrix_ff"], coarse_mask_sha256=coarse["mask_sha256"],
            coarse_max_residual=coarse["max_residual"],
            coarse_capacitance_ff=lower["capacitance_ff"],
            coarse_f01_ghz=lower["spectrum"]["f01_ghz"] if lower["spectrum"] else None,
            delta_c_percent=100*abs(cap - lower["capacitance_ff"])/cap,
        )
        if mutual > 1e-9:
            mesh["delta_mutual_percent"] = 100*abs(mutual - lower["mutual_ff"]["q1_r1"])/mutual
        if lower["spectrum"] and energy["spectrum"]:
            mesh["delta_f_mhz"] = 1000*abs(lower["spectrum"]["f01_ghz"] - energy["spectrum"]["f01_ghz"])
        if mesh["delta_c_percent"] > 3 or (mesh["delta_mutual_percent"] or 0.) > 5:
            warnings.append("两档网格的总电容相差超过 3% 或 Q1–R1 互电容相差超过 5%，请加密核对，勿用小差异定型。")
    if settings["geometry"]["source"] == "a01":
        widths = [settings["geometry"]["r1_width_um"], 76, 7.2*settings["geometry"]["q1_arm_pct"]]
        widths += [gap for gap in shape["gaps_um"].values() if gap is not None]
        if min(widths) < 3*fine["pitch_um"]:
            warnings.append("部分线宽或间隙不足三个网格间距，边缘电场和互电容对采样敏感。")
    warnings.append("介质、接地与结参数均为假设。静电提取忽略传输线分布模、损耗和动态读出，不用于工艺验收。")
    report = jsonable_encoder({
        "request": settings, "geometry": shape, "matrix_ff": matrix, "energy": energy,
        "mesh": mesh, "field": field, "warnings": list(dict.fromkeys(warnings)),
        "solver": {
            "version": field_solver.VERSION, "terminal_order": field_solver.TERMINALS,
            "epsilon_0_ff_um": field_solver.EPS_FF_UM, "residual_limit_v": field_solver.RESIDUAL,
            "boundary": "金属零厚，底部和真空顶盖接地，横向周期延拓，电极外界面自由电荷为零",
            "mapping": "逐列施加 1 V，其他导体接地。界面电势 V，上方切面电场模 kV/m，行序从低 y 到高 y。",
            "packages": {k: version(k) for k in ("numpy", "scipy", "scqubits", "klayout", "gdstk")},
        },
    })
    return {**report, "sha256": device_solver.digest(report)}


def run(session, store, study):
    from .field_geometry import resolve

    settings = study.model_dump(mode="json")
    with _CAPACITY:
        shape = resolve(session, store, study.project_id, settings["geometry"])
        return assemble(shape, settings)


def preview_circuit(archived, circuit):
    """Allow only circuit edits. The archive is read and verified by the caller."""
    if any(version(k) != v for k,v in archived["solver"]["packages"].items()):
        raise ValueError("求解环境已换版，请重新计算原场解")
    settings = {**archived["request"], "circuit": circuit.model_dump(mode="json")}
    with _CAPACITY:
        return assemble(archived["geometry"], settings, _archived=archived)
