"""Offline LSTM OCR and conservative inventory matching.

Tesseract is an optional external executable. No network or inventory writes.
"""
import csv
import io
import math
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from dataclasses import dataclass
from pathlib import Path

from .core import InputError, indexed

MAX_IMAGE_BYTES = 20 * 1024 * 1024
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
# Retain the observed script: Cyrillic and Latin lookalikes are never converted.
_ID_START = r"[A-Za-zА-Яа-яЁё0-9]"
_ID_REST = r"[A-Za-zА-Яа-яЁё0-9._/-]"
IDENTIFIER = re.compile(_ID_START + _ID_REST + r"{1,63}")
SERIAL_LABEL = re.compile(
    r"\b(?:serial(?:\s+(?:number|no\.?))?|s/n|sn|service\s+tag|"
    r"серийный\s+(?:номер|№)|сер\.?\s*(?:номер|№)|"
    r"заводской\s+(?:номер|№)|зав\.?\s*(?:номер|№))"
    r"(?:(?<=№)|(?=\s|[:#=№]|$))\s*[:#=№]?\s*", re.IGNORECASE)



@dataclass(frozen=True)
class Word:
    text: str
    confidence: float
    box: tuple[int, int, int, int]
    line: tuple[int, int, int, int]


def parse_tsv(tsv):
    """Parse word-level TSV, preserving each OCR box and confidence score."""
    required = {"level", "page_num", "block_num", "par_num", "line_num",
                "left", "top", "width", "height", "conf", "text"}
    reader = csv.DictReader(io.StringIO(tsv), delimiter="\t")
    if not required <= set(reader.fieldnames or []):
        raise InputError("Malformed OCR response: missing TSV columns")
    output = []
    for row in reader:
        if row.get("level") != "5" or not (row.get("text") or "").strip():
            continue
        try:
            confidence = float(row["conf"])
            box = tuple(int(row[x]) for x in ("left", "top", "width", "height"))
            line = tuple(int(row[x]) for x in ("page_num", "block_num", "par_num", "line_num"))
            if not math.isfinite(confidence) or not 0 <= confidence <= 100 or min(box) < 0:
                raise ValueError("invalid box or confidence")
        except (ValueError, TypeError) as exc:
            raise InputError("Malformed OCR word") from exc
        output.append(Word(row["text"].strip(), confidence, box, line))
    return output


