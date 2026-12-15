# AI under the source-of-truth standard

Status: accepted, 2026-07-26. Supersedes the proposed design of 2026-07-16.

## What changed and why

The 2026-07-16 design named four owners: `ai.gateway` (transport),
`ai.personas` (resolver), `ai.insights` (canonical writer) and `ai.intake`
(policy gate). The persona idea did not survive contact with the standard,
and the implementation correctly refused it. This document ratifies what was
built and records the reasoning, so the map stops describing a system nobody
wrote.

**Personas are removed from the design.** A persona, as originally specified,
"builds bounded context from the owning domain's read models" — which means
the AI module queries domain models to assemble its own view. That is a
parallel derivation path sitting beside the projection the domain owner
already computes, and the standard forbids exactly that. CRM, which took the
idea literally, needed a `data_quality` scorer per persona precisely because
each re-derived its own context and then had to grade it.

Sub already owns its report projections. So the rule is inverted:

> **AI advises ON an owned projection. It never re-derives one.**

The caller — a surface that already owns and displays the projection — fetches
it and hands the dict to the engine. The engine issues no session query
against a domain model. The consequence is not merely tidier: the boundary in
`tests/architecture/test_ai_boundaries.py` holds **by construction rather than
by vigilance**, and the quality-scoring problem disappears, because a
projection the owner computed does not need grading by us.

## The ownership shape

AI advisor features are **advisory**. Customer-facing intake is the narrower
exception described below: it may classify a request and propose a destination
service team, but it never owns queueing or agent assignment. Four owners:

1. **`ai.gateway` — transport, not a decision system.** Talks to the LLM
   provider, resolves credentials through `secrets` (OpenBao) rather than
   settings rows, applies the sensitivity redaction described below, carries
   circuit-breaker and provider-health state, and records latency and token
   telemetry. The same species as a payment gateway or an SMS provider: an
   external system Sub calls. It holds no business rule and owns no domain
   state.
2. **`ai.generation` — the advisory port.** `advise()` takes an advisor key
   and the caller's owned projection, assembles the prompt, calls the
   gateway, parses the structured output, and persists through `ai.insights`.
   It reads nothing of its own. This is where personas would have gone, and
   the reason there is one port instead of N resolvers.
3. **`ai.insights` — the canonical writer** of derived AI state
   (`ai_operations`, the sole writer of `AIInsight`). Owns insight lifecycle:
   create, acknowledge, expire. Every generated insight lands here and nowhere
   else.
4. **`ai.intake` — the conversational classification owner.**
   `AiIntakeConfig` is its sole runtime policy source. It resolves the most
   specific enabled provider/account/channel scope, builds a bounded redacted
   projection, validates strict JSON against controlled intent and category
   registries, and returns route-ready metadata. It supports WhatsApp,
   Facebook Messenger, and Instagram messages only. It also evaluates the
   exact configured Support-team UUID gate for the reserved contact-data
   cleaning flow. Versioned policies may opt into the composable conversation
   engine, which persists structured operational state, uses only the approved
   tool catalogue, and still leaves routing, queueing and assignment with Team
   Inbox.

An **advisor** is not an owner; it is a declaration. `AdvisorSpec` binds one
advisor key to one owned projection, the output contract it must satisfy, the
sensitivity of what it sends, and the control that switches it off. Adding AI
to a domain means registering a spec against a projection that already exists
— not writing a new reader.

## The consequence rule (the load-bearing invariant)

**An advisor insight never mutates domain state.** Acting on a recommendation means
calling the domain's declared owner — `support.tickets`,
`operations.work_orders`, `communications.team_inbox` — which applies its own
guards, events, and audit. AI requests an outcome; the owner decides it.

Concretely: no module under `app/services/ai*` may construct or session-write
a non-AI ORM row. `tests/architecture/test_ai_boundaries.py` enforces this.
`ai.intake` returns a typed projection; the Inbox owner alone persists and
routes from it.
The failure it prevents is an LLM's suggestion silently becoming a transition
that bypassed its owner's rules — an unreviewable authority leak, and the
exact parallel decision path the standard forbids.

## Data leaving the estate

Every advisor declares an `input_sensitivity`, and the port redacts according
to it before the gateway sees the prompt:

| Sensitivity | Meaning | Treatment |
| --- | --- | --- |
| `aggregate` | Counts, rates, durations. No identifiers. | Sent as-is. |
| `staff_identifiable` | Aggregates carrying internal names — team, assignee. | Sent as-is; recorded as carrying staff names. |
| `customer_content` | Text a customer wrote, or their identifiers. | Redacted: emails, phone numbers and token-shaped strings are replaced before sending. |

