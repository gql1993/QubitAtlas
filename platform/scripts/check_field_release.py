"""Check a downloaded field manifest and replay both meshes without a platform DB.

Run with a trusted copy of this program and check_qubit_field.py. Supply the
original manifest SHA-256 from the reviewing organisation independently.
"""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile

if __package__:
    from .check_qubit_field import require, verify
else:
    from check_qubit_field import require, verify


def digest(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, allow_nan=False,
        ensure_ascii=False, separators=(",",":")).encode()).hexdigest()


def check(package, expected):
    with ZipFile(package) as archive, tempfile.TemporaryDirectory() as temp:
        files = {"report":"field.json","gds":"chip.gds","source":"drawing.source","pdf":"drawing.pdf"}
        require(sorted(archive.namelist()) == sorted(["manifest.json","input.json",*files.values()]),
                "Unexpected, duplicate or missing package member")
        for name in ["manifest.json", "input.json", "field.json"]:
            require(archive.getinfo(name).file_size <= 64*1024*1024, "Oversize JSON member")
        meta = json.loads(archive.read("manifest.json"))
        require(meta["project"]=="PRJ-SQ01" and meta["files"]==files, "Wrong project or file map")
        require(meta["status"] in ("published","withdrawn"), "Unknown state")
        submit, = [r for r in meta["review"] if r["action"]=="submit"]
        review, = [r for r in meta["review"] if r["action"]=="publish"]
        require(review["actor"] not in (submit["actor"],meta["evidence"]["field_owner"],
            meta["evidence"]["adopted_by"]) and review["decision"]=="approve", "Review mismatch")
        require(meta["sha256"] == expected == digest([meta["baseline"],sorted(meta["items"]),
            meta["evidence"],submit["actor"],submit["note"]]), "Unexpected manifest digest")
        index = {role:(identifier,rev,sha) for typ,identifier,rev,sha,role in meta["items"]}
        for role,filename in files.items():
            with archive.open(filename) as stream:
                require(hashlib.file_digest(stream,"sha256").hexdigest()==index[role][2], filename+" mismatch")
        snap = json.loads(archive.read("input.json"))
        require(digest(snap)==index["report"][1] and "FLD-"+digest(snap)==index["report"][0],
                "Input snapshot mismatch")
        require(snap["artifact_sha256"]==index["report"][2] and
                snap["geometry"]["gds_sha256"]==index["gds"][2] and
                snap["report_sha256"]==meta["evidence"]["report_sha256"], "Source link mismatch")
        doc = json.loads(archive.read("field.json"))
        require(doc["sha256"]==snap["report_sha256"] and doc["request"]==snap["request"],
                "Report reference mismatch")
        target = Path(temp)/"field.json"
        target.write_bytes(archive.read("field.json"))
        return {"manifest":meta["id"],"recorded_status":meta["status"],"replay":verify(target),
                "notice":"请向签发方核对清单当前状态和审签身份。摘要只校验内容一致性。"}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("manifest_sha256")
    args=parser.parse_args()
    print(json.dumps(check(args.archive,args.manifest_sha256),ensure_ascii=False,indent=2))