def recognize(image, *, lang="eng", timeout=30):
    """Run local Tesseract 5 LSTM engine on an explicitly selected image."""
    image = Path(image).resolve(strict=True)
    if not image.is_file() or image.suffix.lower() not in IMAGE_EXTENSIONS:
        raise InputError("Expected a supported image: PNG, JPEG, TIFF, BMP or WebP")
    if not 0 < image.stat().st_size <= MAX_IMAGE_BYTES:
        raise InputError("Image must be nonempty and no larger than 20 MiB")
    if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\+[a-z][a-z0-9_]*)*", lang):
        raise InputError("Invalid OCR language syntax (for example eng or eng+rus)")
    if not 1 <= timeout <= 120:
        raise InputError("OCR timeout must be between 1 and 120 seconds")
    executable = shutil.which("tesseract")
    if not executable:
        raise InputError("Tesseract is not installed or not on PATH; see docs/vision.md")
    try:
        proc = subprocess.run(
            [executable, str(image), "stdout", "-l", lang, "--oem", "1",
             "--psm", "6", "tsv"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InputError(f"OCR timed out after {timeout} seconds") from exc
    if proc.returncode:
        # Keep potentially sensitive paths and OCR diagnostics out of errors.
        raise InputError("Tesseract failed; check image validity and installed language data")
    return parse_tsv(proc.stdout)


def serial_candidates(words, minimum_confidence):
    """Return labeled serial strings only; never infer a serial from random text."""
    lines = {}
    for word in safe_label_words(words):
        lines.setdefault(word.line, []).append(word)
    serials = set()
    for line in lines.values():
        # Low-confidence words remain barriers, not silently joined.
        text = " ".join(w.text if w.confidence >= minimum_confidence else "?" for w in line)
        for match in SERIAL_LABEL.finditer(text):
            # Parse the complete next token, not a matching prefix of a broken ID.
            # A label without a value must not fall back to treating "number" as an ID.
            tail = text[match.end():].split(maxsplit=1)
            if not tail:
                continue
            value = tail[0].rstrip(".,;")
            if IDENTIFIER.fullmatch(value) and value.casefold() not in {"number", "no", "номер"}:
                serials.add(value.upper())
    return sorted(serials)


def build_index(inventory):
    """Validate identities and index optional manufacturer serial numbers."""
    assets = indexed(inventory, "asset_id")
    serials = {}
    for identity, row in assets.items():
        serial = row.get("serial_number", "").strip().casefold()
        if serial:
            serials.setdefault(serial, []).append(identity)
    return assets, serials


# Best-effort exclusion: credentials must not become searchable inventory metadata.
_SECRET_LINE = re.compile(r"\b(?:password|passwd|passphrase|pin|wps|network key|access key|username|пароль|пин(?:[- ]код)?|логин|ключ\s+(?:сети|доступа|wi-fi)|имя\s+пользователя)\b", re.I)


def safe_label_words(words):
    lines = {}
    for word in words:
        lines.setdefault(word.line, []).append(word)
    return [word for line in lines.values()
            if not _SECRET_LINE.search(" ".join(w.text for w in line))
            for word in line]


def match_photo(words, inventory, *, minimum_confidence=80):
    """Evidence-backed proposed matches; never update inventory."""
    if not math.isfinite(minimum_confidence) or not 0 <= minimum_confidence <= 100:
        raise InputError("Minimum OCR confidence must be between 0 and 100")
    words = safe_label_words(words)
    assets, serial_index = build_index(inventory)
    evidence = []
    for word in words:
        # Full identifiers only. No substring matches, fuzzy guesses or joins.
        token = word.text.strip("()[]{}:;,")
        identity = token.casefold()
        if word.confidence >= minimum_confidence and identity in assets:
            evidence.append({"asset_id": assets[identity]["asset_id"],
                             "text": word.text, "confidence": word.confidence,
                             "box": list(word.box)})
    serials = serial_candidates(words, minimum_confidence)
    matches = {item["asset_id"].casefold() for item in evidence}
    matches.update(identity for serial in serials for identity in serial_index.get(serial.casefold(), []))
    if len(matches) == 1:
        status = "match_candidate"
    elif len(matches) > 1:
        status = "ambiguous"
    elif not words:
        status = "no_text"
    else:
        status = "unmatched"
    return {
        "status": status,
        "candidate_asset_ids": sorted(assets[i]["asset_id"] for i in matches),
        "asset_id_evidence": evidence,
        "serial_candidates": serials,
        "ocr_text": " ".join(w.text for w in words),
        "recognized_word_count": len(words),
        "minimum_confidence": minimum_confidence,
        "review_required": True,
    }


# Only explicitly labeled, high-confidence lines are proposed as metadata.
# No dates or technical values are invented from object appearance.
_LABEL_FIELDS = {
    "manufacturer": re.compile(r"^(?:manufacturer|brand|manufactured by|производитель|изготовитель)\s*[:=]\s*(.+)$", re.I),
    "asset_id": re.compile(r"^(?:(?:asset(?: id| number| no\.?)?|inventory(?: id| number| no\.?)?)\s*[:=]\s*|"
                           r"(?:инвентарный|инв\.?)\s*(?:номер(?:\s*[:=№]\s*|\s+)|№\s*[:=]?\s*))"
                           r"([A-Za-z0-9][A-Za-z0-9._/-]{0,63})$", re.I),
    "model": re.compile(r"^(?:model(?: number| no\.?|/型号)?|модель)\s*[:=]\s*(.+)$", re.I),
}
_DESCRIPTION = re.compile(r"^(?:manufactur(?:e|ing) date|date of manufacture|mfg\.? date|production date|date code|дата изготовления|дата производства|год выпуска|made in|country of origin|страна производства|input|output|rated voltage|voltage|power|rated power|frequency|capacity|part number|p/n|напряжение|мощность|частота|[её]мкость|диагональ)\s*[:=]\s*(.+)$", re.I)


_MAC = re.compile(r"\b(?:MAC|МАС)(?:[ -]*(?:address|адрес))?(?:\s*[1-9][0-9]?)?\s*[:=]\s*((?:[A-F0-9]{2}[:-]){5}[A-F0-9]{2}|[A-F0-9]{12})(?![A-F0-9:-])",re.I)
_MAC_VALUE = re.compile(r"(?:[A-F0-9]{2}[:-]){5}[A-F0-9]{2}|[A-F0-9]{12}",re.I)


def normalize_macs(value):
    """Semicolon-separated addresses; normalize case and delimiters."""
    if not isinstance(value,str):
        raise InputError("Invalid MAC addresses")
    result=[]
    for token in re.split(r"[,;]",value):
        token=token.strip()
        if not token:
            continue
        if not _MAC_VALUE.fullmatch(token):
            raise InputError("Invalid MAC address")
        compact=re.sub(r"[:-]","",token).upper()
        formatted=":".join(compact[i:i+2] for i in range(0,12,2))
        if formatted not in result:
            result.append(formatted)
    if len(result)>12:
        raise InputError("At most twelve MAC addresses")
    return "; ".join(result)


# Restricted, public manufacturer and family hints, only on readable label text.
_MAKERS={"dell":"Dell","dell emc":"Dell EMC","synology":"Synology","lenovo":"Lenovo","d-link":"D-Link","tp-link":"TP-Link","kyocera":"Kyocera","bbk":"BBK"}
_FAMILY_MODEL=re.compile(r"\b(PowerEdge\s+[A-Z][0-9]{3}[A-Z]?)\b",re.I)
_EXTRA_DESC=re.compile(r"^(?:MFG\s+YR\s+\d{4}|(?:DC Input|Express Service Code)\s*:\s*.+|Made in\s+[^:]+|(?:Сделано|Изготовлено|Произведено)\s+в\s+[^:]+)$",re.I)


def extract_label_fields(words):
    candidates = {"manufacturer": set(), "model": set(), "asset_id": set()}
    descriptions = []
    macs=[]
    makers=set()
    family_models=set()
    lines = {}
    for word in safe_label_words(words):
        lines.setdefault(word.line, []).append(word)
    for line in lines.values():
        if any(word.confidence < 80 for word in line):
            continue
        text = " ".join(word.text for word in line).strip()
        for key, pattern in _LABEL_FIELDS.items():
            match = pattern.fullmatch(text)
            if match and 0 < len(match[1]) <= 250:
                candidates[key].add(match[1])
        for key,label in _MAKERS.items():
            if text.casefold().rstrip("®").strip()==key or re.match(r"^"+re.escape(key)+r"(?:®)?\s+(?:PowerEdge|DiskStation|Network Attached Storage|Network Storage Device)\b",text,re.I):
                makers.add(label)
        model=_FAMILY_MODEL.search(text)
        if model: family_models.add(model[1])
        for mac in _MAC.finditer(text):
            val=normalize_macs(mac[1])
            if val not in macs and len(macs)<12: macs.append(val)
        if (_DESCRIPTION.fullmatch(text) or _EXTRA_DESC.fullmatch(text)) and len(text) <= 250 and text not in descriptions:
            descriptions.append(text)
    result = {key: next(iter(vals)) if len(vals) == 1 else "" for key, vals in candidates.items()}
    if not candidates["manufacturer"] and len(makers)==1: result["manufacturer"]=next(iter(makers))
    if not candidates["model"] and len(family_models)==1: result["model"]=next(iter(family_models))
    result["mac_addresses"]="; ".join(macs)
    result["description"] = "\n".join(descriptions)[:2000]
    return result

# These explicit product terms are not a model lookup or a substitute for review.
_LABEL_KINDS = {
    "network": r"\b(?:router|ethernet switch|network switch|маршрутизатор|коммутатор)\b",
    "printer": r"\b(?:printer|принтер)\b",
    "monitor": r"\b(?:monitor|монитор)\b",
    "computer": r"\b(?:desktop pc|personal computer|system unit|системный блок|персональный компьютер)\b",
    "laptop": r"\b(?:laptop|notebook computer|ноутбук)\b",
    "server": r"\b(?:server|сервер|PowerEdge)\b",
    "nas": r"\b(?:network attached storage|network storage device|DiskStation|сетевое хранилище)\b",
    "cell_phone": r"\b(?:mobile phone|smartphone|смартфон)\b",
    "telephone": r"\b(?:corded telephone|single line telephone|проводной телефон|телефонный аппарат)\b",
}


def classify_label(words):
    text = " ".join(w.text for w in safe_label_words(words) if w.confidence >= 80)
    matches = [key for key, pattern in _LABEL_KINDS.items() if re.search(pattern, text, re.I)]
    return matches[0] if len(matches) == 1 else ""


def _label_score(words):
    safe=safe_label_words(words)
    metadata=extract_label_fields(safe)
    evidence=sum(bool(metadata[k]) for k in ("asset_id","model","manufacturer","mac_addresses"))
    evidence+=len(serial_candidates(safe,80))
    quality=sum(min(len(w.text),20)*w.confidence/100 for w in safe if w.confidence>=65 and any(c.isalnum() for c in w.text))
    return evidence,quality


def _unrotate(words, angle, width, height, sx, sy):
    # Coordinates are mapped to the EXIF-upright source, not a rotated derivative.
    def point(x,y):
        if angle==90:return width-y,x
        if angle==180:return width-x,height-y
        if angle==270:return y,height-x
        return x,y
    result=[]
    for w in words:
        x,y,a,b=w.box
        corners=[point(u,v) for u,v in ((x,y),(x+a,y),(x,y+b),(x+a,y+b))]
        xs=[z[0]*sx for z in corners];ys=[z[1]*sy for z in corners]
        l,t=max(0,round(min(xs))),max(0,round(min(ys)))
        r,bottom=min(round(width*sx),round(max(xs))),min(round(height*sy),round(max(ys)))
        result.append(Word(w.text,w.confidence,(l,t,max(0,r-l),max(0,bottom-t)),w.line))
    return result


def _deskew_angle(image):
    """Estimate a small residual rotation by bounded text-row projection.

    Use a reduced grayscale crop; score concentration of dark pixels in rows.
    No extra OCR calls or optional NumPy dependency are needed for estimation.
    Reject weak peaks rather than rotating every noisy photo.
    """
    from PIL import Image,ImageOps
    gray=ImageOps.autocontrast(image.convert("L"))
    gray.thumbnail((700,700))
    if min(gray.size)<60: return 0
    # Crop margins before rotation to reduce the influence of label borders.
    w,h=gray.size
    gray=gray.crop((int(w*.10),int(h*.10),int(w*.90),int(h*.90)))
    ink=gray.point(lambda x:255 if x<125 else 0)
    def score(angle):
        rotated=ink.rotate(angle,resample=Image.Resampling.BILINEAR,expand=False,fillcolor=0)
        w,h=rotated.size
        center=rotated.crop((int(w*.12),int(h*.12),int(w*.88),int(h*.88)))
        rows=list(center.resize((1,center.height),Image.Resampling.BOX).tobytes())
        avg=sum(rows)/len(rows)
        if avg<1: return 0
        return sum((x-avg)**2 for x in rows)/len(rows)/(avg+1)
    baseline=score(0)
    coarse=max(range(-15,16,5),key=score)
    fine=max(range(max(-15,coarse-4),min(15,coarse+4)+1),key=score)
    return fine if abs(fine)>=3 and score(fine)>max(1.0,baseline*1.35) else 0


def _unrotate_arbitrary(words,angle,width,height,rotated_size,sx,sy):
    """Map deskewed word boxes back to bounded EXIF-upright source coordinates."""
    radians=math.radians(angle)
    c,s=math.cos(radians),math.sin(radians)
    rw,rh=rotated_size
    def point(x,y):
        dx,dy=x-rw/2,y-rh/2
        return c*dx-s*dy+width/2,s*dx+c*dy+height/2
    result=[]
    for word in words:
        x,y,w,h=word.box
        corners=[point(a,b) for a,b in ((x,y),(x+w,y),(x,y+h),(x+w,y+h))]
        xs=[a*sx for a,b in corners];ys=[b*sy for a,b in corners]
        left=max(0,min(round(width*sx),round(min(xs))))
        top=max(0,min(round(height*sy),round(min(ys))))
        right=max(left,min(round(width*sx),round(max(xs))))
        bottom=max(top,min(round(height*sy),round(max(ys))))
        result.append(Word(word.text,word.confidence,(left,top,right-left,bottom-top),word.line))
    return result


def _identity_fields(words):
    meta=extract_label_fields(words)
    fields={k:meta[k] for k in ("asset_id","manufacturer","model")}
    serials=serial_candidates(words,80)
    fields["serial"]=serials[0] if len(serials)==1 else ""
    return fields


def _enrich_rotations(best,alternatives):
    """Fill absent explicit fields from unambiguous orthogonal label lines."""
    baseline=_identity_fields(best)
    suggestions={key:set() for key in baseline}
    for words in alternatives:
        fields=_identity_fields(words)
        for key,value in fields.items():
            if value: suggestions[key].add(value)
    missing={key for key,value in baseline.items() if not value and len(suggestions[key])==1}
    if len(serial_candidates(best,80))>1: missing.discard("serial")
    # Only add a missing field, not a second candidate; conflicts stay for review.
    if not missing:
        return best
    result=list(best)
    for words in alternatives:
        lines={}
        for word in safe_label_words(words):
            lines.setdefault(word.line,[]).append(word)
        for line in lines.values():
            data=_identity_fields(line)
            # Never augment from a line carrying conflicting identity information.
            if any(value and ((baseline[key] and baseline[key]!=value) or len(suggestions[key])!=1)
                   for key,value in data.items()):
                continue
            additions={key for key in missing if data[key] and data[key] in suggestions[key]}
            if not additions:
                continue
            number=len(result)+100000
            result.extend(Word(w.text,w.confidence,w.box,(2,1,1,number)) for w in line)
            missing-=additions
    return result


def recognize_label(image, *, lang="eng"):
    """EXIF correction and bounded 0/90/180/270-degree fallback for label photos."""
    from PIL import Image,ImageOps
    with Image.open(image) as original:
        if original.width*original.height>40_000_000 or getattr(original,"n_frames",1)!=1:
            raise InputError("Label exceeds image limits")
        upright=ImageOps.exif_transpose(original).convert("RGB")
    original_size=upright.size
    upright.thumbnail((2400,2400))
    width,height=upright.size
    best=[];best_score=(-1,-1);alternatives=[];best_angle=0
    with TemporaryDirectory(prefix="s1ark-ocr-") as directory:
        path=Path(directory)/"label.png"
        for angle in (0,90,180,270):
            upright.rotate(angle,expand=True).save(path)
            try:
                words=recognize(path,lang=lang,timeout=12)
            except InputError:
                if angle==0: raise
                continue
            score=_label_score(words)
            mapped=_unrotate(words,angle,width,height,original_size[0]/width,original_size[1]/height)
            alternatives.append(mapped)
            if score>best_score:
                best_score=score
                best=mapped;best_angle=angle
            # Strongly labeled upright photos keep the low-latency path.
            if angle==0 and score[0]>=2 and score[1]>=15 and (serial_candidates(words,80) or extract_label_fields(words)["asset_id"]):
                break
        # Poor identifier evidence after orthogonal recognition: estimate a small
        # residual tilt. Try at most two additional local OCR calls, and only
        # accept a result with strictly stronger labeled evidence.
        if best_score[0]<2 or not (serial_candidates(best,80) or extract_label_fields(best)["asset_id"]):
            oriented=upright.rotate(best_angle,expand=True)
            correction=_deskew_angle(oriented)
            if correction:
                for angle in (best_angle+correction,best_angle+correction+180):
                    rotated=upright.rotate(angle,expand=True,resample=Image.Resampling.BICUBIC,fillcolor="white")
                    rotated.save(path)
                    try: words=recognize(path,lang=lang,timeout=12)
                    except InputError: continue
                    score=_label_score(words)
                    mapped=_unrotate_arbitrary(words,angle,width,height,rotated.size,original_size[0]/width,original_size[1]/height)
                    if score[0]>best_score[0]:
                        best_score=score;best=mapped;alternatives.append(mapped)
                        if score[0]>=2 and (serial_candidates(words,80) or extract_label_fields(words)["asset_id"]):
                            break
    return _enrich_rotations(best,[a for a in alternatives if a is not best])


def barcode_evidence(image, words, inventory):
    """Decode locally. Never expose or follow arbitrary QR contents, including Wi-Fi secrets."""
    try:
        import zxingcpp
    except ImportError:
        return {"available":False,"corroborated":[],"candidate_asset_ids":[],"unclassified_count":0}
    from PIL import Image,ImageOps
    metadata=extract_label_fields(words)
    known={a["asset_id"].casefold():a["asset_id"] for a in inventory}
    known_serials={}
    for asset in inventory:
        if asset.get("serial_number"): known_serials.setdefault(asset["serial_number"].strip().casefold(),set()).add(asset["asset_id"])
    accepted={value.casefold():key for key,values in {
        "asset_id":[metadata["asset_id"]],"serial_number":serial_candidates(words,80),
        "mac_addresses":metadata["mac_addresses"].split("; ") if metadata["mac_addresses"] else []
    }.items() for value in values if value}
    corroborated=set();matches=set();unknown=0
    with Image.open(image) as source:
        if source.width*source.height>40_000_000 or getattr(source,"n_frames",1)!=1:
            raise InputError("Label exceeds image limits")
        normalized=ImageOps.exif_transpose(source).convert("RGB")
        normalized.thumbnail((3000,3000))
        for code in zxingcpp.read_barcodes(normalized):
            text=code.text.strip()
            key=text.casefold()
            # A bare code is not an authoritative inventory or serial identifier.
            identified=False
            if key in known:
                matches.add(known[key]);identified=True
            if key in known_serials:
                matches.update(known_serials[key]);identified=True
            if key in accepted:
                corroborated.add(accepted[key])
            elif _MAC_VALUE.fullmatch(text):
                key=normalize_macs(text).casefold()
                if key in accepted:
                    corroborated.add(accepted[key])
                elif not identified: unknown+=1
            elif not identified:
                unknown+=1
    return {"available":True,"corroborated":sorted(corroborated),"candidate_asset_ids":sorted(matches),"unclassified_count":unknown}


def analyze_label(image, inventory, *, lang="eng", run_ocr=True):
    words=recognize_label(image,lang=lang) if run_ocr else []
    result=match_photo(words,inventory)
    result["metadata"]=extract_label_fields(words)
    result["label_kind"]=classify_label(words)
    result["barcodes"]=barcode_evidence(image,words,inventory)
    candidates=sorted(set(result["candidate_asset_ids"])|set(result["barcodes"]["candidate_asset_ids"]))
    result["candidate_asset_ids"]=candidates
    if candidates: result["status"]="match_candidate" if len(candidates)==1 else "ambiguous"
    return result
