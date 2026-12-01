"""Method QC page data for VALDO 2021 Task 2 (57 cross-validation cases): hits and errors per size class, Dice against
reference volume, and one centred slice stack per lesion with the outlines of every method.

Methods (all out-of-fold, every case seen only by models that never trained on it; same stage-1 map for all three):
  stage1        3D U-Net a03-aniso-e60-gd, candidate kept when its maximum probability passes the threshold chosen inside the
                training folds ("probability" in the stage-2 run)
  stage1_csf    the same plus the hard rule "majority tissue label is CSF -> reject" ("probability+csf")
  two_stage     stage-1 candidates scored by the pooled stage-2 classifier ("pooled tset-plain", seed offset 0) = the
                detector of manual_check/
Candidates: stage-1 map > 0.15, 26-connected, >= 1 mm3, <= 2100 voxels.

Matching rule (identical to manual_check/ and to the stage-2 evaluation): lesions are 26-connected clusters on the native
0.5 x 0.5 x 1.0 mm grid. A reference lesion is FOUND (TP) when at least one accepted detection shares at least one voxel with
it, otherwise MISSED (FN). An accepted detection that shares no voxel with any reference lesion is a FALSE POSITIVE (FP).

Size: diameter of the circle with the area of the largest axial cross-section of the cluster, d = 2 sqrt(A / pi), A in mm2;
classes < 2 mm, 2 <= d < 5 mm, >= 5 mm (shown as <2, 2-5, >5 mm). Reference lesions are classed by their own size,
false positives by the size of the detection.

Dice per lesion: 2 |G & D| / (|G| + |D|), G = the reference lesion, D = all accepted detections of the method that share a
voxel with G (whole clusters); 0 for a missed lesion. Dice per case: the same on the whole-volume masks.
Volumes in ml on native voxels (0.25 mm3 each).

Inputs (not in this repository; the VALDO 2021 training data and the run outputs):
  --grid        folder with <case>/<case>_image.nii.gz and <case>_label.nii.gz (VALDO Task 2, resampled grid)
  --maps        folder with fold<k>/<case>_pred_proba.nii.gz (out-of-fold stage-1 maps, uint8 = p * 255)
  --candidates  candidates.json of the stage-2 candidate step
  --decisions   decisions jsonl of the stage-2 run (one line per candidate and mode)
  --results     the run's result json (used only to check that the counts here reproduce the stored scores)

    python code/build_methods_qc.py --grid G --maps M --candidates C --decisions D --results R [--procs 4]
Writes method_qc/data.js and method_qc/img/<case>/ (PNG, lossless)."""
import argparse, collections, datetime, importlib, json, os, platform, re, sys
from multiprocessing import Pool

import nibabel as nib
import numpy as np
from nibabel import orientations as nio
from PIL import Image
from scipy import ndimage

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from house_overlay import COL, grey_up, overlay_rgba  # noqa: E402  house colours, window-then-cubic upsampling

METHODS = [("stage1", "probability", "Stage 1 only", "3D U-Net, probability threshold"),
           ("stage1_csf", "probability+csf", "Stage 1 + CSF rule", "3D U-Net, probability threshold, CSF candidates rejected"),
           ("two_stage", "pooled tset-plain", "Two-stage", "3D U-Net candidates scored by the stage-2 classifier (manual_check detector)")]
CLS = (("<2", 0.0, 2.0), ("2-5", 2.0, 5.0), (">5", 5.0, 1e9))
SITES = {"1": "SABRE", "2": "RSS", "3": "ALFA"}
S26 = np.ones((3, 3, 3), bool)
HX = 32          # crop half size in-plane: 32 voxels x 0.5 mm = 16 mm -> 32 mm field
DZ = 3           # slices above and below the centre (1 mm each) -> 7 slices
UP = 6           # points per voxel in-plane: 64 x 6 = 384 px
VOX_ML = 0.5 * 0.5 * 1.0 / 1000.0

ap = argparse.ArgumentParser()
for k in ("grid", "maps", "candidates", "decisions", "results"):
    ap.add_argument("--" + k, required=True)
ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "method_qc"))
ap.add_argument("--procs", type=int, default=4)
A = ap.parse_args()
assert A.procs <= 4, "at most 4 processes"


def diameter(m, zooms):
    area = m.sum(axis=(0, 1)).max() * zooms[0] * zooms[1]      # axis 2 = through-plane (1 mm)
    return float(2 * np.sqrt(area / np.pi))


