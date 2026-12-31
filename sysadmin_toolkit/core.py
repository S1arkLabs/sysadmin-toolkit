"""Pure functions; no directory, network or system writes."""
import csv
import json
import re
from pathlib import Path


class InputError(ValueError):
    """Invalid or ambiguous input."""


def load_csv(path, required):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames or []
        if len(set(headers)) != len(headers) or not set(required) <= set(headers):
            raise InputError(f"{path}: missing required columns or duplicate headers: {', '.join(required)}")
        rows = []
        for number, row in enumerate(reader, 2):
            if None in row or any(v is None for v in row.values()):
                raise InputError(f"{path}: malformed CSV record {number}")
            rows.append({k: v.strip() for k, v in row.items()})
        return rows


def indexed(rows, key):
    result = {}
    for row in rows:
        identity = row[key].casefold()
        if not identity:
            raise InputError(f"Empty {key}")
        if identity in result:
            raise InputError(f"Duplicate {key}: {row[key]}")
        result[identity] = row
    return result


def load_policy(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        def unique(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise InputError(f"Duplicate policy key: {key}")
                obj[key] = value
            return obj
        policy = json.load(stream, object_pairs_hook=unique)
    if not isinstance(policy, dict):
        raise InputError("Policy must be an object")
    for key in ("hostname_pattern", "sites", "roles"):
        if key not in policy:
            raise InputError(f"Missing policy key: {key}")
    if not isinstance(policy["hostname_pattern"], str):
        raise InputError("hostname_pattern must be a string")
    try:
        pattern = re.compile(policy["hostname_pattern"], re.ASCII | re.IGNORECASE)
    except re.error as exc:
        raise InputError(f"Invalid hostname pattern: {exc}") from exc
    if not {"site", "role"} <= pattern.groupindex.keys():
        raise InputError("Pattern must have named groups site and role")
    for key in ("sites", "roles"):
        mapping = policy[key]
        if not isinstance(mapping, dict) or not mapping:
            raise InputError(f"{key} must be a non-empty object")
        if any(not isinstance(v, str) or not v.strip() or any(ord(c) < 32 for c in v)
               for v in mapping.values()):
            raise InputError(f"{key} values must be nonempty strings without control characters")
        if any(not re.fullmatch(r"[A-Z0-9_-]+", k) for k in mapping):
            raise InputError(f"{key} keys must be uppercase ASCII codes")
    return policy, pattern


def plan_ou(computers, policy, pattern):
    """Produce a review-only plan, never modify Active Directory."""
    output = []
    for _, row in sorted(indexed(computers, "name").items()):
        name, current = row["name"], row["current_ou"]
        target = ""
        match = pattern.fullmatch(name) if re.fullmatch(r"[A-Za-z0-9-]{1,15}", name) else None
        if not match:
            status, reason = "review", "invalid hostname"
        else:
            site = (match["site"] or "").upper()
            role = (match["role"] or "").upper()
            if site not in policy["sites"] or role not in policy["roles"]:
                status, reason = "review", "unknown site or role"
            else:
                target = f'{policy["roles"][role]},{policy["sites"][site]}'
                if not current:
                    status, reason = "review", "current OU missing"
                elif current.casefold() == target.casefold():
                    status, reason = "keep", "already at target"
                else:
                    status, reason = "move_candidate", "verify target OU and linked policies"
        output.append(dict(name=name, current_ou=current, target_ou=target, status=status, reason=reason))
    return output


INVENTORY_COLUMNS = ("asset_id", "kind", "name", "location", "address")


def inventory_diff(before, after):
    """Compare snapshots using case-insensitive stable asset IDs."""
    old, new = indexed(before, "asset_id"), indexed(after, "asset_id")
    changes = []
    for identity in sorted(old.keys() | new.keys()):
        previous, current = old.get(identity), new.get(identity)
        if previous is None:
            status, fields = "added", []
        elif current is None:
            status, fields = "missing", []
        else:
            fields = [k for k in INVENTORY_COLUMNS[1:] if previous[k] != current[k]]
            if not fields:
                continue
            status = "changed"
        changes.append(dict(asset_id=(current or previous)["asset_id"], status=status,
                            fields=fields,
                            before={k: previous[k] for k in INVENTORY_COLUMNS} if previous else None,
                            after={k: current[k] for k in INVENTORY_COLUMNS} if current else None))
    return changes
