# NCC filing profile administration

## Page contract

The compliance team uses the mapping editor at
/admin/reports/ncc-complaints/mappings to decide whether a version can be
published. It lists uploaded and published versions, the effective week, the
dictionary and template digests, and draft revision. The editor requires both
report-read and NCC mapping-write permissions. The migration registers
reports:ncc:mapping:write as assignable without granting it to existing report
exporters. An RBAC administrator assigns it to the appropriate operators.

Import the supplied XLSX pair to create a draft. The workbook reader consumes the
named data sheets and their literal cell values. It ignores formulas and rejects
macros, external links, missing required lookups and conflicting issue IDs or
geography. It retains the original uploads and their SHA-256 digests. The
validated template owns the CSV headers and issue label spellings. The dictionary
provides requirements, descriptions, category linkage and SLA references. The
NCC report SLA setting owns the resolution result; workbook SLA references
remain source evidence and do not replace the selected report rule.
operator selects the confirmed timestamp convention in the draft after reading
the source discrepancy. An unsupported data field requires a code change to
register a source and validation behavior.

The operator maps an exact Selfcare ticket type or an agent-confirmed ticket NCC
code to the imported issue catalog. The version also maps the original channel,
using the linked Inbox conversation when the ticket came from Inbox. Existing
agent-confirmed classifications can be used directly in the recorded-code mode.
Unrecognized inputs are blank and block filing. Internally assigned tickets do
not become NCC escalations. The operator verifies the consumer's language and
complaint level for each case in preview. Second Level requires an NCC reference. When confirmed on the case, a valid
ISP device ID can supply the dictionary’s MSISDN field.
Resolved tickets require a genuine resolution note. The operator can verify that
note in preview when it was not captured as explicit resolution metadata.

Each preview reads the current Infrastructure flags from Ticket Settings. A
flagged type is outside the NCC complaint population even when its ticket links
to a customer. Settings changes take effect the next time the report runs.
A failed settings lookup or invalid stored configuration stops report generation.
The weekly preview lists ticket ID, input issue and intake channel, validation
status, and field-level errors. Each row expands to show the exact filing values.
The screen defaults to 20 rows per page with previous and next navigation. The
full week is validated even when only one page is displayed. The selected week
starts Monday in Africa/Lagos, with Sunday included. Displayed filing
timestamps use Lagos wall time with the selected date format. The Accepted CSV
option follows the accepted week 49 sample: slash-separated day/month/year and
24-hour time with an unpadded hour, two-digit minutes, and no seconds. For
example, 23/11/2026 7:33. The option applies to creation, resolution, and
user-note timestamps. Chronology validation uses the original timestamp precision.
Missing or invalid required fields prevent publication. No N/A exceptions are currently approved or available.
The same strict validation gates an active profile's manual filing and scheduled
delivery. Format conflicts and empty reports require operator action. Customer
information is visible only to authorized report operators. Browser and mobile
use the same forms and progressively disclosed rows.

## Ownership and migration

The NCC report SLA editor is reached through Settings Hub at
`/admin/system/settings-hub/ncc-sla`, with a link from filing mappings.
Categories select the ticket due date or custom whole hours from ticket
creation. Each subcategory independently inherits its category, uses the ticket
due date, or uses its own custom hours. Defaults use ticket due dates at the
category level and inherit at the subcategory level. The mapped NCC code links
the rule to a complaint, without an edit on each ticket. A missing ticket due
date gives a blank result when that deadline source is selected. The page,
manual CSV, regulatory pack, and scheduled weekly CSV read the same rule for
new projections. Queued weekly artifacts retain their original bytes.
The regulatory pack selects the published mapping effective in each complaint's
week, so a pack spanning several weeks uses each week's mapped NCC issue before
looking up its category or subcategory SLA rule.

The feature lives in the Selfcare host lineage. It opens sessions through
Selfcare's owner-command session adapter. The native business owner keeps
the transaction boundary required by the product's typed registry. Both new
tables carry the operator tenant, use tenant-scoped keys, and enforce the shared
Starter tenant policy with FORCE RLS. Case review keys use the native support
ticket UUID. The printable NCC ticket reference is filing data.

The filing profile owner controls import, revision-checked editing, ticket
verification and the atomic publication transaction. The publication lock
serializes effective-week decisions. The owner recomputes the full reviewed
preview, checks its digest, and stores the reviewer, revision, effective
week, preview week, and digest before emitting the durable change event.
The audit row excludes workbook bytes and note contents. Per-ticket
verifications have their own audited record so new complaints can be
reviewed under an existing published profile. A verified case can supply an issue
or intake value when a broad mapping cannot faithfully classify it.

Published profiles are immutable. Importing a new workbook pair carries
forward issue and intake mappings whose targets still exist. The effective
Monday must be at or after the completed week used for preview and later than
the latest published effective Monday. Existing scheduled artifacts retain the
exact bytes and recorded profile ID. Manual previews are recomputed against
current native facts and the profile selected for that week. The drift signal
is a changed preview digest or a row validation error. The filing profile owner
rebuilds reports deterministically from current inputs and a selected profile.
Compliance repairs captured inputs, verifies case facts, or imports a replacement
draft for a later effective week.

The Alembic migration expands the schema, stores no initial authority, and keeps
the existing filing projection for weeks before the first effective Monday.
Verify on a migrated PostgreSQL development database using the supplied NCC
workbooks before first publication. Grant the permission through RBAC. Use a
completed week with real filing facts to validate the new profile. Publication
does not submit a file to CAB. CAB acceptance is tracked outside this workflow.
