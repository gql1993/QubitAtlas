"""Finite-thickness electrostatic test cell. Units µm, fF, fC, V.

Outside the extruded layer, eliminate each homogeneous region analytically
in z, using cell-centred lateral Laplace modes with the specified side wall.
Inside [0,t] use finite volumes in z and clamp all planes of each conductor.
The z spacing is independent of the lateral raster. This is a sensitivity
experiment, not a sub-cell edge correction or microwave port calculation.
"""
from __future__ import annotations

import math
import numpy as np
from scipy.fft import dctn, idctn, dstn, idstn, rfft2, irfft2
from scipy.constants import epsilon_0

EPS = epsilon_0 * 1e9
VERSION = "sq01-box-static-1"
WALLS = ("periodic", "insulated", "grounded")


def _modes(n, pitch, wall):
    if wall == "periodic":
        k = 2/pitch * np.sin(np.pi*np.arange(n)/n)
        return (np.hypot(k[:,None],k[None,:n//2+1]), rfft2, lambda a:irfft2(a,s=(n,n)))
    forward, back = (dstn,idstn) if wall=="grounded" else (dctn,idctn)
    k = 2/pitch * np.sin(np.pi*(np.arange(n)+int(wall=="grounded"))/(2*n))
    def transform(fun):
        return lambda a:fun(a, type=2, axes=(-2,-1), norm="ortho")
    return np.hypot(k[:,None],k[None,:]), transform(forward), transform(back)


def _operator(n, pitch, medium, thickness, layers, wall):
    if (not isinstance(layers,int) or not 1<=layers<=8 or wall not in WALLS
            or not all(math.isfinite(x) and x>0 for x in (pitch, medium["epsilon_r"],
                        medium["lid_um"],medium["substrate_um"]))
            or not 0<=thickness<medium["lid_um"]):
        raise ValueError("检查金属厚度、介质、网格与边界")
    planes = layers+1 if thickness else 1
    if n*n*planes > 2400000:
        raise ValueError("试件网格过大，请减小平面或厚度网格")
    k, forward, back = _modes(n,pitch,wall)
    area = EPS*pitch*pitch
    def slab(height):
        return area*np.divide(k,np.tanh(height*k),out=np.full_like(k,1/height),where=k!=0)
    bottom = medium["epsilon_r"]*slab(medium["substrate_um"])
    top = slab(medium["lid_um"]-thickness)
    dz = thickness/layers
    weight = np.full(planes,dz)
    weight[[0,-1]] *= .5
    lateral = (area*weight[:,None,None])*(k*k)
    through = area/dz if dz else 0.
    # Factor each z tridiagonal once for the unrestricted inverse preconditioner.
    pivots = lateral.copy()
    pivots[0]+=bottom
    pivots[-1]+=top
    pivots[:-1]+=through
    pivots[1:]+=through
    for i in range(1,planes):
        pivots[i]-=through**2/pivots[i-1]
    if not np.all(np.isfinite(pivots)) or np.min(pivots)<=0:
        raise ValueError("竖向算子退化，无法分辨当前金属厚度")

    def inverse(rhs):
        v=forward(rhs)
        for i in range(1,planes):
            v[i]+=through*v[i-1]/pivots[i-1]
        v[-1]/=pivots[-1]
        for i in range(planes-2,-1,-1):
            v[i]=(v[i]+through*v[i+1])/pivots[i]
        return back(v)

    def flux(v, parts=False):
        f=forward(v)
        q=f*lateral
        b=bottom*f[0]
        t=top*f[-1]
        if parts:
            return back(b),back(t),back(q).sum(axis=0)
        q[0]+=b
        q[-1]+=t
        q=back(q)
        if through:
            delta=through*np.diff(v,axis=0)
            q[:-1]-=delta
            q[1:]+=delta
        return q

    def energy(v, b, t):
        # Twice the energy, with a second implementation of the lateral stencil.
        total=float((v[0]*b).sum()+(v[-1]*t).sum()+through*np.square(np.diff(v,axis=0)).sum())
        for axis in (1,2):
            e=np.square(np.diff(v,axis=axis)).sum(axis=(1,2))
            lo,hi=np.take(v,0,axis=axis),np.take(v,-1,axis=axis)
            if wall=="periodic":
                e+=np.square(lo-hi).sum(axis=1)
            elif wall=="grounded":
                e+=2*(lo**2+hi**2).sum(axis=1)
            total+=float(EPS*(weight@e))
        return total

    return planes,flux,inverse,energy


def solve(mask, side_um, medium, thickness_um, layers=2, wall="grounded"):
    n=len(mask)
    if (n<8 or mask.shape!=(n,n) or not set(np.unique(mask))<=set(range(5))
            or not all((mask==v).any() for v in range(4))):
        raise ValueError("需要独立 Q1、R1、XY 以及有效的间隙")
    if np.any(mask[[0,-1]]) or np.any(mask[:,[0,-1]]):
        raise ValueError("电极接触计算外壁")
    pitch=side_um/n
    nz,flux,inverse,energy=_operator(n,pitch,medium,thickness_um,layers,wall)
    metal=mask!=0
    def free(x):
        x[:,metal]=0.
        return x
    matrix=np.zeros((3,3))
    checks=[]
    for i in range(3):
        v=np.broadcast_to(mask==i+1,(nz,n,n)).astype(float)
        r=free(-flux(v))
        p=free(inverse(r))
        rz=(r*p).sum()
        for iteration in range(1,151):
            ap=free(flux(p))
            denom=(p*ap).sum()
            if not (denom>0 and rz>0):
                raise ValueError("静电迭代失去正定性")
            step=rz/denom
            v+=step*p
            r-=step*ap
            if np.max(np.abs(r)) < 2e-11:
                break
            z=free(inverse(r))
            updated=(r*z).sum()
            p=z+(updated/rz)*p
            rz=updated
        else:
            raise ValueError("盒体静电迭代未收敛")
        residual=float(np.max(np.abs(free(flux(v)))))
        bottom,top,edge=flux(v,True)
        def collect(arr):
            return np.bincount(mask.ravel(),weights=arr.ravel(),minlength=5)[1:]
        components=np.array([collect(a) for a in (bottom,top,edge)])
        totals=components.sum(axis=0)
        matrix[:,i]=totals[:3]
        twice=energy(v,bottom,top)
        mismatch=abs(twice-totals[i])
        if residual>1e-9 or mismatch>1e-6:
            raise ValueError("自由电荷或储能复核超出数值容差")
        checks.append({"iterations":iteration,"max_gap_charge_fc":residual,
            "energy_fj":twice/2,"energy_error_ff":float(mismatch),
            "bottom_fc":components[0].tolist(),"top_fc":components[1].tolist(),
            "side_fc":components[2].tolist(), "electrode_fc":totals.tolist()})
    sym=(matrix+matrix.T)/2
    reciprocity=float(np.max(np.abs(matrix-matrix.T)))
    if (reciprocity>1e-6 or not np.all(np.isfinite(sym)) or np.min(np.linalg.eigvalsh(sym))<=0
            or np.min(sym.sum(axis=0)) < -1e-6 or np.max(sym-np.diag(sym.diagonal()))>1e-6):
        raise ValueError("电容矩阵不满足互易、正定或接地条件")
    return {"version":VERSION,"wall":wall,"grid":n,"pitch_um":float(pitch),
            "metal_um":thickness_um,"z_planes":nz,"matrix_ff":sym.tolist(),
            "raw_matrix_ff":matrix.tolist(),"reciprocity_ff":reciprocity,
            "charge_order":["Q1","R1","XY","ground"],"excitations":checks}
