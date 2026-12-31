# Windows export examples (lab verification pending)

Run locally with existing read permission. These optional PowerShell examples
have not been executed against Windows/AD during development of v0.1.0.
Keep the resulting data private; both commands create local files and fail
rather than overwrite an existing export.

## Active Directory

Requires RSAT ActiveDirectory module. Choose a search base within your
authorized scope. This uses the ADSI parent object to avoid naïve comma
splitting of escaped computer distinguished names.

```powershell
Import-Module ActiveDirectory
Get-ADComputer -Filter * -SearchBase "OU=Workstations,DC=example,DC=test" |
    ForEach-Object {
        $entry = [ADSI]("LDAP://" + $_.DistinguishedName)
        $parent = [ADSI]($entry.Parent)
        [PSCustomObject]@{
            name = $_.Name
            current_ou = [string]$parent.distinguishedName.Value
        }
    } | Export-Csv -LiteralPath ".\computers-export.csv" -NoTypeInformation -Encoding UTF8 -NoClobber
```

Replace the example DN. Inspect the exported parent DNs and record count before
using them. Do not copy real data into examples or public issues.

## Printer queues

Run on the authorized print server; this lists queues, not physical devices.

```powershell
Get-Printer | Select-Object Name, DriverName, PortName, Location |
    Export-Csv -LiteralPath ".\printer-queues.csv" -NoTypeInformation -Encoding UTF8 -NoClobber
```

Map each physical device manually to a stable asset ID and inventory columns.
Multiple queues may refer to one device, so queue names are not reliable IDs.
