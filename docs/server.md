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
searches exactly that identity and maps directly assigned group DNs. The
returned sAMAccountName and userPrincipalName must both match the submitted
account and configured UPN domain. An optional integer `port` allows a
nonstandard LDAPS endpoint; it never enables cleartext LDAP. No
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

### Quick synthetic HTTPS lab

On a Linux host or a supported Docker Desktop environment, first verify that
the active Docker context belongs to your authorized test host. The helper
creates a fresh copy under ignored `private/https-lab`, two fictional branches,
a local demo account and three independent random secrets. It does not import
existing configuration, credentials, data or models. In Windows, explicitly
restrict the lab directory with NTFS permissions; POSIX permissions alone
do not protect files on every host filesystem.

From the repository root:

```sh
python -m pip install ".[web]"
python scripts/https_inventory_lab.py prepare
python scripts/https_inventory_lab.py up
python scripts/https_inventory_lab.py cert
```

The default binds only to loopback on port 18443. Enter a new test-only
password at the interactive prompt. Set lab DNS (or a local hosts entry) so
`inventory.test` resolves to the lab host, and trust only the generated public
root certificate (`private/https-lab/root.crt`) on authorized test devices.
Compare its fingerprint through a trusted channel before installation.
Open `https://inventory.test:18443/capture?lang=ru` and sign in as
`demo-admin`. If certificate export runs before Caddy has initialized its CA,
retry after the proxy is ready.

For a home phone or tablet, use the actual approved private IPv4 as both
hostname and bind address, for example (fictional address):

```sh
python scripts/https_inventory_lab.py prepare --host 192.168.1.20 --bind 192.168.1.20
```

This avoids custom DNS: open `https://192.168.1.20:18443/capture?lang=ru`
after starting the lab and installing its verified public CA on the test
device. Do not change VPN, router port forwarding or public firewall rules.
If the private IP changes, the certificate and binding must be updated in a
separate test instance; keep unsynced or unbacked-up data intact.
For a .test DNS deployment, the following alternative applies.

For tablet testing, choose the actual approved private host IPv4 at **first**
preparation, e.g. `prepare --bind 192.168.56.10` (fictional example).
Resolve the same .test DNS name to that address on the tablet, and firewall
the HTTPS port to the test devices. Do not bind to all interfaces or publish to
the internet. The helper rejects public and wildcard bind addresses; it
does not configure DNS, firewall or tablet certificate trust for you.

```sh
python scripts/https_inventory_lab.py down
```

Stops only the generated Compose project; database/CA volumes are preserved.
The helper refuses to overwrite an existing lab; rerun `up` for the same
snapshot. For code updates or a fresh configuration, use a separately
prepared lab rather than discarding unsynced or unbacked-up evidence.
Default recognition is local bilingual OCR; detector weights are optional
and not included. Live AD is configured separately in the AD/LDAPS section above.

### Manual deployment configuration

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

The proxy defaults to listening on loopback only, port 443. For an isolated
lab, set `INVENTORY_HTTPS_PORT` to another host port if required. Set `INVENTORY_BIND` to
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

### Disposable HTTPS deployment smoke

On a Linux host with Docker Compose and curl, run:

```sh
python -m pip install ".[web]"
python scripts/check_compose_lab.py
```

This uses a temporary copy of the deployment, synthetic local credentials, a
randomly named Compose project and test-only database/evidence, bound to
127.0.0.1:18443 (override with `--port` if needed). It checks a TLS connection
using the project's temporary Caddy CA, secure cookies, authentication, an IT
label-only capture in PostgreSQL, original photo retrieval, XLSX and logout.
It also creates a PostgreSQL custom-format backup, restores it into a new
database in the same disposable stack (without replacing the source), and
compares complete registry/observation rows and original photo bytes as the
restricted application role. This is a database round-trip, not a full disaster
recovery rehearsal: test configuration, secrets, TLS material, retention and
recovery onto a separate host before a real deployment.
The script cleans up only its own disposable project volumes. It never uses a
real AD, existing private configuration or corporate database. Do not copy
the test CA or secrets into a real deployment.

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


### Disposable Samba AD integration gate

The CI job `samba-ad` provisions a fresh synthetic Samba Active Directory
domain controller in a disposable Docker container, with no external network,
published ports, host mounts or persistent storage. The test image installs
Samba from Ubuntu packages; the runtime container starts with only loopback networking.
The disposable container adds a dummy interface without a peer or gateway for
Samba address discovery. SYS_ADMIN is used for SYSVOL security attributes and
NET_ADMIN only for this internal dummy interface. Do not run it on a production host.
The test refuses to provision outside an explicitly isolated Docker container.

```sh
docker build -f deploy/Dockerfile.samba-lab -t s1ark-samba-lab .
docker run --rm --network none --cap-add SYS_ADMIN --cap-add NET_ADMIN --hostname dc.inventory.test -e S1ARK_ISOLATED_SAMBA=1 s1ark-samba-lab
```

All credentials are randomly generated for the single run; do not use
workplace credentials. The test exercises the real LDAPS client, direct
and multi-group role mapping, disabled/unassigned accounts, invalid passwords,
certificate trust and hostname rejection, application sign-in, capture
attribution, per-operator evidence boundaries, read-only viewer permissions
and logout. It never uses an existing domain.

This is an AD-compatible integration fixture, **not Microsoft AD acceptance**.
The live Windows Server AD and physical tablet checks remain required before
the organization-specific pilot. See the [Samba administration manual](https://www.samba.org/samba/docs/current/man-html/samba-tool.8.html)
and [TLS parameters](https://www.samba.org/samba/docs/current/man-html/smb.conf.5).

### Isolated AD acceptance (0.14)

The automated wire test uses a loopback TLS listener with temporary synthetic
certificates and a minimal LDAP protocol fixture. It exercises the real
ldap3 client (no mocked bind/search), including wrong password, missing role,
duplicate and mismatched entries, untrusted certificate and wrong hostname.
It is not a real Active Directory server and cannot prove AD compatibility.

On an explicitly authorized isolated AD test domain, create synthetic accounts
with direct membership in the configured groups. Install the trusted CA and
private auth configuration, then run each role independently:

```sh
python scripts/check_ad_lab.py --auth-config private/config/auth.json --confirm-isolated-lab --expect-role collector
python scripts/check_ad_lab.py --auth-config private/config/auth.json --confirm-isolated-lab --expect-role viewer
python scripts/check_ad_lab.py --auth-config private/config/auth.json --confirm-isolated-lab --expect-role auditor
python scripts/check_ad_lab.py --auth-config private/config/auth.json --confirm-isolated-lab --expect-role admin
python scripts/check_ad_lab.py --auth-config private/config/auth.json --confirm-isolated-lab --expect-denied
```

The check prompts interactively and prints only pass/fail, never passwords,
account names, hosts or group names. It performs only bind/search/unbind, no
directory writes. A denied check alone is not proof of correct access policy:
first verify positive sign-in and use valid credentials for an unassigned
synthetic user (do not deliberately trigger lockout policies). Confirm the web
role boundaries, certificate hostname/trust, actual tablet camera/GPS and
backup/restore separately. Record only sanitized outcomes in issue #4.
