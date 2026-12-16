# Bounded customer financial event page

Owner: `customer.financial_position`. The customer billing tab reads a typed
`CustomerFinancialPageQuery` and receives scalar rows, currency totals, a
`ListQuery`, and `PageMeta`. No payment, invoice, or ledger ORM documents cross
this boundary. The existing full reader remains available for explicit history
exports and acts as the regression oracle; the tab no longer invokes it.

## Authoritative inputs and rebuild

`customer_financial_ledger._native_financial_queries` supplies the exact existing
native cohorts to both readers. It retains settlement-net payment credits,
refund-once behavior, collectible invoices, cross-account allocations, exact
paid prepaid consumption, write-offs, credit notes, eligible adjustments, and
reviewed opening positions. The SQL prepaid opening correction is shared with
the existing aggregate owner. Archived mirror rows remain excluded.

The page performs two database reads: a grouped scalar count/credit/debit query
and an ordered scalar page query. Currency-specific running balances are SQL
windows over the complete eligible history before the outer LIMIT/OFFSET.
A page is ten rows, ordered by event time and canonical event ID. Currency
normalization follows the existing display contract, after applying the
original exact-currency opening boundary. Source facts recorded late continue
to cross that boundary even if economically backdated.

Counts and running balances necessarily inspect eligible source evidence in the
database. The bounded contract controls transferred/hydrated rows; it does not
promise constant query cost for arbitrarily long histories. No persistent cache,
new financial writer, or stored balance is introduced. Every read rebuilds from
committed canonical inputs. Drift is a difference from the full reader; repair
belongs to the canonical financial source owner, never a UI balance adjustment.

## UI contract and validation

The tab preserves its full currency totals, credit/debit counts, links and
running balances, using Sub's list shell and Starter's picker. HTMX navigation
updates only the ledger panel and preserves the ten-row display behavior.

Added regression comparisons exercise settlements, refunds, legacy fallback,
reviewed openings, late evidence, paid prepaid consumption and direct-renewal
precedence. Additional cases cover mixed currencies, a 45-event history, and
exactly two database reads. The same scenarios are collected in a PostgreSQL
integration module, which requires the real migration chain. Architecture guards
confirm the tab has no full-history reader and uses the shared table shell.

Ruff, focused mypy and the architecture guards pass. All 13 scenarios pass
against the migrated PostgreSQL schema. Authenticated browser acceptance
remains pending. See [the validation record](../TABLE_GAP_VALIDATION.md).
