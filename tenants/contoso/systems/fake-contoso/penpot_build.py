"""Builds designs/<name>.penpot (Penpot binfile v3) from designs/<name>.yaml.

    python3 tenants/contoso/systems/fake-contoso/penpot_build.py          # write the .penpot files
    python3 tenants/contoso/systems/fake-contoso/penpot_build.py --check  # exit 1 if one is stale

The package is a zip: manifest.json, files/<file>.json, pages (+ one JSON per shape), colors,
typographies and components, in the layout of Penpot's backend/src/app/binfile/v3.clj. Output is
deterministic (ids are uuid5 of names, fixed times and zip dates), so Git can tell when it is stale.
"""

import io
import json
import sys
import uuid
import zipfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent / "designs"
NS = uuid.UUID("c0a7e5a0-1e4f-4b7a-9d2b-5f0c7a1e0001")
ROOT = "00000000-0000-0000-0000-000000000000"
STAMP = "2026-01-01T00:00:00Z"
DATA_VERSION = 67  # Penpot file data version (common/files/defaults.cljc)
FEATURES = ["components/v2", "design-tokens/v1", "fdata/path-data", "fdata/shape-data-type",
            "layout/grid", "plugins/runtime", "styles/v2", "tokens/numeric-input", "variants/v1"]
MATRIX = {"a": 1, "b": 0, "c": 0, "d": 1, "e": 0, "f": 0}
FONT = "sourcesanspro"


def uid(*parts) -> str:
    return str(uuid.uuid5(NS, "/".join(str(p) for p in parts)))


def fill(color: str) -> list:
    return [{"fillColor": color, "fillOpacity": 1}]


def geometry(x, y, w, h) -> dict:
    return {
        "x": x, "y": y, "width": w, "height": h,
        "selrect": {"x": x, "y": y, "width": w, "height": h, "x1": x, "y1": y, "x2": x + w, "y2": y + h},
        "points": [{"x": x, "y": y}, {"x": x + w, "y": y}, {"x": x + w, "y": y + h}, {"x": x, "y": y + h}],
        "transform": MATRIX, "transformInverse": MATRIX,
    }


def shape(sid, kind, name, parent, frame, x, y, w, h, **extra) -> dict:
    return {"id": sid, "type": kind, "name": name, "parentId": parent, "frameId": frame,
            **geometry(x, y, w, h), **extra}


def text_content(spec: dict) -> dict:
    style = {"fontId": FONT, "fontFamily": FONT, "fontVariantId": str(spec.get("weight", "400")),
             "fontSize": str(spec["size"]), "fontWeight": str(spec.get("weight", "400")),
             "fontStyle": "normal", "textDecoration": "none", "textTransform": "none",
             "fills": fill(spec["color"])}
    return {"type": "root", "verticalAlign": "top", "children": [{"type": "paragraph-set", "children": [
        {"type": "paragraph", "textAlign": "left", **style, "children": [{"text": spec["text"], **style}]}]}]}


def text_shape(sid, spec, parent, frame, dx=0, dy=0) -> dict:
    return shape(sid, "text", spec["text"], parent, frame,
                 spec["x"] + dx, spec["y"] + dy, spec["width"], spec["height"],
                 content=text_content(spec), growType="fixed")


def root_frame(children) -> dict:
    return shape(ROOT, "frame", "Root Frame", ROOT, ROOT, 0, 0, 0.01, 0.01,
                 shapes=children, fills=fill("#FFFFFF"), hideFillOnExport=True)


def build_page(src: dict, fid: str, components: list) -> tuple:
    """-> (page json, {shape id: shape json}, main-instance records for this page)."""
    pid = uid(fid, "page", src["name"])
    objects, top, mains = {}, [], []
    for f in src.get("frames") or []:
        frame_id = uid(pid, "frame", f["name"])
        kids = []
        for i, t in enumerate(f.get("texts") or []):
            tid = uid(frame_id, "text", i)
            objects[tid] = text_shape(tid, t, frame_id, frame_id, f["x"], f["y"])  # Penpot coordinates are absolute
            kids.append(tid)
        objects[frame_id] = shape(frame_id, "frame", f["name"], ROOT, frame_id, f["x"], f["y"], f["width"],
                                  f["height"], shapes=kids, fills=fill(f["fill"]), showContent=True)
        top.append(frame_id)
    for c in components:
        if c["page"] != src["name"]:
            continue
        cid, main = uid(fid, "component", c["name"]), uid(pid, "main", c["name"])
        t = c["text"]
        tid = uid(main, "text")
        objects[tid] = text_shape(tid, t, main, main)
        objects[main] = shape(main, "frame", c["name"], ROOT, main, 0, 0, c["width"], c["height"], shapes=[tid],
                              fills=fill(c["fill"]), r1=8, r2=8, r3=8, r4=8, componentId=cid, componentFile=fid,
                              componentRoot=True, mainInstance=True)
        top.append(main)
        mains.append({"id": cid, "name": c["name"], "path": c["path"], "mainInstanceId": main,
                      "mainInstancePage": pid})
    objects[ROOT] = root_frame(top)
    return {"id": pid, "name": src["name"], "background": "#E8E9EA"}, objects, mains


def build(src: dict) -> bytes:
    fid = uid("file", src["name"])
    entries = {}
    pages = src["pages"]
    components = []
    for index, p in enumerate(pages):
        page, objects, mains = build_page(p, fid, src.get("components") or [])
        entries[f"files/{fid}/pages/{page['id']}.json"] = {**page, "index": index}
        for sid, obj in objects.items():
            entries[f"files/{fid}/pages/{page['id']}/{sid}.json"] = obj
        components += mains
    for c in components:
        entries[f"files/{fid}/components/{c['id']}.json"] = c
    for c in src["tokens"]["colors"]:
        cid = uid(fid, "color", c["name"])
        entries[f"files/{fid}/colors/{cid}.json"] = {
            "id": cid, "name": c["name"], "path": c["path"], "color": c["color"], "opacity": 1}
    for t in src["tokens"]["typographies"]:
        tid = uid(fid, "typography", t["name"])
        entries[f"files/{fid}/typographies/{tid}.json"] = {
            "id": tid, "name": t["name"], "path": t["path"], "fontId": FONT, "fontFamily": FONT,
            "fontVariantId": str(t["weight"]), "fontSize": str(t["size"]), "fontWeight": str(t["weight"]),
            "fontStyle": "normal", "lineHeight": "1.2", "letterSpacing": "0", "textTransform": "none"}
    entries[f"files/{fid}.json"] = {
        "id": fid, "name": src["name"], "revn": 1, "vern": 0, "createdAt": STAMP, "modifiedAt": STAMP,
        "isShared": False, "version": DATA_VERSION, "features": FEATURES, "options": {"componentsV2": True}}
    manifest = {"type": "penpot/export-files", "version": 1, "generatedBy": "fake-contoso/penpot_build.py",
                "files": [{"id": fid, "name": src["name"], "features": FEATURES}], "relations": []}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path, data in [("manifest.json", manifest), *sorted(entries.items())]:
            info = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(info, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return out.getvalue()


def designs() -> list:
    return sorted(HERE.glob("*.yaml"))


def main(argv) -> int:
    stale = []
    for src in designs():
        target = src.with_suffix(".penpot")
        data = build(yaml.safe_load(src.read_text(encoding="utf-8")))
        if "--check" in argv:
            if not target.exists() or target.read_bytes() != data:
                stale.append(target.name)
        else:
            target.write_bytes(data)
    if stale:
        print(f"stale: {', '.join(stale)}; run python3 tenants/contoso/systems/fake-contoso/penpot_build.py")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