This exists because the classes are genuinely different and one global switch
collapses them. `ticket_sla_advisor` sends breach counts and team names; an
inbox advisor would send what a subscriber typed. Before this, `redaction.py`
existed but nothing called it, so the sensitive class was protected by a
module that never ran.

Redaction is a coarse guard against obvious identifiers leaving, not a full
PII scrubber, and it is applied by the port rather than trusted to each
caller. An advisor that would send customer content must declare it; the
declaration is what turns redaction on.

The prompt and the projection contents are never audited or logged — only the
fact of generation, the advisor, the projection key, and provider telemetry.

## Customer-facing conversational intake

`AiIntakeConfig` (`app/models/ai_intake.py`) is the runtime configuration owner
for conversational intake. No enabled matching row means classification is
skipped and the existing channel route remains authoritative. A matching row
controls channel/scope, confidence, optional clarification turns, fallback
deadline and team, department overrides, custom instructions, and campaign
attribution exclusion. The admin contract refuses email and limits
clarification to at most five turns.

The AI intake configuration API consumes `AiIntakeConfigOutcome`. Its response
adapter validates typed department-mapping and metadata outcomes explicitly
from attributes into the corresponding API schemas. It preserves the selected
policy values and never drops those fields to work around validation failures.
Both list and upsert responses use this same boundary.

### Canonical policy and its runtime projection

When a scope is managed from the Team Inbox policy editor, the versioned
`AiIntakePolicy` / `AiIntakePolicyVersion` pair is authoritative and the
scope's `AiIntakeConfig` row is its projection, marked
`compatibility_source = CANONICAL_POLICY_COMPATIBILITY_SOURCE`.

- **One writer.** Only policy activation and disable write a projected row.
  `ai_intake.upsert_config` (the `/intake-configs` API) refuses it with
  `ai.intake.config_owned_by_policy`; it still writes scopes no policy
  manages. Inbound resolution reads the projection and never writes back to
  the policy.
- **Fallback team is versioned.** A draft records its fallback team under
  `VERSION_FALLBACK_TEAM_KEY` in the version metadata. Saving a draft changes
  live routing only for a policy that has never been activated; activation
  validates the version's team and applies it to the policy and projection.
  Versions drafted before this rule carry no key and inherit the policy's
  team. The editor and preview show the edited version's team.
- **Removals are explicit.** The form submits the complete set of channel
  overrides, which replaces the stored set. An empty identifier selection is
  refused rather than read as "keep the previous identifiers". Troubleshooting
  rules removed in the editor are submitted as an empty list and stored as
  such.
- **The owner enforces the bounds.** `ai.conversation_intake_sessions`
  refuses a draft whose escalation rules fall outside
  `ESCALATION_RULE_BOUNDS` (the same ranges the form offers) or whose channel
  overrides name an unsupported channel or a setting outside
  `CHANNEL_OVERRIDE_KEYS`. Activation repeats both checks for drafts saved
  earlier and requires every troubleshooting rule's destination team to be
  active.
- **Stale edits are refused.** Each draft save increments
  `metadata.draft_revision`. The editor submits the draft id and revision it
  loaded; a save against a draft that has since been saved again, or
  replaced, is refused instead of overwriting the newer save.
- **Saved settings take effect.** A disabled intent definition neither
  dictates questions nor narrows tools. A troubleshooting rule's own handoff
  wording takes precedence over the global handoff message, and its
  destination team becomes the routing department team. Handoff and
  direct-question templates are sent up to the 1200 characters the form
  accepts. When a short customer message asks whether it is talking to an AI
  or a person, the engine sends the configured `direct_ai_question` or
  `direct_human_question` template, which is not treated as a request
  for staff; an explicit request to talk to someone still hands off.
- **Approved information and the prospect guide are bounded separately**
  (4000 characters each), so a long approved text cannot push the prospect
  guide out of the composition context.
- **Preview classifies like live traffic.** `ai_intake.classify_preview_message`
  runs the live classifier prompt, parser and confidence threshold under the
  draft's own instructions, clarification questions and mappings, writing
  nothing. If the classifier is unavailable the preview falls back to keyword
  rules and reports `classification_source = "offline_rules"`.
- **Session turn budget.** A new session's `max_turns` is the activated
  version's `max_clarification_turns + 1`, the meaning the legacy projection
  already gave it; it bounds classifier retries. The conversation turn limit
  remains `conversation_policy.max_turns`.
- **Troubleshooting rules have one shape.** The editor submits the rules as
  one JSON list. `ai.conversation_intake_sessions` normalizes every save to
  the shape the engine evaluates and refuses any rule the engine can't run:
  older fact, intent and category conditions and action objects are converted;
  unknown conditions, actions, tools or fact keys are refused. The editor
  offers only the conditions and actions the engine supports. It loads the
  saved rules, or `DEFAULT_TROUBLESHOOTING_RULES` when none are saved, so a
  form save no longer drops them.