def size_class(d):
    return next(n for n, a, b in CLS if a <= d < b)


def com(m, box):
    return [int(round(v)) + s.start for v, s in zip(ndimage.center_of_mass(m), box)]


# radiological axial view of a RAS array: rows anterior -> posterior, columns patient right -> left (as manual_check/)
AX = lambda V, xs, ys, z: V[xs, ys, z][::-1, ::-1].T


def build_case(job):
    cid, info, dec = job
    im = nib.load(f"{A.grid}/{cid}/{cid}_image.nii.gz"); zooms = tuple(float(v) for v in im.header.get_zooms()[:3])
    assert np.allclose(zooms, (0.5, 0.5, 1.0), atol=1e-3), (cid, zooms)
    img = np.asarray(im.dataobj).astype(np.float32)
    ref = np.asarray(nib.load(f"{A.grid}/{cid}/{cid}_label.nii.gz").dataobj) > 0
    p = np.asarray(nib.load(f"{A.maps}/fold{info['fold']}/{cid}_pred_proba.nii.gz").dataobj).astype(np.float32) / 255.0
    assert p.shape == img.shape == ref.shape
    LR, nr = ndimage.label(ref, S26); assert nr == info["n_reference"], (cid, nr, info["n_reference"])
    lab, _ = ndimage.label(p > 0.15, S26)
    comps = {}
    for i, b in enumerate(ndimage.find_objects(lab), 1):
        m = lab[b] == i; comps[(tuple(com(m, b)), int(m.sum()))] = (i, b)
    # candidates of this case (shared by all methods), accepted per method
    cands = {}
    for d in dec:
        key = (tuple(d["centre_voxel"]), d["voxels"]); i, b = comps[key]
        c = cands.setdefault(i, dict(lab=i, box=b, touched=set(d["touched"]), p1=d["probability"], acc={}, score={}, thr={}))
        assert c["touched"] == set(d["touched"])
        c["acc"][d["mode"]] = bool(d["accepted"]); c["score"][d["mode"]] = d["score"]; c["thr"][d["mode"]] = d["threshold"]
    for c in cands.values():
        m = lab[c["box"]] == c["lab"]
        ov = sorted(int(v) for v in np.unique(LR[c["box"]][m]) if v > 0)
        assert set(ov) == c["touched"], (cid, ov, c["touched"])            # matching rule reproduces the run's own 'touched'
        c["mask"] = m; c["vox"] = int(m.sum()); c["c"] = com(m, c["box"]); c["d"] = diameter(m, zooms)
    det = {}
    for key, mode, *_ in METHODS:
        D = np.zeros(ref.shape, bool)
        for c in cands.values():
            if c["acc"].get(mode):
                D[c["box"]] |= c["mask"]
        det[key] = D
    # reference lesions
    gts = []
    for i, b in enumerate(ndimage.find_objects(LR), 1):
        m = LR[b] == i; d = diameter(m, zooms); row = dict(kind="gt", lab=i, c=com(m, b), d=round(d, 2), cls=size_class(d),
                                                         ml=round(float(m.sum()) * VOX_ML, 5), vox=int(m.sum()), v={}, dice={})
        G = LR == i
        for key, mode, *_ in METHODS:
            hit = [c for c in cands.values() if c["acc"].get(mode) and i in c["touched"]]
            Dm = np.zeros(ref.shape, bool)
            for c in hit: Dm[c["box"]] |= c["mask"]
            inter = int((G & Dm).sum()); row["v"][key] = "TP" if hit else "FN"
            row["dice"][key] = round(2 * inter / (int(G.sum()) + int(Dm.sum())), 4)
        gts.append(row)
    # detections that share no voxel with a reference lesion (FP for every method that accepts them)
    fps = []
    for c in cands.values():
        if c["touched"]: continue
        acc = {key: c["acc"].get(mode, False) for key, mode, *_ in METHODS}
        if not any(acc.values()): continue
        fps.append(dict(kind="fp", lab=c["lab"], c=c["c"], d=round(c["d"], 2), cls=size_class(c["d"]), ml=round(c["vox"] * VOX_ML, 5),
                        vox=c["vox"], p1=c["p1"], v={k: ("FP" if a else None) for k, a in acc.items()},
                        score={key: c["score"].get(mode) for key, mode, *_ in METHODS}))
    # per-case Dice and counts
    case_row = dict(case=cid, site=SITES[cid[4]], fold=info["fold"], n_ref=int(nr), gt_ml=round(float(ref.sum()) * VOX_ML, 5), m={})
    for key, mode, *_ in METHODS:
        D = det[key]; s = int(ref.sum()) + int(D.sum())
        case_row["m"][key] = dict(dice=(round(2 * int((ref & D).sum()) / s, 4) if s else None), det_ml=round(float(D.sum()) * VOX_ML, 5),
                                  tp=sum(g["v"][key] == "TP" for g in gts), fn=sum(g["v"][key] == "FN" for g in gts),
                                  fp=sum(f["v"][key] == "FP" for f in fps),
                                  thr=sorted({c["thr"][mode] for c in cands.values() if mode in c["thr"]}))
    # pictures: turn every array to RAS with one transform (as manual_check/)
    ornt = nio.io_orientation(im.affine); tr = lambda a: nio.apply_orientation(a, ornt)
    shape0 = img.shape
    imgR, refR = tr(img), tr(ref); brain = imgR > 0; shown = np.where(brain, 1.0 - imgR, 0.0)   # stored image is inverted (1 - I)
    lo, hi = np.percentile(shown[brain], [1, 99.5])
    # verdict masks per method in RAS: tp = accepted detections touching a reference lesion, fp = the others, fn = missed lesions
    lay = {}
    for key, mode, *_ in METHODS:
        tp = np.zeros(shape0, bool); fp = np.zeros(shape0, bool); fn = np.zeros(shape0, bool)
        for c in cands.values():
            if c["acc"].get(mode): (tp if c["touched"] else fp)[c["box"]] |= c["mask"]
        for g in gts:
            if g["v"][key] == "FN": fn |= LR == g["lab"]
        lay[key] = dict(tp=tr(tp), fp=tr(fp), fn=tr(fn))
    # centre voxel index -> RAS index
    def to_ras(c):
        a = np.zeros(shape0, bool); a[tuple(c)] = True; return [int(v) for v in np.argwhere(tr(a))[0]]
    P = (HX, HX, DZ); pad = lambda a: np.pad(a, [(q, q) for q in P])
    S = pad(shown); R = pad(refR); L = {k: {r: pad(v) for r, v in d.items()} for k, d in lay.items()}
    odir = f"{A.out}/img/{cid}"; os.makedirs(odir, exist_ok=True)
    for row in gts + fps:
        rid = f"{cid}_{'g' if row['kind'] == 'gt' else 'd'}{row['lab']:03d}"; row["id"] = rid
        cr = to_ras(row["c"]); cx, cy, cz = cr[0] + P[0], cr[1] + P[1], cr[2] + P[2]
        xs, ys = slice(cx - HX, cx + HX), slice(cy - HX, cy + HX)
        zz = range(cz - DZ, cz + DZ + 1)
        Image.fromarray(np.concatenate([grey_up(AX(S, xs, ys, z), (UP, UP), lo, hi) for z in zz], 0)).save(f"{odir}/{rid}.png", optimize=True)
        for key, *_ in METHODS:
            ovs = [overlay_rgba(dict(gt=AX(R, xs, ys, z), **{r: AX(L[key][r], xs, ys, z) for r in ("tp", "fp", "fn")}), (UP, UP)) for z in zz]
            Image.fromarray(np.concatenate(ovs, 0), "RGBA").save(f"{odir}/{rid}_{key}_o.png", optimize=True)
        row["slice"] = int(row["c"][2]) + 1; row["nz"] = int(shape0[2])
        for k in ("lab",): row.pop(k)
    return dict(case=case_row, lesions=[dict(case=cid, site=case_row["site"], **r) for r in gts + fps])


