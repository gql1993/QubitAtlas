"""Offline SQ-01 trial fits. Requires NumPy/SciPy. No uploads or automatic approvals.

    python fit_sq01_traces.py TRACE.csv --out RESULT.json
    python fit_sq01_traces.py TRACE.csv --check RESULT.json
    python fit_sq01_traces.py --examples NEW_DIRECTORY
See trace-fits.md for assumptions and failure modes.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
from hashlib import sha256
import io
import json
import math
from pathlib import Path

import numpy as np
import scipy
from scipy.constants import e, h
from scipy.linalg import eigh_tridiagonal
from scipy.optimize import least_squares
from scipy.stats import t as student


VERSION = "sq01-trace-fit-v1"
HEADERS = {
    "room_iv":"current_na,voltage_uv",
    "switch_iv":"sweep_id,current_na,voltage_uv",
    "s21":"frequency_ghz,s21_i,s21_q",
    "flux_spectrum":"flux_phi0,f01_ghz",
    **{kind:"delay_us,p1" for kind in ("t1","ramsey","t2star","t2echo")},
    "standard_rb":"cliffords,sequence_id,p_survival",
}
COMMON = {"measured_at","kind","synthetic","sample_serial","object_id","temperature_k","reference_plane"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(record):
    data = json.dumps(record,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":"))
    return sha256(data.encode()).hexdigest()


def numeric(meta,key):
    number = float(meta.get(key,"nan"))
    require(math.isfinite(number),f"Missing or invalid {key}")
    return number


def read_csv(raw):
    require(0<len(raw)<=8*1024**2, "Expected a CSV of up to 8 MiB")
    metadata,lines={},[]
    for line in raw.decode("utf-8-sig").splitlines():
        if not line.strip():
            continue
        if line.startswith("#"):
            key, sep, val = line[1:].strip().partition("=")
            key = key.strip().lower()
            require(not lines and sep and key and val.strip() and key not in metadata, "Invalid or repeated metadata")
            metadata[key]=val.strip()
        else:
            lines.append(line)
    require(COMMON<=metadata.keys(), "Missing metadata: "+", ".join(sorted(COMMON-metadata.keys())))
    kind=metadata["kind"]
    require(kind in HEADERS and metadata["synthetic"] in ("true","false"),"Unsupported kind or synthetic flag")
    if metadata["synthetic"]=="false":
        labels=" ".join(metadata.get(k,"") for k in ("sample_serial","notes","reference_plane")).lower()
        require(not any(tag in labels for tag in ("synthetic","合成数据","演示数据")), "Contradictory synthetic label")
    require(datetime.fromisoformat(metadata["measured_at"]).utcoffset() is not None,"Timestamp needs timezone")
    temp=numeric(metadata,"temperature_k")
    require(0<temp<500,"Check temperature_k")
    if kind in ("room_iv","switch_iv"):
        require(metadata.get("device_scope") in ("single","parallel"), "Label single junction or parallel branch")
        require((kind=="room_iv" and 250<=temp<=350) or (kind=="switch_iv" and temp<10),"Check I-V regime")
    else:
        numeric(metadata,"power_dbm")
        if kind!="flux_spectrum":
            numeric(metadata,"flux_phi0")
    require(12<=len(lines)-1<=20000 and lines[0]==HEADERS[kind], "Invalid header or row count")
    rows = list(csv.reader(lines[1:],strict=True))
    require(all(len(row)==len(lines[0].split(",")) for row in rows),"Unexpected field count")
    array=np.asarray(rows,dtype=float)
    require(np.isfinite(array).all() and np.max(np.abs(array))<1.e12,"Out-of-range or non-finite sample")
    return metadata,array


def fit_model(y, model, guess, limits, outputs):
    """Local Student-t intervals via a scaled Jacobian and delta propagation."""
    def error(p):
        diff=y-model(p)
        return np.r_[diff.real,diff.imag] if np.iscomplexobj(y) else diff
    fit=least_squares(error,guess,bounds=limits,x_scale="jac",max_nfev=300)
    require(fit.success,"Nonlinear fit failed")
    p=fit.x
    residual=error(p)
    df=len(residual)-len(p)
    energy=np.sum(np.abs(y-y.mean())**2)
    require(energy>1.e-16 and df>0,"No measurable variation")
    scale=np.linalg.norm(fit.jac,axis=0)
    require(np.all(scale>0),"Unidentifiable parameters")
    unit=fit.jac/scale
    condition=float(np.linalg.cond(unit))
    require(condition<1.e8,"Ill-conditioned fit")
    ss=float(residual@residual)
    cov=(ss/df)*np.linalg.inv(unit.T@unit)/scale[:,None]/scale[None,:]
    results=outputs(p)
    ci={}
    for key in results:
        grad=[]
        for i,param in enumerate(p):
            step=1.e-6*max(abs(param),1.e-5)
            left,right=p.copy(),p.copy()
            left[i]-=step
            right[i]+=step
            grad.append((outputs(right)[key]-outputs(left)[key])/(2*step))
        radius=float(student.ppf(.975,df)*np.sqrt(max(float(np.asarray(grad)@cov@grad),0.)))
        ci[key]=[float(results[key]-radius),float(results[key]+radius)]
    ratio=math.sqrt(ss/energy)
    flags=[]
    if ratio>.25:
        flags.append("残差相对于信号变化过大")
    if fit.active_mask.any():
        flags.append("拟合参数触及边界")
    if condition>1.e4:
        flags.append("参数高度相关")
    if np.iscomplexobj(y):
        residual=residual.reshape(2,-1).T
    return {"values":{k:float(v) for k,v in results.items()},"ci95":ci,
            "interval_method":"local Jacobian + Student t, independent homoscedastic residuals",
            "residuals":residual.tolist(),"rmse":math.sqrt(ss/len(y)),
            "relative_rmse":ratio,"jacobian_condition":condition,"flags":flags}


def _monotone(x):
    require((np.diff(x)>0).all(),"Expected strictly increasing abscissas")


def fit_iv(data):
    x,y=data.T
    _monotone(x)
    require(x[0]<0<x[-1] and np.ptp(y)>0,"Use a bipolar current sweep with voltage variation")
    fit=fit_model(y,lambda v:v[0]*x+v[1],np.polyfit(x,y,1),(-np.inf,np.inf),
                  lambda v:{"resistance_kohm":v[0],"offset_uv":v[1]})
    require(fit["ci95"]["resistance_kohm"][0]>0, "Resistance slope is not resolved")
    fit["model"]="V(µV) = R(kΩ) I(nA) + offset"
    fit["notes"]=["结果对应指定的单结或并联支路。未换算低温临界电流。"]
    return fit


def _integers(x):
    return np.all((x>=0)&(x==np.floor(x)))


def fit_switch(data,meta):
    ids=data[:,0]
    ramps=np.unique(ids)
    threshold=numeric(meta,"switch_voltage_uv")
    require(threshold>0 and _integers(ids) and 12<=len(ramps)<=500,"Require 12–500 current ramps and threshold")
    estimates,brackets=[],[]
    for sid in ramps:
        x,y=data[ids==sid,1:].T
        _monotone(x)
        require(len(x)>=6 and x[0]>=0,"Expected nonnegative current ramp")
        hits=np.flatnonzero(y>=threshold)
        require(len(hits)>=2 and 2<=hits[0]<len(x)-1 and np.all(y[hits[0]:]>=threshold),
                "Missing, unstable or censored threshold crossing")
        i=hits[0]
        brackets.append([int(sid),float(x[i-1]),float(x[i])])
        estimates.append((x[i-1]+x[i])/2)
    vals=np.array(estimates)
    rng=np.random.default_rng(271)
    center=float(np.median(vals))
    samples=np.median(rng.choice(vals,(3000,len(vals))),axis=1)
    interval=np.percentile(samples,[2.5,97.5]).tolist()
    return {"model":"positive ramp, first sustained crossing, bracket midpoint", "crossings":brackets,
            "values":{"switching_median_na":center},"ci95":{"switching_median_na":interval},
            "interval_method":"percentile bootstrap across independent ramps, 3000 resamples, seed 271",
            "residuals":(vals-center).tolist(),"max_bracket_na":max(v-u for _,u,v in brackets),
            "flags":["开关电流分布受步进分辨率限制"] if interval[1]==interval[0] else [],
            "notes":["按扫次号给出电流上下界。置信区间未含电流源与阈值系统误差。开关电流中位数不等于临界电流。"]}


def fit_s21(data):
    f,i,q=data.T
    _monotone(f)
    require(len(f)>=41 and .02<=f[0]<f[-1]<=100,"Insufficient positive-frequency S21 coverage")
    x=(f-f.mean())*1000
    y=i+1j*q
    bg=np.mean(np.r_[y[:4],y[-4:]])
    require(abs(bg)>1.e-9,"No complex background")
    mag=abs(y/bg)
    k=int(np.argmin(mag))
    depth=1-mag[k]
    require(.005<depth<=1 and 4<=k<len(f)-4,"Missing or edge-clipped notch")
    idx=np.flatnonzero(mag**2 <= .5*(1+mag[k]**2))
    require(len(idx)>=4,"Notch width is under-sampled")
    def model(p):
        return (p[3]+1j*p[4])*(1-p[2]/(1+2j*(x-p[0])/p[1]))
    def params(p):
        fr=f.mean()+p[0]/1000
        ql=fr*1000/p[1]
        return {"fr_ghz":fr,"linewidth_mhz":p[1],"q_loaded":ql,"q_external":ql/p[2],
                "q_internal":ql/(1-p[2]),"gain_i":p[3],"gain_q":p[4],"depth":p[2]}
    fit=fit_model(y,model,[x[k],x[idx[-1]]-x[idx[0]],min(depth,.99),bg.real,bg.imag],
                  ([x[1],np.min(np.diff(x)),1.e-4,-np.inf,-np.inf],
                   [x[-2],np.ptp(x),.99999,np.inf,np.inf]),params)
    r=fit["values"]
    bw=r["linewidth_mhz"]/1000
    if min(r["fr_ghz"]-f[0],f[-1]-r["fr_ghz"])<2*bw or np.sum(abs(f-r["fr_ghz"])<=bw/2)<4:
        fit["flags"].append("扫频范围或线宽采样不足")
    if fit["ci95"]["depth"][1]>=1. or fit["ci95"]["depth"][0]<=0.:
        fit["flags"].append("内外品质因数无法可靠区分")
    fit["model"]="G [1 − d/(1 + 2i (f−fr)/κ)]"
    fit["notes"]=["I 和 Q 使用相同线性标度，残差逐行给出实部和虚部。仅适用于已消除电缆延迟的孤立对称凹口。"]
    return fit


def fit_delay(data,kind):
    x,y=data.T
    _monotone(x)
    require(0<=x[0]<=.05*x[-1] and np.all((0<=y)&(y<=1)) and np.ptp(y)>.02,
            "Need a delay near zero and resolved probabilities")
    spacing=np.diff(x)
    guess=x[-1]/3
    key={"t1":"t1_us","t2echo":"t2echo_us","ramsey":"t2star_us","t2star":"t2star_us"}[kind]
    oscillating=kind in ("ramsey","t2star")
    if oscillating:
        require(len(x)>=40 and np.allclose(spacing,spacing[0],rtol=1.e-4,atol=1.e-10),
                "Use at least 40 evenly spaced Ramsey points")
        power=abs(np.fft.rfft((y-y.mean())*np.hanning(len(y))))
        index=1+np.argmax(power[1:])
        freq=np.fft.rfftfreq(len(y),d=spacing[0])[index]
        require(index>=2 and freq<.45/spacing[0],"Oscillations unresolved or close to Nyquist")
        def model(p):
            phase=2*np.pi*x*p[4]
            return p[0]+np.exp(-x/p[1])*(p[2]*np.cos(phase)+p[3]*np.sin(phase))
        phase=2*np.pi*freq*x
        a=np.exp(-x/guess)
        base,cosine,sine=np.linalg.lstsq(np.c_[np.ones_like(x),a*np.cos(phase),a*np.sin(phase)],y,rcond=None)[0]
        fit=fit_model(y,model,[np.clip(base,0,1),guess,np.clip(cosine,-1,1),np.clip(sine,-1,1),freq],
                      ([0,spacing[0]/2,-1,-1,.5/x[-1]],[1,10*x[-1],1,1,.49/spacing[0]]),
                      lambda p:{"offset":p[0],key:p[1],"cosine":p[2],"sine":p[3],"frequency_mhz":p[4]})
        f=fit["values"]["frequency_mhz"]
        if f*np.ptp(x)<3 or f*spacing.max()>.25:
            fit["flags"].append("可见周期过少或单周期采样不足")
        fit["model"]="B + exp(−t/T) [Ac cos(2πft) + As sin(2πft)]"
        fit["notes"]=["频率为条纹频率的绝对值，未推断失谐正负。未检验高斯包络、拍频或脉冲失真。"]
    else:
        seed=np.mean(y[-3:])
        fit=fit_model(y,lambda p:p[0]+p[2]*np.exp(-x/p[1]),[seed,guess,y[0]-seed],
                      ([0,min(spacing)/2,-1],[1,10*x[-1],1]),
                      lambda p:{"offset":p[0],key:p[1],"amplitude":p[2]})
        fit["model"]="B + A exp(−t/T)"
        fit["notes"]=["回波时间采用总自由演化时长。单指数只适用于没有可辨识振荡的记录。"]
    tau=fit["values"][key]
    if np.ptp(x)<1.5*tau or sum(x<=tau)<4 or fit["ci95"][key][0]<=0:
        fit["flags"].append("延时覆盖或衰减时间分辨率不足")
    return fit


def fit_rb(data):
    m,seq,y=data.T
    lengths,counts=np.unique(m,return_counts=True)
    require(_integers(m) and _integers(seq) and m.max()<=100000 and np.all((0<=y)&(y<=1)),
            "Check Clifford count, sequence index and survival")
    require(len(lengths)>=8 and counts.min()>=4 and counts.min()==counts.max() and
            len(np.unique(data[:,:2],axis=0))==len(y),"Require balanced independent sequences across ≥8 lengths")
    mean=np.array([np.mean(y[m==k]) for k in lengths])
    require(mean[0]-mean[-1]>.03,"No resolved RB decay")
    def params(p):
        return {"offset":p[0],"amplitude":p[1],"decay_p":p[2],"epc":(1-p[2])/2}
    fit=fit_model(y,lambda p:p[0]+p[1]*p[2]**m,[.5,.45,.99],([0,0,.1],[1,1,1]),params)
    fit["model"]="single-qubit standard Clifford RB, B + A p^m"
    fit["notes"]=["EPC 为平均每个 Clifford 的错误率。仅适用于单比特标准 RB，不能代替单个原生门的错误率。"]
    fit["sequences_per_length"]=int(counts[0])
    if fit["ci95"]["decay_p"][1]>=1. or fit["values"]["decay_p"]**np.ptp(m)>.5:
        fit["flags"].append("长序列衰减不足，EPC 估计需复核")
    return fit


def flux_model(flux,cap,high,ratio,ncut=64):
    # Flux calibrated in Phi0 and offset ng=0. Energies in GHz.
    k=np.arange(-ncut,ncut+1,dtype=float)
    diagonal=4*e**2/(2*h*cap*1.e-6)*k*k
    ej=high*abs(1+ratio*np.exp(2j*np.pi*flux))*1.e-18/(4*np.pi*e)
    def transition(value):
        a,b=eigh_tridiagonal(diagonal,np.full(2*ncut,-value/2),eigvals_only=True,select="i",select_range=(0,1))
        return b-a
    return np.array([transition(value) for value in ej])


def fit_flux(data,meta):
    x,y=data.T
    _monotone(x)
    cap=numeric(meta,"capacitance_ff")
    require(1<=cap<=1000 and len(x)<=401 and abs(x).max()<=10 and np.all((y>0)&(y<100)),
            "Flux fitting requires ≤401 calibrated working points")
    require(abs(np.sin(np.pi*x)).min()<.05 and abs(np.cos(np.pi*x)).min()<.05 and np.ptp(y)>.02,
            "Require integer and half-integer flux observations and a resolved excursion")
    ec=e**2/(2*h*cap*1.e-6)
    total,difference=((np.array([y.max(),y.min()])+ec)**2/(8*ec))*4*np.pi*e*1.e18
    seed=np.clip(.5*(total+difference),.1,499.)
    ratio=np.clip((total-difference)/(total+difference),.001,.999)
    fit=fit_model(y,lambda p:flux_model(x,cap,*p),[seed,ratio],([.01,0.],[500.,1.]),
                  lambda p:{"larger_ic_na":p[0],"smaller_ic_na":p[0]*p[1],"ratio":p[1]})
    high=fit["values"]["larger_ic_na"]
    ratio=fit["values"]["ratio"]
    delta=1000*np.max(abs(flux_model(x,cap,high,ratio,96)-flux_model(x,cap,high,ratio)))
    fit["max_ncut_delta_mhz"]=float(delta)
    if delta>.001 or fit["ci95"]["smaller_ic_na"][0]<=0 or fit["ci95"]["ratio"][1]>=1:
        fit["flags"].append("截断变化较大或两支路不易分离")
    if high*(1-ratio)*1.e-18/(4*np.pi*e*ec)<20:
        fit["flags"].append("半磁通处 EJ,eff/EC 较低，需复核电荷偏置与模型适用性")
    fit["model"]="two-junction charge Hamiltonian, fixed total C, calibrated flux, ng=0"
    fit["notes"]=["只使用已提取的 f₀₁ 工作点，未拟合原始二维频谱。交换两结不改变能谱，不能据此指定 JJ-A 与 JJ-B。"]
    return fit


def analyze(raw):
    meta,data=read_csv(raw)
    kind=meta["kind"]
    if kind=="s21":
        fit=fit_s21(data)
    elif kind=="standard_rb":
        fit=fit_rb(data)
    elif kind=="room_iv":
        fit=fit_iv(data)
    elif kind=="switch_iv":
        fit=fit_switch(data,meta)
    elif kind=="flux_spectrum":
        fit=fit_flux(data,meta)
    else:
        fit=fit_delay(data,kind)
    result={"schema":VERSION,"input_sha256":sha256(raw).hexdigest(),"metadata":meta,
            "origin":"synthetic" if meta["synthetic"]=="true" else "declared_unverified",
            "status":"review" if fit["flags"] else "exploratory","columns":HEADERS[kind].split(","),
            "samples":len(data),"versions":{"numpy":np.__version__,"scipy":scipy.__version__},**fit}
    return {**result,"sha256":digest(result)}


def replay(raw,saved):
    doc=dict(saved)
    claimed=doc.pop("sha256")
    require(claimed==digest(doc),"Modified report")
    result=analyze(raw)
    require(result["input_sha256"]==saved["input_sha256"] and result["schema"]==saved["schema"],"Source mismatch")
    require(set(result)==set(saved),"Unexpected report fields")
    for key,value in result.items():
        if key in {"values","ci95","versions","sha256","residuals"}:
            continue
        if isinstance(value,float):
            np.testing.assert_allclose(value,saved[key],rtol=1.e-5,atol=1.e-7)
        else:
            require(value==saved[key],"Changed report field "+key)
    for section in ("values","ci95"):
        require(set(result[section])==set(saved[section]),"Output names changed")
        for key,entry in result[section].items():
            np.testing.assert_allclose(entry,saved[section][key],rtol=1.e-5,atol=1.e-7)
    np.testing.assert_allclose(result["residuals"],saved["residuals"],rtol=1.e-5,atol=1.e-7)
    return result



def fixture(kind, bad=False):
    """Synthetic examples are explicitly marked. Bad examples are rejected before fitting."""
    rng=np.random.default_rng(2714)
    meta={"kind":kind,"synthetic":"true","sample_serial":"SYNTHETIC-001","object_id":"OBJ-Q1",
          "temperature_k":.02,"measured_at":"2026-12-13T08:00:00+08:00",
          "reference_plane":"synthetic circuit","notes":"SYNTHETIC SOFTWARE TEST ONLY"}
    if kind in ("room_iv","switch_iv"):
        meta.update(device_scope="single",object_id="OBJ-JJA")
    else:
        meta.update(power_dbm=-112,flux_phi0=.1)
    if kind=="room_iv":
        meta.update(temperature_k=295)
        x=np.linspace(-150,150,61)
        rows=np.c_[x,(-9 if bad else 9)*x+3+rng.normal(0,.5,len(x))]
    elif kind=="switch_iv":
        meta.update(switch_voltage_uv=8.)
        rows=[]
        for run in range(24):
            threshold=40.+rng.normal(0,1.)
            for current in np.linspace(0,55,111):
                voltage=20. if current>=threshold and not (bad and run==7) else 0.
                rows.append([run,current,voltage+rng.normal(0,.2)])
    elif kind=="s21":
        meta.update(object_id="OBJ-R1")
        x=np.linspace(6.49,6.51,241)
        y=(.95+.08j)*(1-.88/(1+2j*(x-6.5)/.0014))
        if bad:
            y[:]=1.
        else:
            y+=rng.normal(0,.0004,len(x))+1j*rng.normal(0,.0004,len(x))
        rows=np.c_[x,y.real,y.imag]
    elif kind=="standard_rb":
        rows=[]
        for m in (0,1,2,4,8,16,32,48,64,96,128,160,192,256,320):
            for s in range(8):
                p=.5+.46*.99**m
                rows.append([m,0 if bad else s,rng.binomial(2000,p)/2000])
    elif kind=="flux_spectrum":
        meta.pop("flux_phi0")
        meta.update(capacitance_ff=82.48)
        x=np.linspace(0,.35 if bad else .5,21)
        rows=np.c_[x,flux_model(x,82.48,42.5,13/42.5,96)+rng.normal(0,.0003,len(x))]
    else:
        x=np.linspace(0,100,201)
        if kind in ("ramsey","t2star"):
            y=.5+.41*np.cos(2*np.pi*.17*x+.36)*np.exp(-x/23.)
        else:
            y=.08+.83*np.exp(-x/(32. if kind=="t1" else 26.))
        y=rng.binomial(5000,y)/5000
        if bad:
            y[:]=.4
        rows=np.c_[x,y]
    out=io.StringIO()
    for key,value in meta.items():
        out.write(f"# {key}={value}\n")
    out.write(HEADERS[kind]+"\n")
    np.savetxt(out,np.asarray(rows),delimiter=",",fmt="%.13g")
    return out.getvalue().encode()


def examples(folder):
    folder.mkdir(parents=True,exist_ok=False)
    invalid=folder/"rejected"
    invalid.mkdir()
    table=[]
    for kind in HEADERS:
        raw=fixture(kind)
        report=analyze(raw)
        path=folder/(kind+".csv")
        path.write_bytes(raw)
        result=path.with_suffix(".json")
        result.write_text(json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf8")
        replay(path.read_bytes(),json.loads(result.read_bytes()))
        negative=fixture(kind,True)
        (invalid/path.name).write_bytes(negative)
        try:
            analyze(negative)
        except ValueError as exc:
            rejection=str(exc)
        else:
            raise RuntimeError("Counterexample accepted: "+kind)
        print(kind,report["status"],report["values"],report["flags"])
        table.append([kind,report["status"],report["samples"],rejection,report["input_sha256"],report["sha256"]])
    with (folder/"index.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["kind","status","n","counterexample_rejection","csv_sha256","json_payload_sha256"])
        w.writerows(table)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("trace",type=Path,nargs="?")
    options=cli.add_mutually_exclusive_group()
    options.add_argument("--out",type=Path)
    options.add_argument("--check",type=Path)
    options.add_argument("--examples",type=Path)
    args=cli.parse_args()
    if bool(args.trace)==bool(args.examples):
        cli.error("Specify one trace or --examples")
    if args.examples:
        examples(args.examples)
        return
    if args.check:
        result=replay(args.trace.read_bytes(),json.loads(args.check.read_bytes()))
        print("Recomputed values, CI and residuals match",result["status"])
        return
    result=analyze(args.trace.read_bytes())
    text=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)
    if args.out:
        with args.out.open("x",encoding="utf8") as f:
            f.write(text)
        print(result["status"],result["values"],result["flags"])
    else:
        print(text)


if __name__=="__main__":
    try:
        main()
    except (ValueError,AssertionError,KeyError,TypeError,csv.Error,OSError,ArithmeticError,np.linalg.LinAlgError) as exc:
        raise SystemExit(f"Trace rejected: {exc}") from exc
