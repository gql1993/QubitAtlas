"""Standalone two-island numerical coupon. Pure NumPy + SciPy. No device API or database.

    python two_island_trial.py --examples NEW_DIRECTORY
    python two_island_trial.py --input case.json --out report.json
Units are fF for the grounded Maxwell matrix, GHz for E/h. Zero offset charges.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path

import numpy as np
import scipy
from scipy import sparse
from scipy.constants import e,h
from scipy.linalg import eigh_tridiagonal
from scipy.optimize import linear_sum_assignment
from scipy.sparse.linalg import eigsh


def checksum(doc):
    return sha256(json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def require(ok,detail):
    if not ok:
        raise ValueError(detail)


def number(x):
    return type(x) in (float,int) and math.isfinite(x)


def validate(data):
    require(isinstance(data,dict) and set(data)=={"terminal_order","maxwell_ff","ej_ghz"},
            "Supply terminal_order, maxwell_ff and labelled ej_ghz")
    names=data["terminal_order"]
    require(isinstance(names,list) and len(names)==2 and all(isinstance(n,str) and n.strip() for n in names)
            and len(set(names))==2, "Two distinct island names required")
    ej=data["ej_ghz"]
    require(isinstance(ej,dict) and set(ej)==set(names) and all(number(v) and 5<=v<=45 for v in ej.values()),
            "Each label requires an E_J/h in [5,45] GHz")
    raw=data["maxwell_ff"]
    require(isinstance(raw,list) and len(raw)==2 and all(isinstance(row,list) and len(row)==2
            and all(number(v) for v in row) for row in raw),"Expected finite real 2x2 Maxwell matrix")
    matrix=np.array(raw,dtype=float)
    require(np.allclose(matrix,matrix.T,atol=1.e-10,rtol=0),"Matrix is not reciprocal")
    matrix=(matrix+matrix.T)/2
    values=np.linalg.eigvalsh(matrix)
    require(values[0]>0 and values[0]>1.e-8*values[-1],"Matrix is not positive definite or is near singular")
    require(matrix[0,1]<=0 and np.all(matrix.sum(axis=1)>0),
            "Need non-positive off-diagonals and positive shunts to ground on this coupon")
    require(values[0]>=35 and values[1]<=170 and -matrix[0,1]<=8,"Matrix outside two-island trial domain")
    return names,matrix,np.array([ej[name] for name in names])


def projected(charging,ej,ncut,levels):
    """Independent transmon eigenstates coupled with the inverse-matrix cross term."""
    n=np.arange(-ncut,ncut+1,dtype=float)
    energies,charge=[],[]
    for i in range(2):
        ev,vec=eigh_tridiagonal(4*charging[i,i]*n*n,np.full(2*ncut,-ej[i]/2),
                                 select="i",select_range=(0,levels-1))
        energies.append(ev-ev[0])
        charge.append((vec.T*n) @ vec)
    h0=np.add.outer(*energies).ravel()
    coupling=8*charging[0,1]*np.kron(*charge)
    hamiltonian=np.diag(h0)+coupling
    ev,vec=np.linalg.eigh(hamiltonian)
    ev-=ev[0]
    labels=[0,levels,1,levels+1]
    _,selected=linear_sum_assignment(-vec[labels]**2)
    overlap=vec[labels,selected]**2
    assigned=ev[selected]
    identifiable=bool(min(overlap)>.8)
    return {
        "ncut":ncut,"levels_per_island":levels,"transitions_ghz":ev[1:7].tolist(),
        "isolated_f01_ghz":[float(s[1]) for s in energies],
        "min_assignment_probability":float(overlap.min()),
        "exchange_mhz":float(abs(coupling[1,levels])*1000),
        "dressed_f01_ghz":assigned[1:3].tolist() if identifiable else None,
        "static_zz_mhz":float((assigned[3]-assigned[1]-assigned[2]+assigned[0])*1000) if identifiable else None,
    }


def direct(matrix,ej,ncut=16):
    """Independent full charge-grid Hamiltonian, retaining both charge coordinates explicitly."""
    n=np.arange(-ncut,ncut+1,dtype=float)
    a,b=np.meshgrid(n,n,indexing="ij")
    # Analytic two-by-two inverse. Direct (2e n)^T C^-1 (2e n) / (2 h).
    det=matrix[0,0]*matrix[1,1]-matrix[0,1]**2
    diagonal=(2*e)**2/(2*h*1.e-6)*(matrix[1,1]*a*a+matrix[0,0]*b*b-2*matrix[0,1]*a*b)/det
    hop=sparse.diags([np.ones(2*ncut)]*2,[-1,1])
    eye=sparse.eye(len(n))
    op=sparse.diags(diagonal.ravel()) - .5*(ej[0]*sparse.kron(hop,eye)+ej[1]*sparse.kron(eye,hop))
    # A reproducible non-symmetric start avoids projecting out odd-charge sectors.
    v0=np.random.default_rng(33).normal(size=op.shape[0])
    values=np.sort(eigsh(op.tocsr(), k=9, which="SA", return_eigenvectors=False,
                         v0=v0, tol=1.e-13, ncv=50))
    return values[1:7]-values[0]


def evaluate(data):
    names,cap,ej=validate(data)
    charging=e**2/(2*h*1.e-6)*np.linalg.inv(cap)
    require(min(ej/charging.diagonal())>=20,"Require E_J/E_C >= 20 on both islands")
    low=projected(charging,ej,32,6)
    fine=projected(charging,ej,48,9)
    reference=direct(cap,ej)
    delta=float(np.max(abs(reference-fine["transitions_ghz"]))*1000)
    cutoff=float(np.max(abs(np.subtract(low["transitions_ghz"],fine["transitions_ghz"])))*1000)
    flags=[]
    if delta>.01 or cutoff>.05:
        flags.append("电荷格点与投影模型或两档截断有明显差异，请加密基底")
    if fine["dressed_f01_ghz"] is None or low["dressed_f01_ghz"] is None:
        flags.append("模式混合，停止归属单岛缀饰频率与静态 ZZ")
    if flags:
        for result in (low,fine):
            result.update(dressed_f01_ghz=None,static_zz_mhz=None)
    report={
        "schema":"two-island-coupon-v1","scope":"Numerical trial only. No project or hardware connection.",
        "input":data,"input_sha256":checksum(data),"packages":{"numpy":np.__version__,"scipy":scipy.__version__},
        "matrix_eigenvalues_ff":np.linalg.eigvalsh(cap).tolist(),"charging_ghz":charging.tolist(),
        "ground_ff":dict(zip(names,cap.sum(axis=1).tolist())),"mutual_ff":-float(cap[0,1]),
        "coarse":low,"projected":fine,"direct_charge_transitions_ghz":reference.tolist(),
        "max_direct_delta_mhz":delta,"max_cutoff_delta_mhz":cutoff,
        "flags":flags,"status":"review" if flags else "numerical_trial",
    }
    return {**report,"sha256":checksum(report)}


def fixtures():
    return {
        "coupled":{"terminal_order":["A","B"],"maxwell_ff":[[84.,-1.8],[-1.8,89.]],"ej_ghz":{"A":16.,"B":21.}},
        "permuted":{"terminal_order":["B","A"],"maxwell_ff":[[89.,-1.8],[-1.8,84.]],"ej_ghz":{"A":16.,"B":21.}},
        "uncoupled":{"terminal_order":["A","B"],"maxwell_ff":[[84.,0.],[0.,89.]],"ej_ghz":{"A":16.,"B":21.}},
        "resonance":{"terminal_order":["A","B"],"maxwell_ff":[[84.,-1.8],[-1.8,84.]],"ej_ghz":{"A":16.,"B":16.}},
    }


def write(path,data):
    with path.open("x",encoding="utf8") as f:
        json.dump(data,f,ensure_ascii=False,allow_nan=False,indent=2)


def examples(folder):
    folder.mkdir(exist_ok=False,parents=True)
    reports={}
    for key,data in fixtures().items():
        write(folder/(key+".json"),data)
        output=evaluate(data)
        reports[key]=output
        write(folder/(key+"-report.json"),output)
        print(key,output["projected"]["exchange_mhz"],output["projected"]["static_zz_mhz"],
              output["max_direct_delta_mhz"],output["max_cutoff_delta_mhz"],output["status"])
    a,b=reports["coupled"]["projected"],reports["permuted"]["projected"]
    np.testing.assert_allclose(a["transitions_ghz"],b["transitions_ghz"],rtol=1.e-10)
    np.testing.assert_allclose(a["dressed_f01_ghz"],b["dressed_f01_ghz"][::-1],rtol=1.e-10)
    z=reports["uncoupled"]["projected"]
    require(abs(z["exchange_mhz"])<1.e-10 and abs(z["static_zz_mhz"])<1.e-8,"Nonzero residual at zero coupling")
    np.testing.assert_allclose(z["isolated_f01_ghz"],z["dressed_f01_ghz"],rtol=1.e-10)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--examples",type=Path)
    group.add_argument("--input",type=Path)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    if args.examples:
        examples(args.examples)
    else:
        report=evaluate(json.loads(args.input.read_bytes()))
        if args.out:
            write(args.out,report)
        else:
            print(json.dumps(report,ensure_ascii=False,indent=2))