- **Intent definitions reach the runtime.** An enabled intent's description
  and examples are sent to the classifier as redacted operator guidance
  (description up to 300 characters; up to five examples of 160 characters;
  activation refuses more). An intent with `handoff.enabled` hands off once
  classified. Priority and category were never read and are no longer saved;
  the data-cleanup `eligible_channels` list was removed for the same reason.
- **Profile-completion team is projected.** The data-cleanup support team is
  written to the projection's `data_cleaning_support_team_id`, and activation
  requires it to be active. The workflow itself stays off.
- **Engine-only settings are labelled.** When the conversational engine is
  off, the editor names, on each tab, the settings that have no effect.
- **Former code defaults are versioned settings.** These live in
  `conversation_policy` (or `conversation_templates`) and are edited in the
  policy editor. `ai.conversation_intake_sessions` normalizes and bounds every
  value a save supplies (`normalize_behaviour_settings`), and activation checks
  them again for drafts saved earlier. The code values are only the defaults.
  - *Question wording* (`fact_questions`). Each fact's question and purpose;
    wording equal to the default is not stored.
  - *Question plans* (`inquiry_plans`). This switch is opt-in:
    - Off: the key is absent and the built-in plans apply.
    - On: an empty list is refused.
  - *Playbooks* (`playbooks`). Steps share the rule shape with an optional
    condition. A step can be switched off, and a handoff step routes to its
    team. Saving from the editor retires `first_line_playbooks`.
  - *Tool failures that hand off* (`tool_failure_handoff_statuses`).
  - *Numbered category menu* (`allow_category_menu_clarification`).
  - *Identify the account first* (`require_identity_before_tools`).
  - *Identifier order* (`permitted_identifiers` order).
  - *Account lookups per conversation* (`identity_lookup_limit`): 1 to
    `IDENTITY_LOOKUP_LIMIT_MAX`, which is 3. The cap bounds account
    enumeration.
  - *Earlier messages the classifier reads* (`classifier_history_messages`):
    1 to 12. Projected to the runtime config, it applies with the engine on or
    off. Composition still sees six messages.
  - *Extra handoff phrases* (`additional_handoff_phrases`). These extend the
    built-in triggers and never replace them.
  - *Resolved message* (`conversation_templates.resolved_message`).
  - *Portal guide* (`portal_guide`): on/off, the opening sentence, and each
    entry's title, steps and on/off. Paths stay in `ai_intake_portal_guide`,
    where the route test checks them.
  - *Data-cleanup attempts*: 1 or 2.

  A `None` value in a draft command removes a setting. Checkbox-backed
  settings are applied only when the editor sends `behaviour_settings_present`,
  so a client that does not know them leaves the saved values alone. Safety
  and correctness rules stay in code: protected prompt instructions,
  redaction, identity stages, the intent list, and the price, link and
  diagnosis checks.

Enforced by `tests/test_ai_intake_policy_configuration.py`.

`app.services.ai_intake` owns typed message understanding and customer-response
composition. Eligibility remains provider-free. The session processor sends the
persisted selected inbound to the existing gateway once for classification and
fact extraction, then may send a separate safe bounded projection to the same
gateway to phrase the backend-selected next action. That projection contains the
latest customer statement, at most six role-aware customer-visible messages,
known and missing fact keys, question state, approved identity/monitoring
projections, the selected fact key and semantic question purpose, bounded affect
state, separate issue/frustration acknowledgement state, playbook tone, and
approved ISP information. The primary composition path never supplies a
customer-facing question sentence as the instruction; deterministic question
copy is retained only for a composition or validation fallback.
The response-composition projection also carries the backend-selected action's
allowed response-purpose values, required follow-up fact key, and exact question
mark count. One action-to-purpose contract supplies these values to the prompt,
validator, and deterministic fallback. The response purpose is distinct from
the playbook action. When frustration acknowledgement is required, the prompt
provides proportionate examples accepted by the validator. The composer accepts
a narrowly recognized provider introduction before one complete JSON object,
including a single terminal comma after that object, then applies the same
typed schema and safety validation; arbitrary prose or multiple objects still
fail closed. Before schema validation, purpose spelling is normalized for case,
spaces, and hyphens; an echoed backend-selected action is mapped to its
canonical response purpose. An unrelated action or unknown purpose still fails
validation, and accepted responses still pass the full safety validator. Safe
response reasons distinguish provider unavailability, parse
failure, schema failure, and invalid purpose without retaining raw model output.
The response-composition template version is `ai-intake-response/3`. Version 3
adds two typed, backend-selected inputs: `portal_guide` (approved portal links
and steps) and `connection_diagnosis` (the customer-safe headline, message,
advice and `area_outage` flag from `ui.portal_account_health_projection`). The
validator rejects any link that is not in the approved guide or approved
instruction (`unapproved_link`), any currency amount (`unsupported_amount`: the
portal shows balances and invoices, the assistant never states them), an outage
unless a diagnosis reports `area_outage` or approved information mentions it,
and a stated cause when no diagnosis was supplied.
Internal notes are excluded. Customer content and obvious credentials are
redacted before gateway calls; raw prompts and unredacted content are not stored
in intake metadata.

