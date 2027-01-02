"""Generate bounded, offline review packets from unapproved Open Images candidates."""
import base64
import csv
import hashlib
import tempfile
import io
import json
import re
from pathlib import Path

from .core import InputError
from .dataset import LICENSES, SPLITS
from .openimages import REVIEW_FIELDS, UPSTREAM, read_boxes, read_mapping, read_metadata, read_review, rows, negative_candidate


def collect_candidates(source, shortlist, mapping_file, *, offset=0, limit=100):
    from PIL import Image, ImageDraw

    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 200:
        raise InputError("Offset must be nonnegative and limit must be 1–200")
    mapping = read_mapping(mapping_file)
    selected, seen = [], set()
    for i, row in enumerate(rows(shortlist, REVIEW_FIELDS)):
        identity, split = row["image_id"], row["split"]
        if (not re.fullmatch(r"[0-9a-f]{16}", identity) or split not in SPLITS or identity in seen
                or row["approved"] != "no" or row["source_group"] or row["sha256"]
                or row["license_id"] not in LICENSES - {"OWN-AUTHORIZED"}):
            raise InputError("Expected distinct unapproved shortlist rows")
        seen.add(identity)
        if offset <= i < offset + limit:
            negative_candidate(row)
            selected.append(row)
    if not selected:
        raise InputError("No candidates in the requested batch")
    records = []
    for split in SPLITS:
        reviewed = {row["image_id"]: row for row in selected if row["split"] == split}
        if not reviewed:
            continue
        upstream = Path(source) / UPSTREAM[split]
        metadata = read_metadata(upstream / "metadata.csv", reviewed)
        boxes = read_boxes(upstream / "boxes.csv", reviewed, mapping)
        for identity in sorted(reviewed):
            file = upstream / "images" / (identity + ".jpg")
            if file.is_symlink() or not file.is_file() or not 0 < file.stat().st_size <= 20 * 1024 * 1024:
                raise InputError(f"Missing or invalid candidate image: {identity}")
            original = file.read_bytes()
            # Hash the exact bytes used for preview; import checks the original again.
            digest = hashlib.sha256(original).hexdigest()
            with Image.open(io.BytesIO(original)) as image:
                if image.format != "JPEG" or image.width * image.height > 40_000_000 or image.getexif().get(274, 1) != 1:
                    raise InputError("Use orientation-normalized JPEG images matching upstream coordinates")
                image.load()
                preview = image.convert("RGB")
                preview.thumbnail((1000, 1000))
                plain = io.BytesIO()
                preview.save(plain, format="JPEG", quality=83)
                overlay = preview.copy()
                draw = ImageDraw.Draw(overlay)
                w, h = overlay.size
                for name, xmin, xmax, ymin, ymax in boxes[identity]:
                    xy = (int(xmin*w), int(ymin*h), min(w-1, int(xmax*w)), min(h-1, int(ymax*h)))
                    draw.rectangle(xy, outline="#22d3ee", width=3)
                    draw.text((xy[0]+3, xy[1]+3), name, fill="white", stroke_width=2, stroke_fill="black")
                marked = io.BytesIO()
                overlay.save(marked, format="JPEG", quality=83)
            records.append(dict(image_id=identity, split=split, sha256=digest,
                                classes=sorted({box[0] for box in boxes[identity]}),
                                negative=negative_candidate(reviewed[identity]),
                                negative_classes=sorted(mapping.values()),
                                file=str(file.resolve()), preview=base64.b64encode(plain.getvalue()).decode("ascii"),
                                overlay=base64.b64encode(marked.getvalue()).decode("ascii"), **metadata[identity]))
    return records


