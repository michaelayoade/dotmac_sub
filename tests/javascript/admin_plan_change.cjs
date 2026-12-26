// Actual template methods; authoritative decisions and network are doubles.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const test = require('node:test');

const treatment = { code: 'sponsored_billing_review_required', message: 'This service has a sponsored billing arrangement. Contact support to review it before changing plans.', next_action: 'Contact support to review the billing arrangement before changing plans.' };
const inactive = { code: 'target_offer_inactive', message: 'The selected plan is no longer active.', next_action: 'Select an active plan from the available plans.' };
const region = { code: 'plan_change_region_unavailable', message: 'The selected plan is not available in your service region.', next_action: 'Select a plan available in your region or contact support.' };

function preview(bulk, violations = [], eligible = !violations.length) {
    const item = { subscription_id: 'service', expected_head: 'reviewed-head', eligible, policy_violations: violations, eligibility_reasons: violations.map(v => v.code), billing_impact: { details: { quote: { preview_fingerprint: 'f'.repeat(64), preview_effective_at: '2026-05-16T12:00:00Z' } } } };
    return bulk ? { eligible_count: eligible ? 1 : 0, reviewed_heads: { service: 'reviewed-head' }, items: [item] } : item;
}

function outcome(status = 'rejected') {
    return { status, counts: { rejected: status === 'rejected' ? 1 : 0, superseded: 0, failed: 0 }, items: [{ subscription_id: 'service', status, message: treatment.message, error_code: treatment.code, policy_violations: [treatment] }] };
}

function reply(data, ok = true) {
    return { ok, status: ok ? 200 : 409, json: async () => data };
}

function component(bulk, responses) {
    const name = bulk ? 'subscriptions' : 'subscription_detail';
    const html = fs.readFileSync(`templates/admin/catalog/${name}.html`, 'utf8');
    let script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
    script = script.replace(/subscriptionIds:.*$/m, "subscriptionIds: ['service'],").replaceAll('{{ subscription.id }}', 'service');
    assert.ok(!script.includes('{%') && !script.includes('{{'), 'Unrendered template expression');
    const requests = [];
    let keys = 0, reloads = 0;
    const context = {
        document: { querySelector: () => ({ content: 'test-csrf' }), cookie: '' },
        URLSearchParams,
        window: { crypto: { randomUUID: () => `fresh-${++keys}` }, location: { reload: () => { reloads++; } } },
        fetch: async (url, options) => {
            requests.push({ url, options });
            assert.ok(responses.length, 'Unexpected request');
            const response = responses.shift();
            if (response instanceof Error) throw response;
            return await response;
        },
    };
    const factory = bulk ? 'subscriptionBulkActions' : 'subscriptionDetailActions';
    const ui = vm.runInNewContext(`${script}\n${factory}();`, context, { timeout: 1000 });
    Object.assign(ui, { kind: 'change_plan', targetOfferId: 'selected-offer', selectedIds: ['service'], preview: preview(bulk), idempotencyKey: 'old-key' });
    return { ui, requests, reloads: () => reloads };
}