At or above the configured threshold, validated intent/category/department
metadata is available to the conversational engine. Below threshold, the same
engine first honors an explicit human request and otherwise chooses one useful
policy-constrained missing fact; low confidence is not a handoff action. The
response model may phrase only that approved action. For moderate or high
supported frustration/agitation, the backend creates an
`acknowledgement_required` obligation. The validator requires a proportionate
acknowledgement before the selected question/action and rejects a bare diagnostic
question, excessive or repeated apology, patronizing or invented emotion,
unsupported device ownership, action/purpose mismatch, repeated or unapproved
questions, internal terms, unsupported promises, invented
monitoring/outage/payment facts, and unsupported diagnosis. It enforces the
obligation rather than exact empathy copy. Safe deterministic
playbook/template wording is the fallback. The Team Inbox coordinator submits accepted text to
`communications.team_inbox_outbound_intents`, which uses the normal durable
WhatsApp, Facebook Messenger, Instagram Direct, or native chat-widget delivery
path. The
provider call remains asynchronous to webhook acknowledgement. A dedupe key
derived from the inbound message prevents a repeated delivery from creating a
second response. Customer silence records `waiting_reason=awaiting_customer` and
does not route, assign, queue, or increment AI inability during the hold.
`expires_at` is a separate `customer_wait_handoff_minutes` policy (10 minutes by
default, bounded to 1–1440 minutes). The scheduled Team Inbox maintenance owner
selects due sessions and sessions carrying a retired hours/expiry policy marker,
locks each candidate, normalizes legacy deadlines from the recorded wait start,
and rechecks newer inbound and human takeover. At the deadline it records a
handoff summary, ends AI ownership, and invokes the authoritative normal routing
owner: an eligible agent is assigned only when FIFO ordering and capacity allow;
otherwise the conversation receives a durable entry in that team's regular FIFO
queue. A newer customer reply before the deadline resumes the same graph in
`collecting_intent`. A legacy wait with no trustworthy start is given one fresh
10-minute window before any handoff consequence.

Classifier transport success is not classifier acceptance. Invalid JSON,
schema-validation failure, provider unavailability, and a response with no
accepted intent produce the typed `classification_unavailable` status, a typed
classifier-attempt status (`invalid_output`, `unavailable`, or
`no_accepted_intent`), and the more precise safe failure kind
(`invalid_model_output`, `schema_validation_failure`, `classifier_unavailable`,
or `no_accepted_intent`). Deterministic and accepted model facts are merged
before this branch. DeepSeek structured output is normalized only for the known
`null`-for-default variation: non-null enum facts become `unknown`, non-null
affect enums become `none`, and non-null booleans become `false`. Extra keys,
arbitrary strings, numeric strings and other contract violations remain invalid.
An explicit deterministic `human_requested` fact takes precedence and requests
immediate handoff. Strong bounded connectivity facts may select the matching
technical inquiry plan without granting the provider routing, tool, queue or
handoff authority. Otherwise both `custom_v1` and `langgraph_v1` select one
natural clarification through the existing customer-response composer and enter
`awaiting_customer`. The category-enumeration prompt is not a default and is
available only when policy explicitly enables it. Composer failure uses natural
bounded fallback copy and still satisfies any issue or frustration
acknowledgement obligation.

A later customer message is classified with the existing session state. Each
classifier-failure turn consumes the existing configured clarification-turn
budget; no second retry-limit system and no synchronous retry loop exists. A
successful classification resets the consecutive failure count. Only failure
after the configured limit requests handoff, with
`classifier_unavailable_after_retries`. The reasons
`classifier_invalid_output` and `classifier_unavailable` describe classifier
evidence; `unsupported_or_troubleshooting_exhausted` is reserved for an accepted
classification whose applicable playbook, tool, follow-up, and support options
are genuinely unavailable or exhausted.

The generation-attempt record, session state, selected inbound metadata, and
structured worker logs retain only safe classifier evidence: provider/model,
attempt status, sanitized validation location/type/expected type/actual
structural type, retry count and limit, exhaustion, selected engine/action,
graph node trace, response source, validator result/reason, selected question,
acknowledgement obligations, and recovery or final handoff reason.
Raw customer content and full model output are not added to logs. Celery workers
install the application JSON formatter so these structured fields are emitted
to the configured log aggregation backend rather than discarded by a plain
worker formatter.

