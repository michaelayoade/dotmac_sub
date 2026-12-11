# Ticket resolution notes

`support.ticket_lifecycle` owns closure and its resolution evidence.

On a ticket detail page, choose Closed and Set. Enter what was found, what was
done and the outcome in the Resolution notes dialog, then select Save resolution
and close. Cancel leaves the ticket unchanged. Validation failures retain the
entered notes. The internal Resolution card shows recorded notes with the
canonical staff name and recording time; these are separate from customer replies.

For enrolled field work, use Customer confirmation, enter resolution notes and
review the existing completion evidence. Direct closure remains refused. A
customer or grace-period confirmation uses those pinned notes. Reopening or
disputing requires a new resolution; earlier notes remain visible and immutable.

Settings Hub exposes the registered Workflow settings
`support_resolution_notes_max_length` (default 4000 characters) and
`support_resolution_notes_help_text`. Both editors and owner validation consume
that policy. Notes require at least 50 characters after trimming surrounding
whitespace. The 50-character minimum is a fixed lifecycle invariant, with no
bypass toggle; the configurable maximum cannot be below 50. Short notes are
rejected before evidence or closure is saved, and refused text stays in the form.
Direct closure, customer-confirmation requests and workqueue completion use the
same typed policy. API clients closing a ticket must send `resolution_notes` and
act as a canonical staff principal. Bulk/automation transitions without staff-authored
notes are refused; open the detail page to record the outcome.

Radio registration and matching record automatic recovery observations in the
ticket's internal timeline. They leave the ticket open for staff review and
resolution notes. Repeated identical observations in the same cycle are
deduplicated. A recovered radio therefore no longer silently closes its review
ticket or blocks registration because staff notes are absent.

## Migration and acceptance

Migration `715_ticket_resolution_notes` expands the schema with the notes table,
ticket cycle and nullable request pin. Run it before deploying the new code.
No historical outcome is invented or backfilled. Previously closed tickets stay
closed. An old pending request without a note cannot confirm or auto-close;
staff should review the ticket and submit a fresh request with notes. Customer
dispute remains available through the existing valid capability.

The model-based squashed bootstrap defers the empty notes table, cycle and
request pin until715. This preserves migration678's frozen adoption contract;
deployed predecessors still receive the expansion only through715. The
bootstrap refuses populated support tables before removing the premature
metadata objects. Adoption-contract tests stop at678, rather than comparing a
later head schema to that historical shape.

Run PostgreSQL acceptance through the real Alembic chain, including both fresh
baseline and predecessor-to-head rehearsals, on a disposable development test
database. Verify direct closure, blank-note rollback, customer/grace confirmation,
dispute and reclosure, canonical staff attribution and SQL immutability with
`tests/integration/test_ticket_resolution_notes.py` and the existing support
completion acceptance tests. Check the dialog on desktop and mobile.

Notes are immutable in both the ORM and PostgreSQL. Downgrade refuses once any
notes exist to preserve evidence; use a reviewed forward fix. Never roll code
back to an implementation that permits new closures without evidence. A schema
expansion alone can remain in place while a code rollout is abandoned.
