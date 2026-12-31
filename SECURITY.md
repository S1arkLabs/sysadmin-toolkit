# Security

The toolkit processes local files and makes no network requests. Treat policies as
trusted local input. Reports may contain sensitive infrastructure details; keep
them outside version control and use appropriate permissions. Do not share real
inventory in issues. CSV report output applies basic formula escaping; JSON is
preferred for machine processing.

Before public launch, configure GitHub private vulnerability reporting.
Until that channel exists, do not post exploit details or sensitive data publicly;
contact the maintainer privately through an agreed channel.