Inbound processing serializes one channel/thread with a PostgreSQL transaction
advisory lock, then locks an existing conversation row before reading or
replacing intake metadata. This prevents concurrent webhooks, or a webhook and
the recovery task, from losing the follow-up count, fallback deadline, or
delivery evidence.

The first persisted eligible inbound customer message is turn 1. Starting or
resuming AI intake is not a separate customer turn: welcome delivery is
idempotent and may occur immediately before processing the same persisted
inbound, but it never consumes, replaces, or skips that message. Duplicate
provider webhooks are suppressed by the inbound message path before the session
processor sees work; processor retries use the welcome and per-inbound AI
message dedupe keys and mark `processed_inbound:<message_id>` only after the
classification/engine path reaches a durable outcome.

A greeting-only first inbound is still marked processed after the welcome is
queued, but it does not consume classifier-failure budget or emit a second menu.
The session enters `awaiting_customer` naturally. Bounded deterministic
normalization recognizes common connectivity-down phrases and compact durations
such as `7dys`, `2hrs`, `1wk`, and `since yesterday`; normalized facts remain in
the authoritative session state even when classification is unavailable, and
the planner skips questions for facts already known.

The conversational intake extension stores durable lifecycle in
`ai_intake_sessions`. `ai_intake_configs` remains the compatibility row used by existing routes, but customer-visible AI messages attach to immutable
`ai_intake_policy_versions` so the display name, welcome message, editable
business instructions, approved ISP information, queue templates and data
cleanup policy are auditable after activation. Protected system, security,
privacy and ownership instructions stay code-owned and are not editable by
normal administrators.

An activated policy version can enable the composable conversational engine
with metadata owned by `ai.intake`. The engine persists structured operational
state in the active session metadata: current and previous intent, category,
confidence, subscriber/contact identity, permitted identifiers supplied by the
customer, corrected collected facts, missing facts, typed question/answer state,
separate issue and frustration acknowledgement, bounded frustration/agitation
levels (`none`, `mild`, `moderate`, `high`), repeated-complaint/failed-step/prior-
interaction evidence and provenance, candidate question keys, effective
priorities and their source, bounded customer statements, troubleshooting steps,
typed monitoring observations, tool results/latency, tool errors, escalation,
validator result/reason, response source, waiting/resolution reasons and counters.
It does not store chain-of-thought or unnecessary raw PII.

`continue_classifier` is not an engine routing action. The graph must select a
policy-constrained question, guidance, approved read-only tool, wait, resolution,
or an explicit-reason handoff. `mark_resolved` produces the terminal AI
`resolved` state and delegates the authoritative Inbox status transition to
`communications.team_inbox_status`.

A media-only first inbound is persisted and its attachments are promoted before
the configured customer-visible media handoff notice and factual private note
are created. Team Inbox performs normal routing/assignment and AI ownership ends
without attempting customer lookup, monitoring, or attachment interpretation.
Captioned media with usable text follows normal intake.

The approved tool catalogue is backend-owned. Current tools are:

- `customer_lookup`: read-only lookup of an *unverified claim* by a
  policy-permitted Portal/account ID, registered email or registered phone,
  answered by `communications.team_inbox_contact_resolution`
  (`find_claimed_account`). It returns the claimed account's identifiers,
  status and display name, and explicit statuses: `found`, `not_found`,
  `ambiguous`, `not_reseller_customer`, `unavailable` or `unauthorized`. The
  display name is used only for the confirmation prompt; it is never stored in
  tool history or given to a model.
- `subscriber_monitoring` also returns `connection_diagnosis`: the customer-safe
  diagnosis per current subscription from
  `ui.portal_account_health_projection`. It is the only source of a cause or
  outage the reply may state. A diagnosis is given to response composition
  only while it is fresh: its `checked_at` must carry a timezone and be at
  most five minutes old (`CONNECTION_DIAGNOSIS_MAX_AGE`). A stale or undated
  diagnosis is left out, so a later turn never repeats an outage that has
  since cleared.
- `subscriber_monitoring`: read-only wrapper over the existing customer network
  context and ONT/RADIUS status projections. It reports bounded factual service
  state, live-session and equipment status where available. An unavailable
  result must not become a diagnosis or a handoff unless the activated policy's
  bounded `tool_failure_handoff_statuses` explicitly requires that status to
  hand off. Playbook conditions use `monitoring_status`, `radius_status`, and
  `ont_status` separately; customer-reported LOS and connectivity facts remain
  collected facts rather than monitoring observations.

