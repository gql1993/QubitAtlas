"""Recheck a readout export or record example conditions without accessing a project database."""
import argparse
import json
import math
from pathlib import Path

import numpy as np
from scipy.constants import c

from app.v2.readout_review import Readout, evaluate
from scripts.check_qubit_field import read_signed, require


def verify(doc, baseline=None):
    spec = Readout.model_validate(doc["request"])
    if spec.review_sha256:
        require(baseline and baseline["sha256"] == spec.review_sha256, "Supply the corresponding accuracy report")
        require(all(getattr(spec,k) == baseline["request"]["circuit"][k] for k in ("ic1_na","ic2_na","flux_phi0"))
                and spec.capacitance_ff == baseline["baseline"]["capacitance_ff"], "Operating-point mismatch")
    rerun = evaluate(spec)
    # A separate complex quadratic gives the poles of the open 1-excitation model.
    fq = doc["qubit"]["f01_ghz"]*1000
    fr = c/(spec.length_mm*1e3*math.sqrt(spec.epsilon_eff)*(4 if spec.resonator=="quarter" else 2))
    width = fr*(1/spec.q_external+1/spec.q_internal)
    g = doc["dressed"]["g_mhz"]
    center = (fq+fr-.5j*width)/2
    offset = np.sqrt(complex((fq-fr+.5j*width)**2/4 + g*g))
    recovered = [complex(p["frequency_mhz"], -.5*p["linewidth_mhz"]) for p in doc["mixed_modes"]]
    expected = np.array([center+offset, center-offset])
    require(min(abs(expected-recovered).max(),abs(expected-recovered[::-1]).max())<1.e-5, "Pole mismatch")
    require(abs(doc["line"]["linewidth_mhz"]-width)<1.e-7,"Linewidth mismatch")
    require(abs(doc["line"]["ladder"][-1]["fr_ghz"]*1000-fr)<fr*3.e-5,"LC ladder mismatch")
    for section in ("line","dressed","cutoff","qubit","purcell"):
        for key, value in rerun[section].items():
            if isinstance(value,float):
                np.testing.assert_allclose(value,doc[section][key],rtol=1e-7,atol=1e-7)
            elif value is None:
                require(doc[section][key] is None, "Ambiguous state label")
    for key in rerun["s21"]:
        for quantity in ("frequency_ghz","power"):
            np.testing.assert_allclose(rerun["s21"][key][quantity], doc["s21"][key][quantity],
                                       rtol=1e-7,atol=1e-8)
    require(rerun["status"]==doc["status"],"Changed mode assignment")
    return {"status":doc["status"],"sha256":doc["sha256"],"fr_ghz":fr/1000,"g_mhz":g,
            "linewidth_mhz":width,"chi_mhz":doc["dressed"]["chi_mhz"],"purcell_us":doc["purcell"]["dressed_us"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--report", type=Path)
    group.add_argument("--examples", type=Path)
    parser.add_argument("--review", type=Path)
    opts = parser.parse_args()
    base = read_signed(opts.review) if opts.review else None
    if opts.report:
        print(json.dumps(verify(read_signed(opts.report),base)))
        return
    output = opts.examples
    output.mkdir(exist_ok=True,parents=True)
    examples = {"detuned":{}, "resonance":{"length_mm":6.045}, "decoupled":{"coupling_ff":0.}}
    if base:
        examples["review-linked"] = {
            **{k:base["request"]["circuit"][k] for k in ("ic1_na","ic2_na","flux_phi0")},
            "capacitance_ff":base["baseline"]["capacitance_ff"],
            "review_sha256":base["sha256"], "source":"review_baseline",
        }
    for name, settings in examples.items():
        record = evaluate(Readout(project_id="PRJ-SQ01", **settings))
        path = output/f"readout-{name}.json"
        path.write_text(json.dumps(record,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
        print(name,json.dumps(verify(read_signed(path),base)))


if __name__ == "__main__":
    main()