def versions():
    def v(m):
        try: return importlib.import_module(m).__version__
        except Exception: return "not recorded"
    return dict(python=platform.python_version(), numpy=v("numpy"), scipy=v("scipy"), nibabel=v("nibabel"), pillow=v("PIL"),
                built=f"{datetime.date.today():%Y-%m-%d}")


def aggregate(cases, lesions, sites):
    """Counts per site x method x size class; every number on the page is read from here or from the rows."""
    out = {}
    for site in ["all"] + sites:
        cs = [c for c in cases if site == "all" or c["site"] == site]; n = len(cs); names = {c["case"] for c in cs}
        ls = [l for l in lesions if l["case"] in names]
        out[site] = {"n_scans": n}
        for key, *_ in METHODS:
            o = {}
            for cl in [x[0] for x in CLS] + ["all"]:
                g = [l for l in ls if l["kind"] == "gt" and (cl == "all" or l["cls"] == cl)]
                f = [l for l in ls if l["kind"] == "fp" and l["v"][key] == "FP" and (cl == "all" or l["cls"] == cl)]
                tp = sum(l["v"][key] == "TP" for l in g); fn = len(g) - tp
                o[cl] = dict(gt=len(g), tp=tp, fn=fn, fp=len(f), sens=(round(tp / len(g), 4) if g else None),
                             fp_per_scan=round(len(f) / n, 4) if n else None)
            a = o["all"]; denom = 2 * a["tp"] + a["fp"] + a["fn"]
            o["all"]["f1"] = round(2 * a["tp"] / denom, 4) if denom else None
            dl = [l["dice"][key] for l in ls if l["kind"] == "gt"]
            o["all"]["median_lesion_dice"] = round(float(np.median(dl)), 4) if dl else None
            dl_tp = [l["dice"][key] for l in ls if l["kind"] == "gt" and l["v"][key] == "TP"]
            o["all"]["median_lesion_dice_found"] = round(float(np.median(dl_tp)), 4) if dl_tp else None
            dc = [c["m"][key]["dice"] for c in cs if c["n_ref"] > 0]
            o["all"]["median_case_dice"] = round(float(np.median(dc)), 4) if dc else None
            o["all"]["n_case_dice"] = len(dc)
            out[site][key] = o
    return out


