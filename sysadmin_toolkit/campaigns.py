"""Branch-scoped inventory campaigns with frozen baseline and closing report."""
import io
import json
import secrets
from datetime import date, datetime, timezone

from flask import abort, g, jsonify, render_template, request, send_file, session

from .auth import allowed
from .core import InputError


def now():
    return datetime.now(timezone.utc).isoformat()


def today():
    return datetime.now(timezone.utc).date().isoformat()


def check_campaign(conn, key, site, operator, *, reviewing=False):
    if not key:
        return
    row=conn.execute("SELECT * FROM campaigns WHERE id=?",(key,)).fetchone()
    if not row or row["site_id"]!=site or row["status"]!="open" or (not reviewing and not row["starts_on"]<=today()<=row["ends_on"]):
        raise InputError("Campaign is unavailable for this branch or date")
    people=json.loads(row["assignees"])
    if people and operator not in people:
        raise InputError("Operator is not assigned to this campaign")


def report(conn,row):
    baseline=json.loads(row["baseline"])
    before={r["asset_id"].casefold():r for r in baseline}
    records=[dict(r) for r in conn.execute(
        """SELECT id,asset_id,name,kind,manufacturer,model,serial_number,mac_addresses,quantity,usage,condition,room,operator,recorded_at,resolved_at
           FROM observations WHERE campaign_id=? AND status='confirmed' ORDER BY recorded_at,id""",(row["id"],))]
    after={r["asset_id"].casefold():r for r in records}
    pending=conn.execute("SELECT COUNT(*) AS n FROM observations WHERE campaign_id=? AND status<>'confirmed'",(row["id"],)).fetchone()["n"]
    return {"expected":len(before),"found":len(before.keys() & after.keys()),"pending":pending,
            "missing":[before[k] for k in sorted(before.keys()-after.keys())],
            "unexpected":[after[k] for k in sorted(after.keys()-before.keys())],
            "quantity_mismatches":[{"asset_id":before[k]["asset_id"],"expected":before[k]["quantity"],"observed":after[k]["quantity"]}
                                   for k in sorted(before.keys()&after.keys()) if before[k]["quantity"]!=after[k]["quantity"]],
            "observations":records}


