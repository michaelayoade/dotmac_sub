const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const customerId = 'aaf027b0-096a-4636-9d2e-e078a3a014a3';
const subscriptionId = 'b23e0450-1111-4333-8555-123456789abc';
const invoiceId = '12345678-1111-4222-8333-123456789abc';
const sandbox = { window: {}, Date, Intl, URLSearchParams, AbortController };
vm.runInNewContext(fs.readFileSync(path.join(__dirname,
    '../../static/js/customer-availability-periods.js'), 'utf8'), sandbox);
const { invoicePeriods, loadInvoicePeriods, reportingRange, create } = sandbox.window.CustomerAvailabilityPeriods;

function invoice(overrides = {}) {
    return {
        id: invoiceId, account_id: customerId, invoice_number: 'INV-TEST',
        status: 'paid', is_active: true, is_proforma: false,
        billing_period_start: '2026-11-27T23:00:00Z',
        billing_period_end: '2026-12-27T23:00:00Z',
        lines: [{ subscription_id: subscriptionId, is_active: true,
            description: 'Service', metadata: { kind: 'base_subscription' } }],
        ...overrides,
    };
}

test('uses recorded cross-month timestamps without generating calendar months', () => {
    const source = invoice();
    const options = invoicePeriods([source], customerId);
    assert.equal(options.length, 1);
    assert.equal(options[0].startsAt, source.billing_period_start);
    assert.equal(options[0].endsAt, source.billing_period_end);
    assert.equal(options[0].subscriptionId, subscriptionId);
    assert.match(options[0].label, /27 Nov 2026, 23:00/);
    assert.match(options[0].label, /27 Dec 2026, 23:00/);
});

test('omits other customers, drafts, voids, proformas and missing or invalid periods', () => {
    for (const overrides of [
        { account_id: subscriptionId }, { status: 'draft' }, { status: 'void' },
        { is_proforma: true }, { is_active: false }, { billing_period_start: null },
        { billing_period_end: 'invalid' }, { billing_period_end: '2026-01-01T00:00:00Z' },
    ]) assert.equal(invoicePeriods([invoice(overrides)], customerId).length, 0);
});

test('deduplicates subscription lines within an invoice and omits standalone add-ons', () => {
    const source = invoice();
    source.lines.push({ ...source.lines[0] });
    assert.equal(invoicePeriods([source], customerId).length, 1);
    source.lines = [{ ...source.lines[0], metadata: { kind: 'recurring_addon' } }];
    assert.equal(invoicePeriods([source], customerId).length, 0);
});

test('preserves separate subscription identities on the same invoice', () => {
    const source = invoice();
    source.lines.push({ ...source.lines[0], subscription_id: invoiceId });
    assert.equal(invoicePeriods([source], customerId).length, 2);
});

test('reads all pages rather than treating invoice count as total history', async () => {
    const urls = [];
    const signal = new AbortController().signal;
    const request = async (url, init) => {
        urls.push(url);
        assert.equal(init.credentials, 'same-origin');
        assert.equal(init.signal, signal);
        const offset = Number(new URL(url, 'https://example.test').searchParams.get('offset'));
        return { ok: true, json: async () => offset === 0
            ? { items: [invoice()], count: 1, offset: 0, limit: 1 }
            : { items: [], count: 0, offset: 1, limit: 1 } };
    };
    assert.equal((await loadInvoicePeriods(customerId, signal, request)).length, 1);
    assert.equal(urls.length, 2);
    assert.equal(new URL(urls[1], 'https://example.test').searchParams.get('account_id'), customerId);
});

test('fails explicitly on expired authentication or missing billing permission', async () => {
    for (const [status, message] of [[401, /Sign in again/], [403, /permission/]]) {
        await assert.rejects(loadInvoicePeriods(customerId, new AbortController().signal,
            async () => ({ ok: false, status })), message);
    }
});

test('refuses duplicate pages instead of presenting incomplete history as complete', async () => {
    await assert.rejects(loadInvoicePeriods(customerId, new AbortController().signal,
        async url => ({ ok: true, json: async () => ({
            items: [invoice()], count: 1, limit: 1,
            offset: Number(new URL(url, 'https://example.test').searchParams.get('offset')),
        }) })), /pagination changed/);
});

test('maps half-open invoice bounds to inclusive UTC reporting days', () => {
    const option = invoicePeriods([invoice({
        billing_period_start: '2026-10-28T00:00:00Z',
        billing_period_end: '2026-11-28T00:00:00Z',
    })], customerId)[0];
    const range = reportingRange(option, new Date('2026-12-16T12:00:00Z'));
    assert.equal(range.startDate, '2026-10-28');
    assert.equal(range.endDate, '2026-11-27');
});

test('current service periods use reporting days only through today', () => {
    const option = invoicePeriods([invoice()], customerId)[0];
    const range = reportingRange(option, new Date('2026-12-16T12:00:00Z'));
    assert.equal(range.startDate, '2026-11-27');
    assert.equal(range.endDate, '2026-12-16');
    assert.throws(() => reportingRange(option, new Date('2026-10-01T00:00:00Z')), /not started/);
});