if __name__ == "__main__":
    cand = json.load(open(A.candidates))
    cases = sorted(cand["cases"])
    assert len(cases) == 57 and all(re.fullmatch(r"sub-[123]\d\d", c) for c in cases), "VALDO Task 2 cases only"
    modes = {m for _, m, *_ in METHODS}
    dec = [json.loads(l) for l in open(A.decisions)]
    dec = [d for d in dec if d["cohort"] == "valdo" and d["mode"] in modes]
    assert {d["case"] for d in dec} <= set(cases)
    for m in modes: assert sum(d["mode"] == m for d in dec) == len(cand["candidates"]), m
    by = collections.defaultdict(list)
    for d in dec: by[d["case"]].append(d)
    os.makedirs(A.out, exist_ok=True)
    with Pool(A.procs) as pool:
        res = pool.map(build_case, [(c, cand["cases"][c], by[c]) for c in cases])
    case_rows = [r["case"] for r in res]; lesions = [l for r in res for l in r["lesions"]]
    sites = ["SABRE", "RSS", "ALFA"]
    agg = aggregate(case_rows, lesions, sites)
    stored = json.load(open(A.results))["results"]
    for key, mode, *_ in METHODS:   # reproduce the stored lesion-level scores of the run exactly
        a = agg["all"][key]["all"]; s = stored[mode]["valdo"]
        assert abs(a["sens"] - s["sensitivity"]) < 6e-4, (mode, a["sens"], s)
        assert abs(a["fp_per_scan"] - s["fp_per_case"]) < 6e-4, (mode, a["fp_per_scan"], s)
        assert abs(a["f1"] - s["f1"]) < 6e-4, (mode, a["f1"], s)
    thr = {key: sorted({t for c in case_rows for t in c["m"][key]["thr"]}) for key, *_ in METHODS}
    D = dict(methods=[dict(key=k, mode=m, name=n, desc=t, thresholds=thr[k]) for k, m, n, t in METHODS],
             classes=[dict(key=k, lo=a, hi=(None if b > 1e8 else b)) for k, a, b in CLS], sites=sites,
             cases=case_rows, lesions=lesions, agg=agg, view=dict(half_mm=HX * 0.5, slices=2 * DZ + 1, dz_mm=1.0, up=UP, px=2 * HX * UP),
             colours={k: "#%02X%02X%02X" % v for k, v in COL.items()}, versions=versions(),
             candidates=dict(n=len(cand["candidates"]), threshold=cand["threshold"], min_mm3=cand["min_mm3"]))
    open(f"{A.out}/data.js", "w").write("window.MQ=" + json.dumps(D, separators=(",", ":")) + ";\n")
    print(A.out, "cases", len(case_rows), "lesions", sum(l["kind"] == "gt" for l in lesions), "fp-locations", sum(l["kind"] == "fp" for l in lesions))
    for key, *_ in METHODS: print(key, {c: agg["all"][key][c] for c in ("<2", "2-5", ">5", "all")})
