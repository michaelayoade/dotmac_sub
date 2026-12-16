# Sub direct external-connector surface

Sub adopts the Governance-owned connector ratchet through schema 10 at
immutable canonical-main commit
`4f80bd164137d34ff41f1866d7e748f2e664dee3`.

The ratchet freezes measured legacy connector surface while providers move
behind Dotmac Integrator. It is transitional defence in depth, not runtime
isolation. The permanent boundary is Integrator-only connector packages and
provider secrets, default-deny product egress, provider ingress terminating at
Integrator, and versioned inbox/outbox contracts between independent apps.

Sub declares no measurement roots and copies no detector. The Governance
engine derives scope from Git-tracked Python, proves test-only reachability
centrally, and reports every untracked Python source as an error.

## Accepted baseline

Measured on 2026-08-16 against current `origin/dev` with the accepted schema-9
engine: 2,984 tracked Python sources measured, 1,796 proven test-only sources
excluded, zero untracked Python, 15 conserved findings, and no syntax errors.

Lowered 2026-09-27 by the CRM ticket-poller retirement: `connector_task`
18 → 17 (`app/tasks/crm_ticket_pull.py` deleted), `sync_checkpoint` 11 → 10
(`app/services/integration_sync.py` no longer holds the CRM watermark), and
the conserved finding for the deleted `tests/test_crm_ticket_pull.py` removed
(15 → 14).

Raised 2026-10-27 by the Integrator FreeRADIUS transport slice:
`outbound_transport` 44 → 45 for
`app/services/integrations/network_provision_client.py`. This is the ratchet
working in its intended direction, not new provider surface: the client
speaks only to the Dotmac Integrator's product provision port (the boundary
providers are moving behind), carries no provider credential of its own
beyond the Integrator-issued API key, and stays disarmed
(`NETWORK_PROVISION_ENABLED`, off) until the network-suite-v1 cutover flips
the RADIUS single writer. At that flip the incumbent direct RADIUS writers
retire and this count is expected to fall below 44 again.

| Category | Baseline |
| --- | ---: |
| `outbound_transport` | 45 |
| `webhook_surface` | 4 |
| `provider_credential` | 3 |
| `connector_task` | 17 |
| `sync_checkpoint` | 10 |
| `delivery_retry` | 7 |

### `outbound_transport` — 45 files

`app/services/ai/client.py`, `app/services/ai/voice_transcription.py`,
`app/services/bandwidth_metrics_adapter.py`, `app/services/core_router_metrics.py`,
`app/services/crm_client.py`, `app/services/dotmac_erp/client.py`,
`app/services/email.py`, `app/services/genieacs_client.py`,
`app/services/geocode_reconciler.py`, `app/services/geocoding.py`,
`app/services/infrastructure_health.py`,
`app/services/integrations/connectors/http_webhook.py`,
`app/services/integrations/connectors/meta_social_runtime.py`,
`app/services/integrations/connectors/nextcloud_talk.py`,
`app/services/integrations/connectors/payment_gateway.py`,
`app/services/integrations/connectors/whatsapp_runtime.py`,
`app/services/integrations/network_provision_client.py`,
`app/services/meta_oauth.py`, `app/services/meta_pages.py`,
`app/services/metrics_store.py`, `app/services/monitoring_metrics.py`,
`app/services/nas/_mikrotik.py`, `app/services/nas/provisioner.py`,
`app/services/network/metrics_adapters.py`,
`app/services/network/olt_polling_metrics.py`,
`app/services/network/olt_rest_client.py`, `app/services/nextcloud_talk.py`,
`app/services/nin_service.py`, `app/services/notification_adapter.py`,
`app/services/push.py`, `app/services/router_management/connection.py`,
`app/services/secrets.py`, `app/services/sms.py`,
`app/services/team_inbox_media.py`, `app/services/uisp.py`,
`app/services/web_integrations.py`, `app/services/web_network_monitoring.py`,
`app/services/web_system_export_tool.py`,
`app/services/zeptomail_delivery_transport.py`, `app/tasks/tr069.py`,
`app/team_inbox_smtp.py`, `scripts/network/bulk_tr069_rebind.py`,
`scripts/network/setup_genieacs.py`,
`scripts/one_off/send_important_account_batch.py`, and
`scripts/testing/smoke_links.py`.

