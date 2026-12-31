# SysAdmin Toolkit

Offline, review-first tools for IT administrators managing Windows endpoints,
Active Directory and mixed device inventories. No credentials, network scan,
directory connection, or runtime dependencies.

[Русская документация](docs/README.ru.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## What works in v0.1.0

- **AD OU planner:** map a computer naming convention to site and role OUs;
  export move candidates, existing placements and exceptions for human review.
- **Inventory diff:** compare two CSV snapshots by stable asset ID; detect
  additions, missing entries, changes of location, address, name or device type.
- JSON output for automation; spreadsheet-friendly CSV for AD plans.

This is an offline planner, not an AD management console. It does not apply
moves, check OU existence, resolve LDAP distinguished names, deploy agents,
detect printers over the network, or save user passwords.

## Quick start

Python 3.10+; run from the repository root (no installation required).

```sh
python -m sysadmin_toolkit ad-plan --computers examples/computers.csv --policy examples/policy.json
python -m sysadmin_toolkit ad-plan --computers examples/computers.csv --policy examples/policy.json --format csv --output plan.csv
python -m sysadmin_toolkit inventory-diff --before examples/inventory-before.csv --after examples/inventory-after.csv
python -m unittest discover -s tests -v
```

The samples use fictional names and documentation-only IPs.

The first command produces one keep, one move candidate, and three review
records. Inventory diff reports one added device, one missing device and one
changed printer. A missing record does not prove a device was decommissioned.

## Input format

AD CSV: `name,current_ou` (current parent distinguished name, not full computer DN).
Quote values containing commas. Policy JSON defines a trusted local regular
expression with named captures `site` and `role`, and maps uppercase codes to
site paths and role OU prefixes. Desired OU is the role prefix plus site path.
Windows-style names are limited to 15 ASCII letters, digits or hyphens.
DN comparison is case-insensitive text matching, not full LDAP normalization.
Check candidates and linked GPOs in a lab before taking action independently.

Inventory CSV: `asset_id,kind,name,location,address`. Keep asset IDs stable;
case-insensitive duplicate or blank IDs are errors rather than silently merged.
Addresses are opaque inventory strings (not validated or probed). CSV is UTF-8
or UTF-8 BOM; extra columns are ignored by reports. Results use deterministic
ordering. Use JSON for lossless report values. CSV export prefixes potential
spreadsheet formulas with an apostrophe.

`--output` creates a new file only. Exit 0 means the report was generated,
not that the input had no review findings. Exit 1 means invalid input or I/O
failure; argument errors exit 2. Treat policies as trusted local configuration.

## Collecting data

See [Windows export examples](docs/windows-export.md) for read-only collection.
No real organization data should be committed to this repository.

## Development

Run the tests above. CI is configured for Windows and Linux with Python 3.10,
3.12 and 3.13; actual CI runs begin after hosting. Optional local installation:
`python -m pip install .`. License: MIT.

Roadmap: validated AD lab integration, thin-client setup profiles without
credentials, and deployment planning for remote-management agents.