Policy versions may select which identifiers can be requested, and in which
order. Customer identity prompts are asked one at a time, and the policy's
declared `permitted_identifiers` order is authoritative: it is preserved
exactly, de-duplicated by first occurrence, and unsupported values are dropped
without reordering the remaining ones. The engine never imposes a canonical
order over a declared one. When a policy declares no identifiers, the default
order is Portal/account ID, then registered phone, then registered email (the
settings page shows and saves them in that order). Prompting and lookup use the
same declared order, so they can never disagree. The UI cannot
create arbitrary tools or executable conditions. If a customer explicitly asks
for a human, AI intake records `human_requested=true`, stops troubleshooting and
requests handoff while preserving already collected facts.

### Identifying an unlinked sender

When a conversation is not linked to a Customer and the need is about an
existing account, both engines run the same `identity_step`:

1. The sender is classified from the trusted channel resolution
   (`classify_conversation_sender`): a linked Customer, a reseller endpoint, a
   shared number (ambiguous endpoint) or unknown.
2. One question asks for the first permitted identifier and offers the others
   in the same sentence. Resellers and shared numbers may use the Portal ID
   only, because one phone number covers several Customers.
3. Each supplied identifier is looked up as an unverified claim; at most two
   lookups are made per conversation. Not found gives one retry, then a
   handoff.
4. For a reseller, the claim is accepted only when the Customer belongs to that
   reseller (otherwise `reseller_customer_mismatch` handoff). For anyone else,
   the assistant states the account's full name and asks "Is this your
   account?". This confirmation is sent exactly as written: it never passes
   through response composition, and its body is replaced by a neutral
   placeholder whenever conversation history is given to a model. A live
   answer applies only to the current persisted claim and outbound confirmation
   message, after Team Inbox records the send. Earlier messages stay in the
   transcript and cannot confirm the claim. A standalone "yes" or an explicit
   ownership affirmation confirms it. A standalone "no" allows one retry.
   Acknowledgments and qualified answers are unclear and get one clarification.
5. On confirmation the engine calls the typed `AccountLinker` port
   (`ConfirmedAccountLinkRequest` -> `AccountLinkOutcome`) supplied by the AI
   intake owner, which asks
   `communications.team_inbox_contact_resolution.link_conversation_only` to
   link this conversation only. The account is treated as identified, and
   account data (monitoring, diagnosis, status) is read, only after that link
   succeeds. A refused link, or a live turn with no linker, drops the claim and
   hands off without reading account data; only simulation accepts the claim
   in memory. No `InboxContactLink` is created and no other conversation is
   touched.
6. The decision is stored in its own conversation metadata field,
   `conversation_only_link` (`provenance` `customer_confirmed_in_chat` or
   `reseller_represented_customer`, `subscriber_id`, `reseller_id`,
   `ai_session_id`, `decided_at`), not in `contact_resolution`, which every
   inbound receiver rewrites. `conversation_only_link_provenance` reports it
   only while it names the conversation's current Customer; a staff contact
   link removes it. NCC profile cleanup is never offered while it is present,
   and the contact drawer labels the conversation as a chat-only link.

Identity prompts do not count towards the policy turn limit. A handoff note
lists only identifiers that exist, the claimed account marked as not verified,
and the identity status. Authorized staff can review the claim and select
"Link this conversation only". The command rechecks the claim ID and customer
under the conversation lock. It uses distinct staff-review provenance and does
not create a contact route or repair other conversations. Each turn refreshes
the linked customer and status. A changed or cleared link invalidates old
monitoring, troubleshooting, and claim evidence. The model's conversation
history starts at the first inbound processed under the corrected account.
An identified account that is `blocked` or `suspended` is
routed by `team_inbox_routing.resolve_account_status_routing_decision`: the
highest-priority active `billing_issue` AI route for the channel, regardless of
classifier confidence, before portal guidance or technical resolution (reason `account_status_route`), else the fallback team,
then the channel team (reason `account_status_fallback`).

The model never receives the sender's phone number, email address or the
account name; it sees only the confirmed Portal ID's presence, the account
status, billing/network tool results and the approved guides.

### Portal guidance and prospects

Billing and access needs that the portal answers (invoices, renewals, plan
changes, login, account information) get one reply pointing to the right portal
page with its steps, before any identification (`portal_guidance_step`, once
per conversation). Links come only from `app/services/ai_intake_portal_guide.py`,
whose paths are checked against the registered routes; the manager reviews its
wording. Resellers get reseller-portal pages.

Prospects (new connection, coverage) are never asked for an identifier. The
policy's `conversation_policy.prospect_guide`, written by the manager on the
settings page, is added to the approved information for those intents only.