### `webhook_surface` — 4 files

`app/api/crm_webhooks.py`, `app/main.py`,
`app/services/integrations/payment_capability.py`, and
`app/web/admin/integrations.py`.

### `provider_credential` — 3 files

`app/api/meta_inbox_webhooks.py`, `app/config.py`, and
`app/services/object_storage.py`.

### `connector_task` — 17 files

`app/services/web_integration_syncs.py`, `app/tasks/dotmac_erp_outbox.py`,
`app/tasks/forwarding_control_observations.py`, `app/tasks/gis.py`,
`app/tasks/infrastructure_polling.py`, `app/tasks/integration_delivery.py`,
`app/tasks/integrations.py`, `app/tasks/monitoring_cleanup.py`,
`app/tasks/profile_sync.py`, `app/tasks/radius.py`,
`app/tasks/radius_population.py`, `app/tasks/router_sync.py`,
`app/tasks/topology_lldp.py`, `app/tasks/topology_uisp.py`,
`app/tasks/tr069.py`, `app/web/admin/integrations.py`, and
`app/web/admin/system.py`.

### `sync_checkpoint` — 10 files

`app/models/erp_domain_sync.py`, `app/models/external.py`,
`app/models/field_material.py`, `app/models/integration_platform.py`,
`app/models/network_monitoring.py`, `app/models/quote_mirror.py`,
`app/schemas/external.py`, `app/services/external.py`,
`app/services/field/material_catalog.py`, and
`app/services/team_inbox_audit_reconstruction.py`.

### `delivery_retry` — 7 files

`app/services/ai/client.py`, `app/services/ai/voice_transcription.py`,
`app/services/meta_pages.py`, `app/services/router_management/connection.py`,
`app/services/web_integrations.py`, `app/tasks/tr069.py`, and
`app/web/admin/integrations.py`.

## Conserved findings

These are connector-shaped symbols removed by the central test-only
reachability proof. Recording them does not suppress anything or claim the
files are harmless; it prevents the subtraction from changing silently.