def register_campaigns(app,registry,sites):
    with registry.connect() as conn:
        registry.lock(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS campaigns (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, site_id TEXT NOT NULL,
            starts_on TEXT NOT NULL, ends_on TEXT NOT NULL, assignees TEXT NOT NULL,
            status TEXT NOT NULL, baseline TEXT NOT NULL, snapshot TEXT NOT NULL,
            created_at TEXT NOT NULL, closed_at TEXT NOT NULL, closed_by TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS observation_campaign ON observations(campaign_id)")
    def manager():
        return not g.get("identity") or allowed(g.identity,{"auditor"})
    def operator():
        return g.identity["id"] if g.get("identity") else "local-demo"

    @app.get("/campaigns")
    def page():
        if not manager(): abort(403)
        session.setdefault("csrf",secrets.token_hex(32))
        return render_template("campaigns.html",csrf=session["csrf"],sites=sites.values())

    @app.get("/api/campaigns")
    def listing():
        with registry.connect() as conn:
            rows=conn.execute("SELECT id,name,site_id,starts_on,ends_on,assignees,status,closed_at FROM campaigns ORDER BY created_at DESC")
            out=[]
            for row in rows:
                r=dict(row)
                people=json.loads(r.pop("assignees"))
                if not manager() and (r["status"]!="open" or not r["starts_on"]<=today()<=r["ends_on"] or (people and operator() not in people)):
                    continue
                out.append(r)
            return jsonify(out)

    @app.post("/api/campaigns")
    def create():
        if not manager(): abort(403)
        data=request.get_json()
        if not isinstance(data,dict): raise InputError("Expected campaign details")
        name,site=data.get("name"),data.get("site_id")
        if not isinstance(name,str) or not name.strip() or len(name)>250 or not isinstance(site,str) or site not in sites:
            raise InputError("Select name and branch")
        try:
            start,end=(date.fromisoformat(data[k]).isoformat() for k in ("starts_on","ends_on"))
        except (KeyError,ValueError,TypeError):
            raise InputError("Specify valid start and end dates")
        if start>end: raise InputError("Start must precede end")
        people=data.get("assignees",[])
        if not isinstance(people,list) or len(people)>1000 or any(not isinstance(p,str) or not p or len(p)>250 for p in people):
            raise InputError("Invalid assignees")
        key=secrets.token_hex(16)
        with registry.connect() as conn:
            registry.lock(conn)
            # Legacy records lack site IDs. Include an exact branch name or its room suffix.
            baseline=[dict(r) for r in conn.execute("SELECT * FROM assets ORDER BY asset_id")
                      if r["site_id"]==site or (not r["site_id"] and (r["location"]==sites[site]["name"] or r["location"].startswith(sites[site]["name"]+" / ")))]
            conn.execute("INSERT INTO campaigns VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                         (key,name.strip(),site,start,end,json.dumps(sorted(set(people))),"open",json.dumps(baseline),"",now(),"",""))
        return jsonify(id=key,status="open"),201

    @app.get("/api/campaigns/<key>")
    def details(key):
        if not manager(): abort(403)
        with registry.connect() as conn:
            row=conn.execute("SELECT * FROM campaigns WHERE id=?",(key,)).fetchone()
            if not row: abort(404)
            return jsonify(id=key,name=row["name"],status=row["status"],report=json.loads(row["snapshot"]) if row["status"]=="closed" else report(conn,row))

    @app.get("/api/campaigns/<key>/export.xlsx")
    def export(key):
        if not manager(): abort(403)
        with registry.connect() as conn:
            row=conn.execute("SELECT * FROM campaigns WHERE id=?",(key,)).fetchone()
            if not row: abort(404)
            if row["status"]!="closed":
                return jsonify(error="Close the campaign to export its frozen report"),409
            data=json.loads(row["snapshot"])
            title=row["name"]
        from openpyxl import Workbook
        wb=Workbook()
        sheet=wb.active
        sheet.title="Summary"
        def add_row(ws,values):
            ws.append([str(v) if v is not None else "" for v in values])
            for cell in ws[ws.max_row]:
                cell.data_type="s"  # Never interpret recorded values as Excel formulas.
        for pair in (("Campaign",title),("Expected",data["expected"]),("Found",data["found"]),
                     ("Pending",data["pending"]),("Closed at",data["closed_at"]),("Closed by",data["closed_by"])):
            add_row(sheet,pair)
        base=("asset_id","name","kind","manufacturer","model","serial_number","mac_addresses","quantity","usage","condition")
        for label,field,columns in (
            ("Missing","missing",base),("Unexpected","unexpected",base+("room","operator","recorded_at")),
            ("Quantity mismatches","quantity_mismatches",("asset_id","expected","observed")),
            ("Observations","observations",base+("room","operator","recorded_at","resolved_at"))):
            ws=wb.create_sheet(label)
            add_row(ws,columns)
            for record in data[field]:
                add_row(ws,[record.get(c,"") for c in columns])
            ws.freeze_panes="A2"
            ws.auto_filter.ref=ws.dimensions
        stream=io.BytesIO()
        wb.save(stream)
        stream.seek(0)
        return send_file(stream,as_attachment=True,download_name=f"campaign-{key}.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         max_age=0)

    @app.post("/api/campaigns/<key>/close")
    def close(key):
        if not manager(): abort(403)
        with registry.connect() as conn:
            registry.lock(conn)
            row=conn.execute("SELECT * FROM campaigns WHERE id=?",(key,)).fetchone()
            if not row: abort(404)
            if row["status"]!="open": return jsonify(error="Campaign already closed"),409
            result=report(conn,row)
            if result["pending"]: return jsonify(error="Resolve pending observations before closing"),409
            result.update(closed_at=now(),closed_by=operator())
            conn.execute("UPDATE campaigns SET status='closed',snapshot=?,closed_at=?,closed_by=? WHERE id=?",
                         (json.dumps(result),result["closed_at"],result["closed_by"],key))
        return jsonify(status="closed",report=result)