Policy versions may define bounded first-line/action playbooks and
`conversation_policy.inquiry_plans`. An inquiry plan matches an intent and
optional category and is authoritative for useful facts, numeric priority,
required versus optional status, allowed tools, fact-level `when`/`skip_when`
conditions, plan escalation conditions and tone requirements. Known facts and
declined or twice-exhausted questions are removed before the highest-priority
unknown fact is selected. An unresolved prior question may be clarified once;
the next turn then recomputes candidates instead of advancing a rigid tier.
Once `inquiry_plans` is present, an uncovered intent/category has no implicit
legacy or Python-plan fallback. Activation validates scopes, fact semantics,
priority bounds, condition shapes and tool references.

Policy versions that predate `inquiry_plans` retain their declared
`intent_definitions.required_fields` order as an explicit compatibility layer.
If neither exists, the engine uses the named `DEFAULT_INQUIRY_PLANS` policy layer,
not hidden question branching. That default covers technical no-browsing, slow
and intermittent paths plus billing, payment confirmation, renewal, plan change,
coverage, new connection, account access, complaint, general enquiry and unknown.
Non-technical intents therefore collect one useful policy fact and enter
`awaiting_customer` rather than handing off merely because no technical rule
matched.

Action playbooks still run configured steps in order: request one missing field,
provide approved guidance, invoke an approved read-only tool, mark resolved, or
request handoff. Customer-facing playbook text is treated as fallback copy; the
composer receives the step's semantic purpose. Hard-coded authorization, tool
permissions, queueing, assignment, takeover, safety limits, database access and
ownership remain backend invariants.

Policy versions may opt into immediate handoff after classification through
`conversation_policy.handoff_after_classification`. The default is false for
newly saved conversational policies. A classifier result that requires an
approved follow-up question takes precedence over this option, so low-confidence
or otherwise incomplete classifications remain in the clarification path instead
of being escalated to Team Inbox routing immediately.

Policy versions may select `conversation_engine_mode=custom_v1` or
`conversation_engine_mode=langgraph_v1`. LangGraph is an orchestration layer
only: it hydrates the same `AiIntakeSession.metadata["conversation_state"]`,
runs a stable graph of policy-driven nodes, and returns the same typed
conversation decision contract used by the existing session processor. Dotmac
state remains authoritative; LangGraph checkpoints are not a business record
and are not used for routing, queueing, assignment, or customer identity.
During rollout, `langgraph_v1` is an optional runtime capability: publication
validation refuses LangGraph activation when the package is unavailable, and
`custom_v1` remains the deployable default until the server dependency is
installed deliberately.

The authoritative AI session lifecycle starts as
`eligible -> welcome_pending -> collecting_intent`. A customer-facing question
transitions to `awaiting_customer`; a reply resumes `collecting_intent`. The
terminal branches are `resolved`, `expired`, `completed`,
`stopped_human_takeover`, `fallback_escalated`, `failed`, and `ineligible`.
Explicit escalation uses `handoff_requested -> completed`. `queued` and
`assigned` are not AI states; they are Team Inbox routing outcomes and may
appear only as derived audit metadata.

An active session (`AiIntakeSession.completed_at IS NULL`) is also the
authoritative conversation-control fact. `app.services.ai_conversation_ownership`
exposes the typed resolver consumed by Team Inbox; `ai_handling` metadata is
only a repairable projection. Humans may observe AI-owned threads but normal
mutations fail closed. The sole deliberate human transition is the typed Team
Inbox `TakeOverConversationCommand`, which rechecks the expected AI session,
sets `stopped_human_takeover`, and atomically acquires human ownership through
the existing routing owner. AI-authorized handoff uses a distinct typed
provenance and remains able to route or queue; there is no generic bypass flag.
Queued AI outbound is admitted again at delivery time and suppressed when its
referenced session is no longer active, ensuring AI cannot reply after takeover.

The contact-data cleaning flow is independent and disabled by default for
production collection. AI may collect candidate values only when the
conversation is reliably linked to a directly managed residential
`user_type=customer` subscriber missing gender, date of birth, or both. AI never
updates subscriber rows. `customer.profile_cleanup` owns the bounded typed
eligibility projection and validates and saves
through a typed command, rechecks eligibility under lock, refuses reseller or
ambiguous identities, prevents overwriting existing values, and appends
`subscriber_field_verifications` evidence without storing DOB in AI metadata.

Destination-team resolution remains owned by Team Inbox routing. The queue
service remains the only owner of enqueueing and permanent queue numbers, and
the FIFO dispatcher remains the only owner of individual agent assignment.
Intake cannot move an actively assigned conversation. Email continues through
the email receive path and does not use AI intake.

This enablement is separate from advisor controls. `ai.generation`, reply
draft, polish, voice transcription, and operator approval retain their own
default-off controls and never send automatically.

## Implemented extensions

