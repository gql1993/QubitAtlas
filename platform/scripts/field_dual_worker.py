"""NumPy/SciPy-only subprocess for the alternative field formulation.

Use a single field.json from a bundle previously verified by check_field_release.py.
Device provenance and current approvals still need a trusted, live project.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np
import scipy

if __package__:
    from . import check_qubit_field as core
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import check_qubit_field as core


SCHEMA = "sq01-gap-potential-v1"
FIELD = "sq01-planar-laplace-v1"
WORKER = Path(__file__).resolve()


def encode(doc):
    return json.dumps(doc, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",",":")).encode()


def hash_of(doc):
    return sha256(encode(doc)).hexdigest()


def installation():
    return {"python":sys.version.split()[0], "numpy":np.__version__, "scipy":scipy.__version__,
            "solver_sha256":sha256(Path(core.__file__).read_bytes()).hexdigest(),
            "worker_sha256":sha256(WORKER.read_bytes()).hexdigest()}


def calculate(path):
    core.require(path.stat().st_size<=16*1024**2,"Oversized JSON")
    doc=core.read(path)
    core.require(doc["solver"]["version"]==FIELD and doc["solver"]["terminal_order"]==["Q1","R1","XY"],
                 "Incompatible primary solver")
    cfg=doc["request"]
    n=cfg["grid"]
    eps=doc["solver"]["epsilon_0_ff_um"]
    core.require(n in (256,384,512,768) and doc["mesh"]["grid"]==n and
                 abs(eps/.00885418782-1)<1.e-7,"Grid or units invalid")
    shape=doc["geometry"]
    core.require(set(shape["polygons_um"]) in ({"q1","r1","xy"},{"q1","r1","xy","ground"}),
                 "Unexpected electrode map")
    labels=core.sample(shape,n)
    mask=sha256(labels.tobytes()).hexdigest()
    core.require(mask==doc["mesh"]["mask_sha256"],"Mask mismatch")
    matrix,potential=core.solve(labels,shape["side_um"],cfg["medium"],eps)
    core.require(matrix.shape==(3,3) and np.asarray(doc["matrix_ff"]).shape==(3,3),"Invalid matrix")
    np.testing.assert_allclose(matrix,doc["matrix_ff"],rtol=1.e-8,atol=1.e-6)
    for i,u in enumerate(potential):
        np.testing.assert_allclose(u,doc["field"]["excitations"][i]["potential_v"],rtol=0.,atol=6.e-8)
    cap,f01,f12,alpha=core.spectrum(matrix,cfg["circuit"])
    np.testing.assert_allclose(cap,doc["energy"]["capacitance_ff"],rtol=1.e-8)
    spectrum=doc["energy"]["spectrum"]
    core.require(bool(spectrum) and doc["energy"]["status"]=="predicted","Primary spectrum blocked")
    np.testing.assert_allclose([f01,f12,alpha/1000],[spectrum["f01_ghz"],spectrum["f12_ghz"],
                               spectrum["anharmonicity_mhz"]/1000],rtol=1.e-8,atol=1.e-8)
    result={"schema":SCHEMA,"software":installation(),"field_sha256":doc["sha256"],
            "mask_sha256":mask,"grid":n,"primary_solver":FIELD,
            "terminal_order":["Q1","R1","XY"],"matrix_ff":matrix.tolist(),
            "max_matrix_delta_ff":float(np.max(abs(matrix-doc["matrix_ff"]))),
            "capacitance_ff":float(cap),"f01_ghz":float(f01),"f12_ghz":float(f12),
            "anharmonicity_mhz":float(alpha),
            "scope":"Same physics and discretization. Alternative gap-potential implementation. Numerical check only."}
    return {**result,"sha256":hash_of(result)}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report",type=Path,nargs="?")
    args=parser.parse_args()
    try:
        payload=calculate(args.report) if args.report else installation()
        sys.stdout.buffer.write(encode(payload)+b"\n")
    except (ArithmeticError,ValueError,TypeError,IndexError,KeyError,AssertionError,OSError) as exc:
        raise SystemExit(f"FIELD_MISMATCH: {type(exc).__name__}") from exc
