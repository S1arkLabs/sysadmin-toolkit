"""Offline LSTM OCR and conservative inventory matching.

Tesseract is an optional external executable. No network or inventory writes.
"""
import csv
import io
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .core import InputError, indexed

MAX_IMAGE_BYTES = 20 * 1024 * 1024
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{1,63}")
SERIAL_LABEL = re.compile(r"\b(?:serial(?:\s+(?:number|no\.?))?|s/n|sn|серийный\s+номер)\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9._/-]{1,63})\b", re.IGNORECASE)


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
    for word in words:
        lines.setdefault(word.line, []).append(word)
    serials = set()
    for line in lines.values():
        # Low-confidence words remain barriers, not silently joined.
        text = " ".join(w.text if w.confidence >= minimum_confidence else "?" for w in line)
        for match in SERIAL_LABEL.finditer(text):
            value = match.group(1).rstrip(".")
            if IDENTIFIER.fullmatch(value):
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
_SECRET_LINE = re.compile(r"\b(?:password|passwd|passphrase|pin|wps|network key|access key|username|пароль|пин-код)\b", re.I)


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
    "asset_id": re.compile(r"^(?:asset(?: id| number| no\.?)?|inventory(?: id| number| no\.?)?|инвентарный номер|инв\.? номер)\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9._/-]{0,63})$", re.I),
    "model": re.compile(r"^(?:model(?: number| no\.?)?|модель)\s*[:=]\s*(.+)$", re.I),
}
_DESCRIPTION = re.compile(r"^(?:manufactur(?:e|ing) date|date of manufacture|mfg\.? date|production date|date code|дата изготовления|дата производства|год выпуска|made in|country of origin|страна производства|input|output|rated voltage|voltage|power|rated power|frequency|capacity|part number|p/n|напряжение|мощность|частота|ёмкость)\s*[:=]\s*(.+)$", re.I)


def extract_label_fields(words):
    candidates = {"manufacturer": set(), "model": set(), "asset_id": set()}
    descriptions = []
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
        if _DESCRIPTION.fullmatch(text) and len(text) <= 250 and text not in descriptions:
            descriptions.append(text)
    result = {key: next(iter(vals)) if len(vals) == 1 else "" for key, vals in candidates.items()}
    result["description"] = "\n".join(descriptions)[:2000]
    return result

# These explicit product terms are not a model lookup or a substitute for review.
_LABEL_KINDS = {
    "network": r"\b(?:router|ethernet switch|network switch|маршрутизатор|коммутатор)\b",
    "printer": r"\b(?:printer|принтер)\b",
    "monitor": r"\b(?:monitor|монитор)\b",
    "computer": r"\b(?:desktop pc|personal computer|system unit|системный блок)\b",
    "laptop": r"\b(?:laptop|notebook computer|ноутбук)\b",
    "server": r"\b(?:server|сервер)\b",
    "cell_phone": r"\b(?:mobile phone|smartphone|смартфон)\b",
    "telephone": r"\b(?:corded telephone|single line telephone|проводной телефон)\b",
}


def classify_label(words):
    text = " ".join(w.text for w in safe_label_words(words) if w.confidence >= 80)
    matches = [key for key, pattern in _LABEL_KINDS.items() if re.search(pattern, text, re.I)]
    return matches[0] if len(matches) == 1 else ""