def render_packet(records):
    # JSON inside a script element must not permit HTML/script termination.
    payload = json.dumps(records, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return _HTML.replace("/*DATA*/", payload)


def make_packet(source, shortlist, mapping, output, *, offset=0, limit=100):
    records = collect_candidates(source, shortlist, mapping, offset=offset, limit=limit)
    with Path(output).open("x", encoding="utf-8") as handle:
        handle.write(render_packet(records))
    return {"candidates": len(records), "approved": 0, "offset": offset, "limit": limit}


def merge_approved_batches(inputs, output, *, heldout_only=False):
    """Combine only explicit approvals; recheck all IDs, groups and split coverage."""
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise InputError("Review output already exists")
    fields = ["image_id", "split", "source_group", "sha256", "license_id", "approved", "negative", "negative_classes", "license_evidence_url"]
    with tempfile.TemporaryDirectory(prefix=".review-merge-", dir=output.parent) as temp:
        stage = Path(temp) / "merged.csv"
        with stage.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for source in inputs:
                for row in rows(source, REVIEW_FIELDS):
                    writer.writerow({**row, "negative": "yes" if negative_candidate(row) else "no"})
        reviewed = read_review(stage, heldout_only=heldout_only)
        # Exclusive destination creation avoids replacing an existing review.
        with output.open("xb") as handle:
            handle.write(stage.read_bytes())
    return {"approved": sum(len(values) for values in reviewed.values()),
            "by_split": {split: len(values) for split, values in reviewed.items()}}


_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'">
<title>Inventory dataset review</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f7;color:#18242e;font:16px system-ui,sans-serif}
header,main{max-width:1100px;margin:auto;padding:20px}header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1{font-size:23px;margin:0}h2{font-size:19px;margin:8px 0}main{display:grid;grid-template-columns:1.25fr 1fr;gap:16px}
section{background:white;border:1px solid #dce1e5;border-radius:12px;padding:18px;min-width:0}
img{display:block;width:100%;max-height:65vh;object-fit:contain;background:#edf0f3;border-radius:8px}
button,input{font:inherit}button{border:1px solid #b6c2ca;background:white;color:#18242e;padding:10px 14px;border-radius:7px;cursor:pointer}
button.primary{background:#12645b;color:white;border-color:#12645b}button:disabled{opacity:.45;cursor:not-allowed}
.controls{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}label{display:block;margin:12px 0}
input[type=text]{width:100%;padding:10px;border:1px solid #aebcc6;border-radius:7px}
small,p{line-height:1.5}small{color:#536471}a{color:#12645b;overflow-wrap:anywhere}
#file,#creator{overflow-wrap:anywhere}#notice{color:#7b340b;min-height:1.5em}
@media(max-width:750px){main{grid-template-columns:1fr}header,main{padding:12px}}
</style></head>
<body><header><h1>Photo review</h1><div id="progress"></div><div class="controls"><button id="export" class="primary">Export approved CSV</button><button id="ledger">Export review log</button></div></header>
<main><section><img id="photo" alt="Candidate preview"><div class="controls"><button id="toggle">Hide boxes</button><button id="prev">Previous</button><button id="next">Next</button></div><p><small>Preview is resized. Inspect the original at full resolution before approving.</small></p><small id="file"></small></section>
<section><h2 id="identity"></h2><p id="classes"></p><p><strong id="license"></strong><br><span id="creator"></span></p><p><a id="source" target="_blank" rel="noopener noreferrer">Open original source and license</a></p>
<label><input type="checkbox" id="rights"> I verified the source and license for this exact photo.</label>
<label>Verified license evidence URL<input type="text" id="evidence" maxlength="500" placeholder="https://..."></label>
<label><input type="checkbox" id="privacy"> I inspected the full original: no people, private labels or sensitive details.</label>
<label><input type="checkbox" id="boxes"> <span id="boxes-label">I verified all standalone target assets and bounding boxes are correct and complete.</span></label>
<label>Physical object / photo session group<input type="text" id="group" maxlength="120" placeholder="e.g. chair-session-001"></label>
<small>Use the same group for related shots. Related groups must not cross dataset splits. Integrated laptop keyboards and screens are not separate inventory assets.</small>
<label>Review notes / rejection reason<input type="text" id="notes" maxlength="500" placeholder="Reason required to reject"></label>
<div class="controls"><button id="approve" class="primary">Approve</button><button id="reject">Reject</button></div><p id="notice" role="status"></p><small>Decisions are kept only in this tab. Export before closing or reloading. The packet and CSV are private.</small></section></main>
<script>
"use strict";
const rows=/*DATA*/;
const $=id=>document.getElementById(id);
let index=0, marked=true;
const decisions=new Map();
const fields=["image_id","split","source_group","sha256","license_id","approved","negative","negative_classes","license_evidence_url"];
function show(){
 const row=rows[index], decision=decisions.get(row.image_id);
 $("photo").src="data:image/jpeg;base64,"+(marked?row.overlay:row.preview);
 $("toggle").textContent=marked?"Hide boxes":"Show boxes";
 $("identity").textContent=row.image_id+" · "+row.split;
 $("classes").textContent=row.negative ? "Negative candidate · check all classes: "+row.negative_classes.join(", ") : row.classes.join(", ");
 $("boxes-label").textContent=row.negative ? "I inspected the entire original and verified that none of the mapped target classes are present." : "I verified all standalone target assets and bounding boxes are correct and complete.";
 $("license").textContent=row.license_id;
 $("creator").textContent=row.creator;
 $("file").textContent=row.file;
 $("source").href=row.source_url;
 $("group").value=decision?.group||"";
 $("evidence").value=decision?.evidence||"";
 $("notes").value=decision?.notes||"";
 ["rights","privacy","boxes"].forEach(id=>$(id).checked=decision?.status==="approved");
 $("notice").textContent=decision?.status||"Not reviewed";
 $("progress").textContent=(index+1)+" / "+rows.length+" · "+[...decisions.values()].filter(d=>d.status==="approved").length+" approved · "+[...decisions.values()].filter(d=>d.status==="rejected").length+" rejected";
 $("prev").disabled=index===0;$("next").disabled=index===rows.length-1;
}
function advance(){if(index<rows.length-1)index++;show();}
$("prev").onclick=()=>{if(index>0){index--;show();}};
$("next").onclick=()=>{if(index<rows.length-1){index++;show();}};
$("toggle").onclick=()=>{marked=!marked;$("photo").src="data:image/jpeg;base64,"+(marked?rows[index].overlay:rows[index].preview);$("toggle").textContent=marked?"Hide boxes":"Show boxes";};
$("approve").onclick=()=>{
 const group=$("group").value.trim(), row=rows[index], evidence=$("evidence").value.trim(), notes=$("notes").value.trim();
 if(!["rights","privacy","boxes"].every(id=>$(id).checked)){ $("notice").textContent="Complete all three checks.";return;}
 try{
  const url=new URL(evidence);
  if(!/^https?:\/\//.test(evidence)||evidence.includes("\\")||!["https:","http:"].includes(url.protocol)||!url.hostname||url.username||url.password||evidence.length>500||/\s|[\x00-\x1f\x7f]/.test(evidence))throw Error();
 }catch{ $("notice").textContent="Enter the verified source/license evidence URL.";return;}
 if(!/^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$/.test(group)){ $("notice").textContent="Enter a group using 1–120 letters, digits, dots, underscores, colons or hyphens.";return;}
 if(rows.some(r=>r.split!==row.split&&decisions.get(r.image_id)?.status==="approved"&&decisions.get(r.image_id).group===group)){ $("notice").textContent="This group is already approved in another split.";return;}
 decisions.set(row.image_id,{status:"approved",group,evidence,notes});advance();
};
$("reject").onclick=()=>{
 const notes=$("notes").value.trim();
 if(!notes){$("notice").textContent="Enter a rejection reason.";return;}
 decisions.set(rows[index].image_id,{status:"rejected",notes});advance();
};
const quoted=v=>'"'+String(v??"").replaceAll('"','""')+'"';
function saveCSV(columns, data, filename){
 const csv=[columns.join(","),...data.map(r=>columns.map(k=>quoted(r[k])).join(","))].join("\r\n")+"\r\n";
 const url=URL.createObjectURL(new Blob([csv],{type:"text/csv;charset=utf-8"}));
 const a=document.createElement("a");a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
}
function approvedRow(r){
 const d=decisions.get(r.image_id);
 return {...r,source_group:d.group,approved:"yes",negative:r.negative?"yes":"no",negative_classes:r.negative?r.negative_classes.join(";"):"",license_evidence_url:d.evidence};
}
// Protect human review notes from spreadsheet formula execution.
const safeNotes=v=>/^[\s]*[=+@-]|^[\t\r\n]/.test(v)?"'"+v:v;
$("ledger").onclick=()=>{
 const columns=["image_id","split","sha256","license_id","decision","source_group","license_evidence_url","notes"];
 saveCSV(columns,rows.map(r=>{
  const d=decisions.get(r.image_id);
  return {...r,decision:d?.status||"pending",source_group:d?.group||"",license_evidence_url:d?.evidence||"",notes:safeNotes(d?.notes||"")};
 }),"review-log.csv");
};
$("export").onclick=()=>{
 const approved=rows.filter(r=>decisions.get(r.image_id)?.status==="approved");
 if(!approved.length){$("notice").textContent="No approved photos to export.";return;}
 saveCSV(fields,approved.map(approvedRow),"approved-review.csv");
};
show();
</script></body></html>"""