function cardPage(text, services = [subscriptionId]) {
    return { querySelector: () => ({
        dataset: { availabilityCustomer: customerId, availabilitySubscriptions: JSON.stringify(services) },
        querySelector: selector => ({ innerHTML: text + selector }),
    }) };
}

function component(request, extra = {}) {
    const state = create({ customerId }, {
        request, parseHTML: cardPage, storage: null,
        now: () => new Date('2026-12-16T12:00:00Z'), ...extra,
    });
    state.$refs = { uptimeContent: { innerHTML: 'original uptime' },
        downtimeContent: { innerHTML: 'original downtime' },
        usageForm: { startDate: '2026-09-01', endDate: '2026-09-30' },
        usageTotals: { total: 100 }, liveBandwidth: { running: true } };
    return state;
}

test('loads invoice options and refreshes only the two card bodies', async () => {
    const requests = [];
    const state = component(async url => {
        requests.push(url);
        return url.startsWith('/api/') ? { ok: true, json: async () => ({
            items: [invoice()], count: 1, offset: 0, limit: 200,
        }) } : { ok: true, text: async () => 'server-rendered ' };
    });
    await state.init();
    assert.match(state.$refs.uptimeContent.innerHTML, /server-rendered/);
    assert.match(state.$refs.downtimeContent.innerHTML, /server-rendered/);
    assert.deepEqual(state.$refs.usageForm, { startDate: '2026-09-01', endDate: '2026-09-30' });
    assert.equal(state.$refs.usageTotals.total, 100);
    assert.equal(state.$refs.liveBandwidth.running, true);
    const query = new URL(requests[1], 'https://example.test').searchParams;
    assert.equal(query.get('usage_start_date'), '2026-11-27');
    assert.equal(query.get('usage_end_date'), '2026-12-16');
    assert.match(state.reportingLabel, /UTC reporting days: 2026-11-27 to 2026-12-16/);
});

test('request failure retains previous values and permits retry', async () => {
    let failed = true;
    const state = component(async () => ({ ok: !failed, text: async () => 'retried ' }));
    state.options = invoicePeriods([invoice()], customerId);
    state.selectedKey = state.options[0].key;
    await state.loadFigures();
    assert.equal(state.$refs.uptimeContent.innerHTML, 'original uptime');
    assert.match(state.error, /could not be loaded/);
    assert.equal(state.figuresLoading, false);
    failed = false;
    await state.loadFigures();
    assert.match(state.$refs.uptimeContent.innerHTML, /retried/);
    assert.equal(state.error, '');
});

test('never displays figures for a different subscription returned by the existing backend', async () => {
    const state = component(async () => ({ ok: true, text: async () => 'wrong service' }),
        { parseHTML: text => cardPage(text, [invoiceId]) });
    state.options = invoicePeriods([invoice()], customerId);
    state.selectedKey = state.options[0].key;
    await state.loadFigures();
    assert.equal(state.$refs.uptimeContent.innerHTML, 'original uptime');
    assert.match(state.error, /different service/);
});

test('a late older response cannot overwrite the newer selection', async () => {
    const pending = [];
    const state = component(() => new Promise(resolve => pending.push(resolve)));
    state.options = invoicePeriods([invoice(), invoice({
        id: customerId, billing_period_start: '2026-09-28T00:00:00Z',
        billing_period_end: '2026-10-28T00:00:00Z',
    })], customerId);
    state.selectedKey = state.options[1].key;
    const older = state.loadFigures();
    state.selectedKey = state.options[0].key;
    const newer = state.loadFigures();
    pending[1]({ ok: true, text: async () => 'newer ' });
    await newer;
    pending[0]({ ok: true, text: async () => 'older ' });
    await older;
    assert.match(state.$refs.uptimeContent.innerHTML, /^newer/);
});

test('restores an independent selection after the usage panel is reloaded', async () => {
    const old = invoice({ id: customerId, billing_period_start: '2026-09-28T00:00:00Z',
        billing_period_end: '2026-10-28T00:00:00Z' });
    const saved = old.id + ':' + subscriptionId;
    const queries = [];
    const state = component(async url => {
        queries.push(url);
        return url.startsWith('/api/') ? { ok: true, json: async () => ({
            items: [invoice(), old], count: 2, limit: 200, offset: 0,
        }) } : { ok: true, text: async () => 'restored ' };
    }, { storage: { getItem: () => saved, setItem: () => {} } });
    await state.init();
    assert.equal(state.selectedKey, saved);
    assert.equal(new URL(queries[1], 'https://example.test').searchParams.get('usage_start_date'), '2026-09-28');
});

test('destroyed components ignore responses from cancelled requests', async () => {
    let resolve;
    const state = component(() => new Promise(done => { resolve = done; }));
    state.options = invoicePeriods([invoice()], customerId);
    state.selectedKey = state.options[0].key;
    const pending = state.loadFigures();
    state.destroy();
    resolve({ ok: true, text: async () => 'late ' });
    await pending;
    assert.equal(state.$refs.uptimeContent.innerHTML, 'original uptime');
});