| Path | Symbol | Category | Fingerprint |
| --- | --- | --- | --- |
| `tests/services/topology/test_coverage_metrics.py` | `<module>` | `outbound_transport` | `51fa94be3406bf06f9ae28167b6ac0160b8567ff79d95b4e9a88dded6fdc2b2e` |
| `tests/test_ai_gateway.py` | `<module>` | `delivery_retry` | `8592de9de918a715812dd3b241f2f00930b30bc617bdf2674fdfc16abb797399` |
| `tests/test_ai_gateway.py` | `<module>` | `outbound_transport` | `8592de9de918a715812dd3b241f2f00930b30bc617bdf2674fdfc16abb797399` |
| `tests/test_crm_client_resilience.py` | `<module>` | `outbound_transport` | `974bab075ee7f50f5ca145ea60ed80a48b5ae9effd3ac222a0650b5b8db0af57` |
| `tests/test_email_services.py` | `test_send_email_auth_failure_logs` | `outbound_transport` | `d683e108d08534885850232a8391432cb4ac57e01aa93845a184b09f2c238c2a` |
| `tests/test_email_services.py` | `test_smtp_connection_auth_failure_logs` | `outbound_transport` | `d683e108d08534885850232a8391432cb4ac57e01aa93845a184b09f2c238c2a` |
| `tests/test_genieacs_services.py` | `<module>` | `outbound_transport` | `dca9111674449650e18c22334eb3c70c7e778b40894d79d9fb7d7be8c47bec6a` |
| `tests/test_integration_meta_social.py` | `test_typed_facade_returns_sanitized_outcome` | `outbound_transport` | `358e9784cd774b9cdd9e693c57365fc3842862f6cf7d8653bf3c4fcf53a13959` |
| `tests/test_meta_capi_fiber_leads.py` | `<module>` | `outbound_transport` | `8128bc3956ebaff578adbfe2de1fec12f415e084450036187409e8c86beaf8ed` |
| `tests/test_meta_oauth.py` | `test_provider_rejection_records_only_sanitized_evidence` | `outbound_transport` | `d081abb25b5f09a8dc4658709a0103d25b9d866728c1dc80594621e32fb3a582` |
| `tests/test_nextcloud_talk_credential_setup.py` | `<module>` | `outbound_transport` | `c31304ba674a0781dc6e33990d28f68e19dda55814387eb4f4ed5929c6c59346` |
| `tests/test_nextcloud_talk_staff_notifications.py` | `<module>` | `delivery_retry` | `e6a540dee1e6ddfb5448aef0a667aef1f3b7bf54e955fbcd9bd7ae86e2dbd315` |
| `tests/test_router_management_connection.py` | `test_execute_honors_tunable_overrides` | `delivery_retry` | `c887e359adc3583a9c7332c37a3fb951afdad207057a5e96fb02cd136463d31e` |
| `tests/test_team_inbox_meta_social_webhook.py` | `<module>` | `provider_credential` | `24ef8ff0b3d4670d3cc08efed8d4b43a85d4824b88e5f78d30bc08436e58cde0` |
| `tests/test_team_inbox_smtp_runtime.py` | `test_readiness_uses_smtp_noop` | `outbound_transport` | `93abe275aa5f06c2edbe1286e2e1918d61e9cc2a4888101c70134c7cc8bc08b9` |
| `tests/test_team_inbox_whatsapp_webhook.py` | `<module>` | `provider_credential` | `065610eb62693ff22caf0bca689fe3af7d9790efd43bf2566e83c923e86947c8` |

The 2026-09-05 review re-recorded `test_coverage_metrics.py` after its LLDP
wrapper assertions moved to the typed detached-poll contracts. The file remains
test-only, and its existing HTTP error fixture does not add a runtime transport.

The 2026-09-15 review re-recorded the email-service and SMTP-readiness tests
after they began preserving and verifying the stable probe identifier alongside
provider-rewritten Message-IDs. The affected symbols remain test-only and do
not add a runtime transport.

The 2026-09-28 review records `test_meta_capi_fiber_leads.py` because the
test-only module imports the existing Meta connector runtime and exercises its
mocked outbound request path. The runtime transport remains within the already
measured `meta_social_runtime.py` surface; this entry records the test-only
reachability subtraction and does not add or conceal a runtime connector.

## Review rule

A count rising fails. A count falling also fails until the profile and this
record are lowered in the same change. Every reduction must show deletion or a
cutover to a named connector distribution behind Dotmac Integrator.

The ratchet reaches its sunset only when all baselines and conserved findings
are zero and ADR 0011's runtime package, secret, egress, ingress, and contract
conditions hold simultaneously.

The Nextcloud Talk credential setup test module uses fake OpenBao HTTP responses
and a GET-only validation harness. It declares tests, offers no public runtime
definition, and no source outside the excluded set imports it. Its conserved
exclusion adds no runtime exclusion or production surface allowance.

## GenieACS pagination test review (2026-12-16)

The conserved `tests/test_genieacs_services.py` transport surface was reviewed
after adding preset pagination and provision-total tests. Both new cases patch
`httpx.Client` and supply mock responses; neither opens an outbound connection.
The module remains test-only. Its fingerprint is refreshed in the declaration
and ledger above, with connector category budgets and runtime boundaries unchanged.