- **Inbox reply draft and context-aware sentence polish.** The Team Inbox owner
  builds a bounded projection and the `inbox_analyst` / `inbox_sentence_polish`
  advisors declare `customer_content`. `communications.team_inbox_ai_polish`
  coordinates object-level access, private-note exclusion, temporary mood/tone
  metadata, protected-fact preservation checks and unsupported-promise warnings.
  Drafts and polish suggestions land in `AIInsight.structured_output` under the
  existing one-hour polish retention; neither action sends. An agent must accept
  or insert the text, and sending still calls `team_inbox_commands.reply()`.
- **Voice transcription.** `ai.voice_transcription` is a separate
  zero-retention provider transport governed by
  `docs/designs/VOICE_TRANSCRIPTION_DATA_PROTECTION.md`. It writes no AI or
  domain row and inserts returned text only into an unsent browser composer.
- **Manager Inbox AI.** `app.services.team_inbox_manager_ai_chat` is a
  read-only advisory view behind `support:inbox_ai:read` and the
  `ai.generation` control. It consumes the owned
  `communications.team_inbox_analysis_projection` for a bounded Team Inbox
  conversation, recent queue, or period review. Period facts cover the full
  authorized cohort; qualitative AI review is limited to the explicitly
  reported evidence sample. It cannot assign,
  reply, close, refund, profile-update, or otherwise mutate a domain row.
- **Conversational AI intake.** WhatsApp, Facebook Messenger, Instagram DM,
  and explicitly scoped native Fiber, customer-portal, reseller-portal, and
  mobile chat widgets may enter `pending` UI state with an active
  `ai_intake_sessions` row. For a widget, policy
  matching occurs on the first persisted visitor message; without an active
  matching policy it remains on the normal human Team Inbox path. The AI
  sends through Team Inbox outbound only, uses `sender_type=ai` identity
  metadata, classifies intent, and requests handoff. Team Inbox remains the
  owner of routing, queueing, assignment and provider delivery. The admin
  composer writes versioned intent definitions, approved tool selections,
  typed troubleshooting rules, handoff templates and queue wording into
  `ai_intake_policy_versions`; activation validates canonical intent/category
  keys, active team references, supported tools, approved rule
  conditions/actions and template variables. Preview has two explicit modes:
  simulation, which uses deterministic mock tool results and performs no live
  customer or monitoring reads, and authorized read-only preview, which may use
  enabled read-only tools.

## Open work

### Support-safe conversational context

`communications.team_inbox_contact_resolution` owns the bounded customer
identity projection consumed by conversational AI. `network.radius_sessions`
owns its bounded RADIUS observation projection; `network.ont_runtime_status`
owns timestamped OLT observations and the ONT status owner derives effective
state through its approved helper; it is not a separate authoritative owner.
The support monitoring projection preserves RADIUS and effective-ONT
provenance rather than diagnosing their combination. AI and future LangGraph are read-only consumers of these DTOs: they do
not import customer, RADIUS, or ONT ORM models, choose support scope, or turn
no-data/unavailable observations into an offline diagnosis. Exact identifier
lookup remains restricted to the authoritative Inbox-linked Subscriber until a
separate authenticated support-directory contract is approved.

- **`ai_handling` projection repair.** `ai_intake_sessions` now owns the AI
  lifecycle. The conversation metadata flag is a rebuildable UI/filter
  projection and should gain a focused repair command if drift is observed.
- **Confidence floor.** `confidence_score` is captured on every insight and
  never used to decide whether to surface one.
- **Typed contracts for `ai.insights` and `ai.generation`.** `ai.gateway` is
  contracted; the other two remain in the shrink-only legacy manifest
  baseline, and clearing them is behaviour change rather than documentation.
  The registry requires any writer to declare an event contract, and
  `ai_operations` emits no events; it requires a service that manages its own
  transaction to route through `execute_owner_command`, and `advise()` commits
  directly. Both are worth doing — an insight generated is a fact other
  domains may want, and the commit boundary should look like every other
  owner's — but they are their own change, not a side effect of this one.
- **Provider boundary on the connector runtime.** The gateway resolves its own
  credentials and endpoints today. Moving it onto the installed-connector
  machinery would give it the same install, config-revision, secret and
  declared-egress path as WhatsApp and the payment gateway. That is a refactor
  of a working transport, not a prerequisite for anything above.

## Non-goals

- Voice-driven field extraction, automatic commands, or sending without agent
  review. Transcription is transport-only under the accepted voice
  data-protection contract.
- CRM-marketing advisors (`campaign_optimizer`, `customer_success`) — deferred
  until the marketing and sales domain lands in Sub, which
  `docs/designs/MARKETING_SALES_SOT.md` commits to. They are out of scope here,
  not abandoned; when they arrive they are advisors over an owned campaign or
  audience projection like any other, not ported personas.
- Any AI-initiated domain mutation. Not in this design, not later, without an
  explicit architecture decision replacing this document.