for (const bulk of [false, true]) {
    const label = bulk ? 'bulk' : 'single';
    const rejected = () => bulk ? reply(outcome()) : reply({ message: treatment.message, policy_violations: [treatment] }, false);

    test(`${label}: rejected confirmation refreshes all reasons and retains selection`, async () => {
        const { ui, requests } = component(bulk, [rejected(), reply(preview(bulk, [inactive, region]))]);
        await ui.executeLifecycle();
        assert.equal(requests.length, 2);
        assert.equal(ui.targetOfferId, 'selected-offer');
        assert.equal(ui.idempotencyKey, 'fresh-1');
        const item = bulk ? ui.preview.items[0] : ui.preview;
        assert.equal(item.eligible, false);
        assert.deepEqual(item.policy_violations, [inactive, region]);
        assert.deepEqual(Array.from(bulk ? ui.otherEligibilityReasons(item) : ui.otherEligibilityReasons()), []);
        if (bulk) {
            assert.equal(ui.result.items[0].policy_violations[0], treatment);
            assert.equal(ui.refreshedItem(ui.result.items[0]), item);
        }
        assert.ok(requests[1].options.body.get('target_offer_id') === 'selected-offer');
        assert.equal(requests[0].options.headers['Idempotency-Key'], 'old-key');
    });

    test(`${label}: cleared policy replaces the stale block with a new review`, async () => {
        const { ui } = component(bulk, [rejected(), reply(preview(bulk))]);
        await ui.executeLifecycle();
        assert.equal(ui.idempotencyKey, 'fresh-1');
        assert.equal(bulk ? ui.preview.items[0].eligible : ui.preview.eligible, true);
        if (bulk) assert.equal(ui.refreshedItem(ui.result.items[0]).policy_violations.length, 0);
        else assert.match(ui.errorMessage, /refreshed preview/);
    });

    test(`${label}: refresh failure leaves no eligible authorization`, async () => {
        const { ui } = component(bulk, [rejected(), new Error('Policy preview unavailable')]);
        await ui.executeLifecycle();
        assert.equal(ui.preview, null);
        assert.equal(ui.idempotencyKey, '');
        assert.equal(ui.errorMessage, 'Policy preview unavailable');
        assert.equal(bulk ? ui.bulkBusy : ui.busy, false);
        assert.equal(ui.targetOfferId, 'selected-offer');
        if (bulk) assert.equal(ui.result.items[0].policy_violations[0], treatment);
    });

    test(`${label}: a refreshed preview does not hide a non-policy submission error`, async () => {
        const message = 'The idempotency key belongs to another confirmation';
        const { ui } = component(bulk, [reply({ message }, false), reply(preview(bulk))]);
        await ui.executeLifecycle();
        assert.equal(ui.errorMessage, message);
        assert.equal(ui.targetOfferId, 'selected-offer');
        assert.equal(ui.idempotencyKey, 'fresh-1');
    });

    test(`${label}: pending refresh prevents reusing the old confirmation`, async () => {
        let complete;
        const pending = new Promise(resolve => { complete = resolve; });
        const { ui, requests } = component(bulk, [rejected(), pending]);
        const execution = ui.executeLifecycle();
        await new Promise(setImmediate);
        assert.equal(ui.preview, null);
        assert.equal(ui.idempotencyKey, '');
        await ui.executeLifecycle();
        assert.equal(requests.length, 2);
        complete(reply(preview(bulk, [inactive])));
        await execution;
    });

    test(`${label}: late preview responses cannot overwrite a newer selection`, async () => {
        let complete;
        const pending = new Promise(resolve => { complete = resolve; });
        const { ui } = component(bulk, [pending, reply(preview(bulk, [region]))]);
        const old = ui.refreshPreview();
        ui.targetOfferId = 'new-offer';
        await ui.refreshPreview();
        complete(reply(preview(bulk)));
        await old;
        assert.equal(ui.targetOfferId, 'new-offer');
        const item = bulk ? ui.preview.items[0] : ui.preview;
        assert.deepEqual(item.policy_violations, [region]);
        assert.equal(item.eligible, false);
    });

    test(`${label}: non-policy lifecycle reasons remain visible without duplicate codes`, () => {
        const { ui } = component(bulk, []);
        const item = preview(false, [treatment]);
        item.eligibility_reasons.push('status_not_eligible');
        if (!bulk) ui.preview = item;
        const reasons = bulk ? ui.otherEligibilityReasons(item) : ui.otherEligibilityReasons();
        assert.deepEqual(Array.from(reasons), ['status_not_eligible']);
    });

    test(`${label}: success retains the existing execution flow`, async () => {
        const { ui, requests, reloads } = component(bulk, [reply(outcome('completed'))]);
        await ui.executeLifecycle();
        assert.equal(requests.length, 1);
        assert.equal(bulk ? ui.result.status : reloads(), bulk ? 'completed' : 1);
    });
}

test('bulk: transport rejection also refreshes rather than retaining the old head', async () => {
    const { ui, requests } = component(true, [reply({ message: treatment.message }, false), reply(preview(true, [inactive]))]);
    await ui.executeLifecycle();
    assert.equal(requests.length, 2);
    assert.equal(ui.preview.items[0].eligible, false);
    assert.equal(ui.targetOfferId, 'selected-offer');
    assert.equal(ui.idempotencyKey, 'fresh-1');
});
