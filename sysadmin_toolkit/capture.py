"""Local two-photo inventory prototype with transactional evidence history."""
import hashlib
import io
import json
import math
import re
import secrets
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

from flask import abort, g, jsonify, render_template, request, send_file, session
from PIL import Image, UnidentifiedImageError

from .core import InputError
from . import __version__
from .auth import allowed

EMPTY_PHOTO = (b"", "", "")
CAPTURE_MODES = {"legacy", "it", "ordinary", "bulk"}
PHOTO_LIMIT = 20 * 1024 * 1024
FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


def text_value(value, name, maximum=250):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise InputError(f"Invalid {name}")
    return value.strip()


def coordinate(value, low, high):
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InputError("Invalid coordinates") from exc
    if not math.isfinite(n) or not low <= n <= high:
        raise InputError("Invalid coordinates")
    return n


def distance_m(lat, lon, other_lat, other_lon):
    a, b = math.radians(lat), math.radians(other_lat)
    dlat = b - a
    dlon = math.radians(other_lon - lon)
    x = math.sin(dlat / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(dlon / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(min(1, x)))


def load_sites(path):
    if path is None:
        return [{"id": "demo", "name": "Demo branch", "latitude": 0.0,
                 "longitude": 0.0, "radius_m": 200, "rooms": {"demo-room":"Demo room"}}]
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError("Cannot read site configuration") from exc
    if not isinstance(data, list) or not data or len(data) > 1000:
        raise InputError("Expected 1–1000 sites")
    sites = {}
    for item in data:
        if not isinstance(item, dict):
            raise InputError("Invalid site")
        key = text_value(item.get("id"), "site ID", 64)
        name = text_value(item.get("name"), "site name")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", key) or not name or key in sites:
            raise InputError("Invalid or duplicate site ID or missing name")
        rooms = item.get("rooms", {})
        if not isinstance(rooms, dict) or len(rooms) > 1000:
            raise InputError("Expected up to 1000 rooms per site")
        for room_id, label in rooms.items():
            if not isinstance(room_id,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",room_id) or not text_value(label,"room name"):
                raise InputError("Invalid room ID or name")
        sites[key] = {"id": key, "name": name, "rooms": rooms,
                      "latitude": coordinate(item.get("latitude"), -90, 90),
                      "longitude": coordinate(item.get("longitude"), -180, 180),
                      "radius_m": coordinate(item.get("radius_m"), 10, 5000)}
    return list(sites.values())


def locate(sites, lat, lon, accuracy):
    lat, lon = coordinate(lat, -90, 90), coordinate(lon, -180, 180)
    accuracy = coordinate(accuracy, 0, 100000)
    # Require the entire accuracy circle to be inside only one site, and
    # not intersect another: ambiguous fixes always require manual selection.
    candidates = []
    for site in sites:
        distance = distance_m(lat, lon, site["latitude"], site["longitude"])
        if distance <= site["radius_m"] + accuracy:
            candidates.append((site, distance))
    if len(candidates) == 1 and candidates[0][1] + accuracy <= candidates[0][0]["radius_m"]:
        return candidates[0][0]["id"]
    return None


def read_photo(upload):
    if not upload or not upload.filename:
        raise InputError("Both photographs are required")
    data = upload.stream.read(PHOTO_LIMIT + 1)
    if not 0 < len(data) <= PHOTO_LIMIT:
        raise InputError("Each photo must be 1 byte to 20 MiB")
    try:
        with Image.open(io.BytesIO(data)) as img:
            mime = FORMATS.get(img.format)
            if not mime or img.width * img.height > 40_000_000 or getattr(img, "n_frames", 1) != 1:
                raise InputError("Use a single JPEG, PNG or WebP image up to 40 million pixels")
            img.verify()
        with Image.open(io.BytesIO(data)) as img:
            img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InputError("Invalid photograph") from exc
    return data, mime, hashlib.sha256(data).hexdigest()


def load_categories(path=None):
    """Optional organization-specific categories inherit the ordinary photo policy."""
    result={"ordinary":"Ordinary property"}
    if path:
        try:
            values=json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError,ValueError) as exc:
            raise InputError("Cannot read property category configuration") from exc
        if not isinstance(values,dict) or len(values)>100:
            raise InputError("Expected up to 100 property categories")
        for key,label in values.items():
            if not isinstance(key,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",key) or key in ("it","ordinary") or not text_value(label,"category label"):
                raise InputError("Invalid or reserved property category")
            result[key]=label
    return result


def capture_inputs(form, files):
    mode = form.get("capture_mode", "legacy")
    if mode not in CAPTURE_MODES:
        raise InputError("Invalid capture mode")
    overview = read_photo(files.get("overview")) if files.get("overview") else EMPTY_PHOTO
    label = read_photo(files.get("label")) if files.get("label") else EMPTY_PHOTO
    extra = read_photo(files.get("extra")) if files.get("extra") else EMPTY_PHOTO
    if mode == "it":
        if not label[0] or overview[0] or extra[0]:
            raise InputError("IT capture requires exactly one label photo")
    elif not overview[0] or (not label[0] and (mode in ("legacy","bulk") or form.get("no_label") != "true")):
        raise InputError("Photograph overview and label, or explicitly mark missing label")
    hashes = [p[2] for p in (overview, label, extra) if p[0]]
    if len(hashes) != len(set(hashes)):
        raise InputError("Take different photos")
    return mode, overview, label, extra


def capture_state(mode, values, *, allow_incomplete=False, categories=None):
    usage = values.get("usage", "")
    condition = values.get("condition", "unknown")
    quantity = values.get("quantity", "1")
    if mode == "it":
        if usage not in (("used", "unused", "") if allow_incomplete else ("used", "unused")) or condition not in ("working","broken","unknown"):
            raise InputError("Choose usage and condition")
        return {"property_category":"it", "quantity":"1","usage":usage,"condition":condition}
    if mode == "bulk":
        if not isinstance(quantity,str) or not re.fullmatch(r"[1-9][0-9]{0,5}",quantity) or int(quantity)<2:
            raise InputError("Group quantity must be 2–999999")
        if values.get("confirm_group") not in (True,"true"):
            raise InputError("Confirm that all items share one inventory number")
    else:
        quantity = "1"
    category=values.get("property_category") or "ordinary"
    if mode!="legacy" and category not in (categories or {"ordinary":"Ordinary property"}):
        raise InputError("Unknown property category")
    return {"property_category":"" if mode=="legacy" else category,"quantity":quantity,"usage":"","condition":""}


def register_capture(app, registry, *, sites, kinds, validate_asset, engine, has_ocr, start_worker=False, categories=None, ocr_lang="eng"):
    from .vision import analyze_label
    from .campaigns import register_campaigns, check_campaign
    from .web import STATE_FIELDS
    from tempfile import TemporaryDirectory
    site_index = {site["id"]: site for site in sites}
    category_index=load_categories(categories)
    with registry.connect() as conn:
        registry.lock(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS observations (
            id TEXT PRIMARY KEY, asset_id TEXT NOT NULL, kind TEXT NOT NULL,
            name TEXT NOT NULL, serial_number TEXT NOT NULL, site_id TEXT NOT NULL,
            site_name TEXT NOT NULL, room TEXT NOT NULL, source TEXT NOT NULL,
            recorded_at TEXT NOT NULL, operator TEXT NOT NULL, ocr_text TEXT NOT NULL,
            overview BYTEA NOT NULL, overview_mime TEXT NOT NULL, overview_sha256 TEXT NOT NULL,
            label BYTEA NOT NULL, label_mime TEXT NOT NULL, label_sha256 TEXT NOT NULL
        )""")
        registry.ensure_details(conn, "observations")
        conn.execute("CREATE INDEX IF NOT EXISTS observation_asset ON observations(lower(asset_id))")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS observation_client_key ON observations(operator,client_key) WHERE client_key<>''")

    register_campaigns(app,registry,site_index)

    @app.get("/capture/offline-worker.js")
    def offline_worker():
        # This script contains no authenticated pages, site names, or evidence.
        response = send_file(Path(app.static_folder)/"capture-worker.js",mimetype="text/javascript",max_age=0)
        response.headers["Service-Worker-Allowed"] = "/capture"
        return response

    @app.get("/capture")
    def capture_page():
        session.setdefault("csrf", secrets.token_hex(32))
        from .locale import RU
        lang = request.args.get("lang") or request.accept_languages.best_match(["en","ru"]) or "en"
        lang = "ru" if lang == "ru" else "en"
        translations = RU if lang == "ru" else {}
        return render_template("capture.html", csrf=session["csrf"], version=__version__,
                               lang=lang, translations=translations, t=lambda key: translations.get(key,key),
                               sites=sites, categories=category_index, kinds=kinds, detector=engine is not None, ocr=has_ocr, identity=g.get("identity"),
                               can_capture=not g.get("identity") or allowed(g.identity, {"collector", "auditor"}),
                               can_review=not g.get("identity") or allowed(g.identity, {"auditor"}))

    @app.post("/api/capture/locate")
    def locate_site():
        data = request.get_json()
        if not isinstance(data, dict):
            raise InputError("Expected a GPS fix")
        key = locate(sites, data.get("latitude"), data.get("longitude"), data.get("accuracy"))
        return jsonify(site_id=key, source="gps" if key else "manual")

    @app.post("/api/capture/room-qr")
    def room_qr():
        if request.is_json:
            data=request.get_json()
            code=data.get("code","") if isinstance(data,dict) else ""
        else:
            photo=read_photo(request.files.get("photo"))
            try:
                import zxingcpp
            except ImportError:
                return jsonify(error="Install labels support to scan room QR photographs"),503
            with Image.open(io.BytesIO(photo[0])) as image:
                codes=[c.text for c in zxingcpp.read_barcodes(image.convert("RGB"),formats=zxingcpp.BarcodeFormat.QRCode)]
            if len(codes)!=1:
                raise InputError("Photograph exactly one room QR code")
            code=codes[0]
        if not isinstance(code,str):
            raise InputError("Invalid room code")
        match=re.fullmatch(r"S1ARKROOM:v1:([a-zA-Z0-9_-]{1,64}):([a-zA-Z0-9_-]{1,64})",code)
        if not match:
            raise InputError("Not an inventory room QR code")
        site=site_index.get(match[1],{})
        room=site.get("rooms",{}).get(match[2])
        if not room:
            raise InputError("Unknown branch or room")
        return jsonify(site_id=match[1],room=room)

    def analyze_images(overview, label, lang=None, inventory=()):
        suffix = {v: "." + k.lower().replace("jpeg", "jpg") for k, v in FORMATS.items()}
        result = {"detection": None, "ocr": None, "review_required": True}
        with TemporaryDirectory(prefix="s1ark-capture-") as directory:
            for name, photo in (("overview", overview), ("label", label)):
                if not photo[0]:
                    continue
                path = Path(directory) / (name + suffix[photo[1]])
                path.write_bytes(photo[0])
                if name == "overview" and engine:
                    result["detection"] = engine.detect(path, min_confidence=0.5)
                    result["detection"].pop("image", None)
                elif name == "label":
                    result["ocr"] = analyze_label(path,inventory,lang=lang or ocr_lang,run_ocr=has_ocr)
        return result

    @app.post("/api/capture/queue")
    def queue_capture():
        mode, overview, label, extra = capture_inputs(request.form, request.files)
        site_id = request.form.get("site_id", "")
        if site_id not in site_index:
            raise InputError("Confirm a branch")
        site = site_index[site_id]
        campaign = request.form.get("campaign_id", "")
        room = text_value(request.form.get("room", ""), "room")
        source = "manual"
        if request.form.get("source") == "gps":
            if locate(sites, request.form.get("latitude"), request.form.get("longitude"), request.form.get("accuracy")) != site_id:
                raise InputError("GPS does not confidently match this branch")
            source = "gps"
        identity = g.get("identity")
        operator = identity["id"] if identity else "local-demo"
        state = capture_state(mode,request.form,allow_incomplete=True,categories=category_index)
        client_key = request.form.get("client_key", "")
        if client_key and not re.fullmatch(r"[a-f0-9]{32}", client_key):
            raise InputError("Invalid client capture key")
        if client_key and request.form.get("client_operator") != operator:
            return jsonify(error="Capture belongs to another operator"),403
        fingerprint = hashlib.sha256(json.dumps(
            [mode, site_id, room, source, campaign, state, overview[2], label[2], extra[2]],
            sort_keys=True).encode()).hexdigest()
        key = secrets.token_hex(16)
        with registry.connect() as conn:
            registry.lock(conn)
            if client_key:
                existing = conn.execute("SELECT id,status,client_fingerprint FROM observations WHERE operator=? AND client_key=?",
                                        (operator,client_key)).fetchone()
                if existing:
                    if existing["client_fingerprint"] != fingerprint:
                        return jsonify(error="Capture key already used with different data",code="capture_key_conflict"),409
                    return jsonify(id=existing["id"],status=existing["status"],replayed=True)
            try:
                check_campaign(conn,campaign,site_id,operator)
            except InputError as exc:
                return jsonify(error=str(exc),code="campaign_unavailable"),400
            if conn.execute("SELECT COUNT(*) AS n FROM observations WHERE status='processing' AND operator=?", (operator,)).fetchone()["n"] >= 100:
                return jsonify(error="Queue is full; wait for processing"), 429
            conn.execute("""INSERT INTO observations (id,asset_id,kind,name,serial_number,site_id,site_name,room,source,recorded_at,operator,ocr_text,
                overview,overview_mime,overview_sha256,label,label_mime,label_sha256,manufacturer,model,description,status)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (key,"","other","Awaiting analysis","",site_id,site["name"],room,source,datetime.now(timezone.utc).isoformat(),
                 operator,"",*overview,*label,"","","","processing"))
            conn.execute("UPDATE observations SET capture_mode=?,property_category=?,quantity=?,usage=?,condition=?,campaign_id=?,extra=?,extra_mime=?,extra_sha256=?,client_key=?,client_fingerprint=? WHERE id=?",
                         (mode,*state.values(),campaign,*extra,client_key,fingerprint if client_key else "",key))
        return jsonify(id=key,status="processing"),201

    @app.get("/api/capture/outbox/<client_key>")
    def outbox_receipt(client_key):
        if not re.fullmatch(r"[a-f0-9]{32}",client_key):
            abort(404)
        identity=g.get("identity")
        operator=identity["id"] if identity else "local-demo"
        with registry.connect() as conn:
            row=conn.execute("SELECT id,status,campaign_id FROM observations WHERE operator=? AND client_key=?",
                             (operator,client_key)).fetchone()
        return jsonify(received=bool(row),id=row["id"] if row else None,
                       status=row["status"] if row else None)

    def process_next():
        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(minutes=5)).isoformat()
        claim = secrets.token_hex(16)
        with registry.connect() as conn:
            registry.lock(conn)
            row = conn.execute("""SELECT id,overview,overview_mime,label,label_mime FROM observations
                WHERE status='processing' AND (job_started='' OR job_started<?) ORDER BY recorded_at LIMIT 1""",(cutoff,)).fetchone()
            if not row:
                return False
            conn.execute("UPDATE observations SET job_claim=?,job_started=? WHERE id=?",(claim,now.isoformat(),row["id"]))
        try:
            result = analyze_images((row["overview"],row["overview_mime"]), (row["label"],row["label_mime"]))
            detection = result["detection"] or {}
            ocr = result["ocr"] or {}
            candidates = detection.get("detections",[])
            metadata = ocr.get("metadata",{})
            candidate_kinds = sorted({item.get("kind") for item in candidates
                                      if item.get("kind") in kinds and item.get("kind") != "other"})
            kind = candidate_kinds[0] if len(candidate_kinds)==1 else (ocr.get("label_kind") or "other")
            name = kind.replace("_"," ").replace("-"," ") if kind!="other" else ""
            serials = ocr.get("serial_candidates",[])
            raw = ocr.get("ocr_text","")[:10000]
            # A detected object with ambiguous identity needs review, not a retry.
            status = "pending" if name or raw or candidate_kinds else "failed"
            error = "" if status=="pending" else "No supported object or readable label"
            if len(candidate_kinds)>1:
                error = "Multiple object types; choose the correct item: " + ", ".join(candidate_kinds)
            elif candidate_kinds and len(candidates)>1:
                error = "Several objects detected; confirm the intended item and quantity"
            barcode=ocr.get("barcodes",{})
            verified=barcode.get("corroborated",[])
            barcode_summary=("Verified: "+", ".join(verified)+". " if verified else "")+(str(barcode.get("unclassified_count",0))+" unclassified codes" if barcode.get("unclassified_count",0) else "")
            with registry.connect() as conn:
                conn.execute("""UPDATE observations SET asset_id=?,kind=?,name=?,serial_number=?,manufacturer=?,model=?,description=?,mac_addresses=?,
                    ocr_text=?,status=?,job_error=?,barcode_summary=? WHERE id=? AND job_claim=? AND status='processing'""",
                    (metadata.get("asset_id",""),kind,name,serials[0] if len(serials)==1 else "",
                     metadata.get("manufacturer",""),metadata.get("model",""),metadata.get("description",""),metadata.get("mac_addresses",""),
                     raw,status,error,barcode_summary,row["id"],claim))
        except Exception:
            # Store a bounded, non-sensitive message and keep original evidence for review.
            with registry.connect() as conn:
                conn.execute("UPDATE observations SET status='failed',job_error=? WHERE id=? AND job_claim=?",
                             ("Analysis failed; review photographs or retry",row["id"],claim))
        return True

    app.extensions["inventory_job_tick"] = process_next
    if start_worker:
        def worker():
            while True:
                try:
                    if not process_next():
                        time.sleep(.5)
                except Exception:
                    time.sleep(2)
        threading.Thread(target=worker,daemon=True,name="inventory-analysis").start()

    @app.post("/api/capture/analyze")
    def analyze_pair():
        mode, overview, label, extra = capture_inputs(request.form, request.files)
        result = analyze_images(overview, label, request.form.get("lang", ocr_lang),
                                registry.list() if not g.get("identity") or allowed(g.identity, {"viewer", "auditor"}) else [])
        return jsonify(result)

    @app.post("/api/capture")
    def save_capture():
        mode, overview, label, extra = capture_inputs(request.form, request.files)
        site_id = request.form.get("site_id", "")
        if site_id not in site_index:
            raise InputError("Confirm a branch")
        site = site_index[site_id]
        campaign = request.form.get("campaign_id", "")
        room = text_value(request.form.get("room", ""), "room")
        source = "manual"
        if request.form.get("source") == "gps":
            if locate(sites, request.form.get("latitude"), request.form.get("longitude"),
                      request.form.get("accuracy")) == site_id:
                source = "gps"
            else:
                raise InputError("GPS does not confidently match this branch; select it manually")
        state = capture_state(mode,request.form,categories=category_index)
        raw_ocr = request.form.get("ocr_text", "")
        if len(raw_ocr) > 10000:
            raise InputError("OCR result exceeds 10000 characters")
        raw_id = request.form.get("asset_id", "").strip()
        raw_name = request.form.get("name", "").strip()
        pending = not raw_id or not raw_name or bool(campaign)
        asset = validate_asset(dict(asset_id=raw_id or "PENDING", name=raw_name or "Unidentified item",
                                    kind=request.form.get("kind", "other"),
                                    location=site["name"] + (f" / {room}" if room else ""),
                                    address="", serial_number=request.form.get("serial_number", ""),
                                    manufacturer=request.form.get("manufacturer", ""), model=request.form.get("model", ""),
                                    description=request.form.get("description", ""), mac_addresses=request.form.get("mac_addresses",""), site_id=site_id, **state))
        if not raw_id: asset["asset_id"] = ""
        key = secrets.token_hex(16)
        recorded_at = datetime.now(timezone.utc).isoformat()
        identity = g.get("identity")
        operator = identity["id"] if identity else "local-demo"  # Never trust submitted identity.
        with registry.connect() as conn:
            registry.lock(conn)
            check_campaign(conn,campaign,site_id,operator)
            existing = conn.execute("SELECT * FROM assets WHERE lower(asset_id)=lower(?)", (asset["asset_id"],)).fetchone()
            if existing and (request.form.get("confirm_existing") != "true" or (identity and not allowed(identity, {"auditor"}))):
                if request.form.get("defer_duplicates") == "true":
                    pending = True
                else:
                    return jsonify(error="Asset already exists; explicitly confirm a new observation"), 409
            if existing and not pending:
                asset["asset_id"] = existing["asset_id"]
                # A resurvey without optional label data must not erase known metadata.
                for field in ("manufacturer", "model", "description", "mac_addresses"):
                    if not asset[field]:
                        asset[field] = existing[field]
                if mode=="legacy":
                    for field in state: asset[field]=existing[field]
                fields=("kind","name","location","serial_number","manufacturer","model","description","mac_addresses",*STATE_FIELDS)
                conn.execute("UPDATE assets SET "+",".join(f+"=?" for f in fields)+" WHERE lower(asset_id)=lower(?)",tuple(asset[f] for f in fields)+(asset["asset_id"],))
            elif not pending:
                registry._insert(conn, asset)
            status = "pending" if pending else "confirmed"
            conn.execute("""INSERT INTO observations (id,asset_id,kind,name,serial_number,site_id,site_name,room,source,recorded_at,operator,ocr_text,overview,overview_mime,overview_sha256,label,label_mime,label_sha256,manufacturer,model,description,status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                         (key, asset["asset_id"], asset["kind"], asset["name"], asset["serial_number"],
                          site_id, site["name"], room, source, recorded_at, operator, raw_ocr,
                          *overview, *label, asset["manufacturer"], asset["model"], asset["description"], status))
            conn.execute("UPDATE observations SET mac_addresses=? WHERE id=?",(asset["mac_addresses"],key))
            conn.execute("UPDATE observations SET capture_mode=?,property_category=?,quantity=?,usage=?,condition=?,campaign_id=?,extra=?,extra_mime=?,extra_sha256=? WHERE id=?",
                         (mode,*state.values(),campaign,*extra,key))
        return jsonify(id=key, asset_id=asset["asset_id"], recorded_at=recorded_at, status=status), 201

    @app.get("/api/capture")
    def list_captures():
        identity = g.get("identity")
        limited = identity and not allowed(identity, {"viewer", "auditor"})
        with registry.connect() as conn:
            query = """SELECT id,asset_id,kind,name,serial_number,site_id,site_name,room,
                    source,recorded_at,operator,ocr_text,overview_sha256,label_sha256,manufacturer,model,description,mac_addresses,barcode_summary,status,resolved_by,resolved_at,job_error,job_claim,capture_mode,property_category,quantity,usage,condition,campaign_id,extra_sha256 FROM observations"""
            args = (identity["id"],) if limited else ()
            rows = conn.execute(query + (" WHERE operator=?" if limited else "") +
                                " ORDER BY recorded_at DESC, id DESC", args)
            values=[]
            for row in rows:
                value=dict(row)
                queued=bool(value.pop("job_claim"))
                value["can_resolve"] = (not identity or allowed(identity, {"auditor"}) or
                    (queued and value["operator"]==identity["id"]))
                values.append(value)
            return jsonify(values)

    @app.post("/api/capture/<key>/retry")
    def retry_capture(key):
        identity = g.get("identity")
        if not re.fullmatch(r"[a-f0-9]{32}", key):
            abort(404)
        with registry.connect() as conn:
            registry.lock(conn)
            row = conn.execute("SELECT operator,status,job_claim FROM observations WHERE id=?", (key,)).fetchone()
            if not row:
                abort(404)
            if identity and not allowed(identity, {"auditor"}) and row["operator"] != identity["id"]:
                abort(403)
            if row["status"] != "failed" or not row["job_claim"]:
                return jsonify(error="Only failed recognition jobs can be retried"),409
            if conn.execute("SELECT COUNT(*) AS n FROM observations WHERE status='processing' AND operator=?", (row["operator"],)).fetchone()["n"] >= 100:
                return jsonify(error="Queue is full; wait for processing"),429
            conn.execute("UPDATE observations SET status='processing',job_started='',job_claim='',job_error='' WHERE id=?", (key,))
        return jsonify(status="processing")

    @app.post("/api/capture/<key>/state")
    def update_state(key):
        data=request.get_json()
        if not isinstance(data,dict):
            raise InputError("Expected usage and condition")
        identity=g.get("identity")
        with registry.connect() as conn:
            registry.lock(conn)
            row=conn.execute("SELECT * FROM observations WHERE id=?",(key,)).fetchone()
            if not row:
                abort(404)
            if identity and row["operator"]!=identity["id"] and not allowed(identity,{"auditor"}):
                abort(403)
            if data.get("client_operator", row["operator"]) != row["operator"] or (
                    "client_operator" in data and identity and data["client_operator"] != identity["id"]):
                abort(403)
            if row["capture_mode"]!="it":
                return jsonify(error="Only IT observations can be edited"),409
            state=capture_state("it",data)
            if row["status"]=="confirmed":
                if (row["usage"],row["condition"]) == (state["usage"],state["condition"]):
                    return jsonify(status="saved")
                return jsonify(error="Only unconfirmed IT observations can be edited"),409
            conn.execute("UPDATE observations SET usage=?,condition=? WHERE id=?",(state["usage"],state["condition"],key))
        return jsonify(status="saved")

    @app.post("/api/capture/<key>/resolve")
    def resolve_capture(key):
        identity = g.get("identity")
        if not re.fullmatch(r"[a-f0-9]{32}", key):
            abort(404)
        data = request.get_json()
        if not isinstance(data, dict):
            raise InputError("Expected reviewed asset identity")
        with registry.connect() as conn:
            registry.lock(conn)
            row = conn.execute("SELECT * FROM observations WHERE id=?", (key,)).fetchone()
            if not row:
                abort(404)
            reviewer = not identity or allowed(identity, {"auditor"})
            if not reviewer and (row["operator"] != identity["id"] or not row["job_claim"]):
                abort(403)
            if row["status"] not in ("pending","failed"):
                return jsonify(error="Observation already reviewed"), 409
            check_campaign(conn,row["campaign_id"],row["site_id"],row["operator"],reviewing=True)
            mode=row["capture_mode"]
            values={k:data.get(k,row[k]) for k in ("usage","condition","quantity","property_category")}
            values["confirm_group"]=data.get("confirm_group",False)
            values["property_category"]=row["property_category"]
            state=capture_state(mode,values,categories={**category_index,row["property_category"]:"Previously recorded"})
            asset_id=data.get("asset_id","")
            if not asset_id and data.get("unlabeled") is True and mode in ("it","ordinary"):
                asset_id="TEMP-"+key.upper()
            asset = validate_asset(dict(asset_id=asset_id, name=data.get("name", ""),
                kind=data.get("kind", row["kind"]), serial_number=data.get("serial_number", row["serial_number"]),
                manufacturer=data.get("manufacturer", row["manufacturer"]), model=data.get("model", row["model"]),
                description=data.get("description", row["description"]),mac_addresses=data.get("mac_addresses",row["mac_addresses"]), address="",
                location=row["site_name"] + (f" / {row['room']}" if row["room"] else ""),site_id=row["site_id"],**state))
            existing = conn.execute("SELECT * FROM assets WHERE lower(asset_id)=lower(?)", (asset["asset_id"],)).fetchone()
            if existing:
                if not reviewer:
                    return jsonify(error="Existing ID: auditor must review this match"), 409
                if data.get("confirm_existing") is not True:
                    return jsonify(error="Existing ID: explicitly confirm the match"), 409
                asset["asset_id"] = existing["asset_id"]
                for field in ("manufacturer","model","description","serial_number","mac_addresses"):
                    if not asset[field]: asset[field]=existing[field]
                if mode=="legacy":
                    for field in state: asset[field]=existing[field]
                fields = ("kind","name","location","serial_number","manufacturer","model","description","mac_addresses",*STATE_FIELDS)
                conn.execute("UPDATE assets SET " + ",".join(k+"=?" for k in fields) +
                             " WHERE lower(asset_id)=lower(?)", tuple(asset[k] for k in fields)+(asset["asset_id"],))
            else:
                registry._insert(conn, asset)
            conn.execute("""UPDATE observations SET asset_id=?,name=?,kind=?,serial_number=?,manufacturer=?,model=?,description=?,mac_addresses=?,
                         status='confirmed',resolved_at=?,resolved_by=?,property_category=?,quantity=?,usage=?,condition=? WHERE id=?""",
                         tuple(asset[k] for k in ("asset_id","name","kind","serial_number","manufacturer","model","description","mac_addresses"))+
                         (datetime.now(timezone.utc).isoformat(),identity["id"] if identity else "local-demo",*state.values(),key))
        return jsonify(status="confirmed",asset_id=asset["asset_id"])

    @app.get("/api/capture/<key>/<role>")
    def evidence(key, role):
        if role not in ("overview", "label", "extra") or not re.fullmatch(r"[a-f0-9]{32}", key):
            abort(404)
        identity = g.get("identity")
        limited = identity and not allowed(identity, {"viewer", "auditor"})
        with registry.connect() as conn:
            args = (key, identity["id"]) if limited else (key,)
            row = conn.execute(f"SELECT {role}, {role}_mime FROM observations WHERE id=?" +
                               (" AND operator=?" if limited else ""), args).fetchone()
        if row is None or not row[role]:
            abort(404)
        return send_file(io.BytesIO(row[role]), mimetype=row[role+"_mime"], download_name=role)
