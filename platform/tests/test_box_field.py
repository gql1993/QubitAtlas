"""Independent small dense Laplacian, parallel plate and limiting-case checks."""
import numpy as np
import pytest
from app.v2 import box_field as box, field_solver


MED = {"epsilon_r":11.7, "substrate_um":430.0, "lid_um":2000.0}


def sample(n):
    a=np.zeros((n,n),dtype=np.uint8)
    a[2,2],a[5,2],a[2,5],a[5,5]=1,2,3,4
    return a


@pytest.mark.parametrize("wall",box.WALLS)
def test_dense_charge(wall):
    # Form a lateral graph in physical space; diagonalise only the small test graph.
    n,dx,t=8,5.,.7
    a=sample(n)
    one=2*np.eye(n)-np.eye(n,k=1)-np.eye(n,k=-1)
    if wall=="periodic":
        one[0,-1]=one[-1,0]=-1
    else:
        one[0,0]=one[-1,-1]=1 if wall=="insulated" else 3
    lap=(np.kron(np.eye(n),one)+np.kron(one,np.eye(n)))/dx**2
    values,vectors=np.linalg.eigh(lap)
    k=np.sqrt(np.maximum(values,0))
    def slab(h):
        y=np.divide(k,np.tanh(k*h),out=np.full_like(k,1/h),where=k>1e-8)
        return (vectors*y)@vectors.T
    through=np.eye(n*n)/t
    fixed=through+lap*t/2
    dense=np.block([[fixed+11.7*slab(430.),-through],[-through,fixed+slab(2000.-t)]])*box.EPS*dx**2
    ids=np.tile(a.ravel(),2)
    free=ids==0
    v=(ids[:,None]==[1,2,3]).astype(float)
    v[free]=np.linalg.solve(dense[np.ix_(free,free)],-(dense@v)[free])
    estimate=box.solve(a,n*dx,MED,t,1,wall)
    np.testing.assert_allclose(estimate["raw_matrix_ff"],v.T@dense@v,atol=1e-8,rtol=1e-8)
    assert all(i["energy_error_ff"]<1e-8 for i in estimate["excitations"])


@pytest.mark.parametrize("wall",["insulated","periodic"])
@pytest.mark.parametrize("t",[0.,.2])
def test_parallel_plate(wall,t):
    nz,flux,inv,energy=box._operator(12,8.,MED,t,3,wall)
    v=np.ones((nz,12,12))
    charge=flux(v)
    expected=box.EPS*96**2*(11.7/430.+1/(2000.-t))
    assert charge.sum()==pytest.approx(expected,rel=1e-10)
    np.testing.assert_allclose(inv(charge),v,rtol=1e-9)
    b,h,edge=flux(v,True)
    np.testing.assert_allclose(edge,0,atol=1e-13)
    assert energy(v,b,h)==pytest.approx(expected)


def test_zero_limit_and_monotonicity():
    a=sample(16)
    reference=field_solver.solve(a,96.,MED)
    sheet=box.solve(a,96.,MED,0.,wall="periodic")
    np.testing.assert_allclose(sheet["matrix_ff"],reference["matrix_ff"],rtol=1e-7,atol=1e-8)
    thick=box.solve(a,96.,MED,.2,wall="periodic")
    assert thick["matrix_ff"][0][0]>sheet["matrix_ff"][0][0]
    assert thick["excitations"][0]["side_fc"][0]>0


@pytest.mark.parametrize("t,layers,wall",[
    (-1.,2,"grounded"),(2000.,2,"grounded"),(0.,0,"periodic"),(1.,2,"guess"),
])
def test_invalid(t,layers,wall):
    with pytest.raises(ValueError):
        box.solve(sample(12),96.,MED,t,layers,wall)
