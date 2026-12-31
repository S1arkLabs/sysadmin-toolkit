# Authenticated server deployment candidate

This development version adds local accounts, LDAPS sign-in, role checks,
server-side revocable sessions and optional PostgreSQL. SQLite remains the
default loopback demo. Network mode additionally requires HTTPS and a private
reverse proxy. The Docker Compose configuration is a deployment candidate;
validate it in a lab before using business records.

## Local authenticated lab

Install dependencies:

```sh
python -m pip install ".[web,auth,postgres,detection]"
python scripts/hash_inventory_password.py
```

Generate each user's password hash with the interactive script. Store your
configuration in `private/auth.json`; **never commit real passwords, hashes,
CA material, hostnames or account records**.

```json
{
  "local_users": {
    "demo-admin": {
      "display_name": "Demo administrator",
      "password_hash": "REPLACE_WITH_GENERATED_HASH",
      "roles": ["admin"]
    }
  }
}
```

Run on the local host:

```sh
python -m sysadmin_toolkit web --auth-config private/auth.json --sites examples/sites.json
```

For PostgreSQL, create a dedicated UTF-8 database and restricted owner role,
set `SYSADMIN_DATABASE_URL` using an environment variable or secret manager
(not a command-line argument), and add `--postgres`. This creates tables in
that database; it does not migrate existing SQLite data. Back up the database
and restore in a separate lab before migration. Evidence is stored as BYTEA
in PostgreSQL for a transactional first implementation; plan storage growth and
retention. Object storage may be introduced separately.

## AD/LDAPS configuration

Add the following to the JSON object (fictional names shown). Set the CA file
to the trusted issuer of the domain controller certificate, never disable
certificate checks. Install the optional auth dependency.

```json
"ldap": {
  "host": "dc.inventory.example.test",
  "domain": "inventory.example.test",
  "base_dn": "DC=inventory,DC=example,DC=test",
  "ca_file": "lab-ca.pem",
  "groups": {
    "CN=Inventory-Users,OU=Groups,DC=inventory,DC=example,DC=test": ["collector"],
    "CN=Inventory-Viewers,OU=Groups,DC=inventory,DC=example,DC=test": ["viewer"],
    "CN=Inventory-Auditors,OU=Groups,DC=inventory,DC=example,DC=test": ["auditor"],
    "CN=Inventory-Admins,OU=Groups,DC=inventory,DC=example,DC=test": ["admin"]
  }
}
```

User enters the short sAMAccountName and password. The adapter binds as the
user over TCP 636 with certificate and host validation, no referrals, then
searches exactly that identity and maps directly assigned group DNs. No
password is stored. Nested or primary group membership is not supported
in this first adapter. Users outside the configured groups are denied.
Sessions expire after eight hours; changes to AD membership are applied
at next login. For emergency revocation, invalidate the server sessions
and rotate the persistent session secret. Keep the CA, accounts and
configuration private. Live AD login remains a lab acceptance test.

| Role | Permissions |
|---|---|
| collector | Capture, confirm and view own observations/evidence |
| viewer | Read global registry and observation history, export |
| auditor | Collector and viewer capabilities plus edits |
| admin | All supported functions |

Account and site configuration is currently managed via JSON, not an admin
UI. Roles are server-enforced; client visibility is not the security boundary.
Collector resurvey requires explicit confirmation, and creates an observation
record even when the asset already exists.

## HTTPS Compose lab

Use a supported Docker Compose environment without rebooting a host
unexpectedly. From the repository root, create a private directory structure:

- `private/config/auth.json` (local and/or AD accounts as above)
- `private/config/sites.json` (copy the fictional example for testing)
- `private/config/lab-ca.pem` when testing AD
- `private/models/yolox_tiny.onnx` (optional official verified model)
- `private/secrets/postgres-admin.txt`, `inventory-db.txt`, `session.txt`
  (three independently generated strong random secrets, not example strings).

Ensure the app UID 10001 can read its bind-mounted config and secret files;
restrict the parent directory and grant only necessary read access. Do not
put real credentials in the Compose file. The database initialization creates
a restricted application role distinct from the database administrator.
Never reuse the administrator password for the app. Secret changes on an
existing volume require explicit password rotation inside PostgreSQL.

Set `INVENTORY_HOST` to a lab DNS name resolving to the host, then run:

```sh
docker compose -f deploy/compose.yaml config
docker compose -f deploy/compose.yaml up --build -d
```

The proxy defaults to listening on loopback only. Set `INVENTORY_BIND` to
the explicitly approved private host IPv4 address for tablet testing.
Do not publish the WSGI or database ports, expose them through tunnels,
or publish the app on the internet. Firewall HTTPS to authorized lab devices.
Only the reverse proxy is allowed to supply forwarding headers; do not attach
untrusted containers to the proxy or database network. The proxy network
allows outbound LDAPS to the designated test DC; restrict egress at the host
or network firewall. The app requires HTTPS, authenticated roles, a persistent
secret, and an exact configured Host. Caddy issues a private CA certificate
and an administrator must securely install the trusted lab root on the
authorized test tablets. Treat the Caddy data volume as sensitive because
it contains the private CA key. A trusted existing internal TLS certificate
can replace Caddy's private CA in a managed deployment.

Before pilot use, verify actual tablet camera/GPS, real LDAPS certificate
validation and groups, backup/restore, audit and data retention, concurrent
users, and firewall rules. A production setup requires operational and
security review, not just passing unit tests.

## Tests

`tests/test_auth.py` tests roles, local passwords, throttling, session
revocation, evidence boundaries, and a mocked LDAPS adapter. PostgreSQL tests
require a disposable UTF-8 database:

```sh
# Set SYSADMIN_TEST_POSTGRES_DSN to an empty disposable test database first.
python -m unittest discover -s tests -p test_postgres.py -v
```

Never use a workplace database for these tests; test records are retained
in the disposable database. GitHub CI uses a dedicated PostgreSQL service.

### Upgrade to the pilot outbox
Back up the registry/database and evidence before upgrading. Startup adds
`client_key` and `client_fingerprint` to observations and a partial unique
index on operator and non-empty key, preserving legacy observations. Test the
migration on a disposable copy before production. Existing records keep empty
keys. Do not clear managed browser storage until outstanding captures are synced.


### Shared tablet and offline navigation (0.13)
The public service-worker script is scoped to the capture path and only supplies
a generic offline navigation response when the network fails. It never caches
an authenticated page, access token, directory or photo. Keep authentication
and operator/session isolation on the server. API calls from the capture page
carry an expected operator hint; if it differs from the server session, requests
are rejected rather than reading or writing under the new account. This is
defense in depth, not a substitute for authorization.
