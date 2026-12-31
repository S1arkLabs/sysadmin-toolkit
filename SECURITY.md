# Security

The toolkit processes local files and makes no network requests. Optional vision
invokes the locally installed Tesseract binary; keep the engine up to date,
and only process authorized images. Raw OCR reports may contain confidential data. Treat policies as
trusted local input. Reports may contain sensitive infrastructure details; keep
them outside version control and use appropriate permissions. Do not share real
inventory in issues. CSV report output applies basic formula escaping; JSON is
preferred for machine processing.

Before public launch, configure GitHub private vulnerability reporting.
Until that channel exists, do not post exploit details or sensitive data publicly;
contact the maintainer privately through an agreed channel.

The optional web dashboard is loopback-only and single-user, without authentication.
Do not expose it on a LAN or via a public tunnel. It has host and CSRF checks,
size limits and security headers, but is not a hardened multi-user service.
The SQLite registry is private; keep backups outside version control.

The development mobile capture route stores original photos (including
potential EXIF metadata) in the private SQLite database. It is not an
authenticated employee workflow; the fixed local-demo operator is not proof of
identity. Do not deploy on a company network before production authentication,
authorization, HTTPS, protected storage, retention policy and security testing.

The authenticated server candidate requires a private HTTPS reverse proxy and PostgreSQL. Do not expose WSGI or database ports directly. Review [server deployment](docs/server.md) and validate real AD, backup/restore, endpoint permissions, firewall and client trust in a lab before corporate use.
