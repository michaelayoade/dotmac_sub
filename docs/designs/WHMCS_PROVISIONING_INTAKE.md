# WHMCS provisioning intake and Cloud Sales queue

## Observations and routing

Enable one **WHMCS Hosting Provisioning** integration installation and its
`sales.whmcs_provisioning.receive.v1` inbound capability for each trusted WHMCS
instance. Configure the binding's `webhook_signing_secret` through the existing
secret manager. The WHMCS sender must translate `AfterModuleCreate` and
`AfterModuleCreateFailed` into the body below. A sender must keep the same event
ID and payload on retries. It may send a different ID for a subsequent
provisioning attempt. Never forward raw WHMCS hook parameters.

`POST /api/v1/webhooks/whmcs/provisioning/{binding_id}` accepts up to 4096 bytes
of JSON. Send `X-Dotmac-Delivery` with the source event ID and
`X-Dotmac-Signature` with `sha256=` followed by the hex HMAC-SHA256 of the UTF-8
delivery ID, a literal period, and the exact body bytes, concatenated in that
order. Use a separate signing secret per installation. Only successful and
failed provisioning events are in scope.

```json
{
  "client_id": 412,
  "service_id": 831,
  "product_id": 36,
  "outcome": "failed",
  "occurred_at": "2026-12-14T09:30:00Z"
}
```

`sales.whmcs_provisioning` coordinates authenticated admission. The
`integration.inbox` owner stores the normalized observation, source identity
and digest. An exact replay returns the original receipt. A changed event with
the same ID retains the original receipt, quarantines the installation, and
returns 409. The endpoint stages no downstream campaign or sales actions.
WHMCS and its server module retain provisioning authority.

## Queue page contract

Sales → Cloud Provisioning is a read-only staff view under the existing Sales
read permission. Its shared work queue lets Cloud Support identify services
requiring investigation. The row identifies an installation-scoped WHMCS
service, showing the service, client and product IDs, the observed outcome,
time, and next step. Source installation, receipt ID, and received timestamp
are available in row details. These are internal operational records.

The view reads committed provisioning evidence on each request. It shows one
row per installation and service. Any successful creation supersedes failed
creation attempts, including late delivery of an older failure. Before a
success, the newest failure is displayed. Sort by event time with receipt ID
as a deterministic tie-breaker. Filter after resolving the outcome, then
paginate 50 rows at a time. An empty page means no matching receipts were
recorded. The next refresh incorporates newly committed events. Corrections
must come from the source as new evidence and the view is rebuilt by
re-querying the inbox. There is no separately stored projection to reconcile.

Display the same table on desktop and mobile with horizontal table scrolling
and inline receipt details. No queue mutations, exports, DNS changes, or
manual provisioning actions are offered by this page. Use the existing
authorization response for unauthorized users and the standard admin error
handling for failed reads. Receipt identities and conflicts are recorded by
the integration inbox. The Cloud Support label identifies the responsible
team for investigation.
