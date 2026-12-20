const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const template = fs.readFileSync('templates/admin/catalog/subscription_detail.html', 'utf8');
const script = template.split('function subscriptionDetailActions() {', 2)[1]
    .split('</script>', 1)[0]
    .replaceAll('{{ subscription.id }}', 'subscription-id');

function runtime(fetch, cookie = 'csrf_token=first-token') {
    const document = {cookie};
    let reloads = 0;
    const context = {
        document,
        fetch,
        URLSearchParams,
        window: {crypto: {randomUUID: () => 'request-id'}, location: {reload: () => reloads++}},
    };
    const actions = vm.runInNewContext(`function subscriptionDetailActions() {${script}\nsubscriptionDetailActions()`, context);
    return {actions, document, reloads: () => reloads};
}

function response(status, contentType, payload) {
    return {
        ok: status >= 200 && status < 300,
        status,
        headers: {get: () => contentType},
        json: async () => payload,
    };
}

test('preview and submit use the current cookie after another tab changes it', async () => {
    const requests = [];
    const app = runtime(async (url, options) => {
        requests.push({url, options});
        if (url.endsWith('/preview')) {
            return response(200, 'application/json', {eligible: true, expected_head: 'head'});
        }
        return response(200, 'application/json', {status: 'applied'});
    });
    app.actions.kind = 'pause';
    await app.actions.refreshPreview();
    assert.equal(requests[0].options.headers['X-CSRF-Token'], 'first-token');
    app.document.cookie = 'csrf_token=second-token';
    await app.actions.executeLifecycle();
    assert.equal(requests[1].options.headers['X-CSRF-Token'], 'second-token');
    assert.equal(requests[1].options.body.get('_csrf_token'), 'second-token');
    assert.equal(requests[1].options.headers.Accept, 'application/json');
    assert.equal(app.reloads(), 1);
});

test('HTML security rejection shows refresh guidance and does not retry the pause', async () => {
    let calls = 0;
    const app = runtime(async () => {
        calls++;
        return response(403, 'text/html', null);
    });
    app.actions.kind = 'pause';
    app.actions.preview = {eligible: true, expected_head: 'head'};
    await app.actions.executeLifecycle();
    assert.match(app.actions.errorMessage, /session expired.*Refresh the page/i);
    assert.equal(calls, 1);
    assert.equal(app.reloads(), 0);
});

test('missing cookie stops submission before a request is sent', async () => {
    let calls = 0;
    const app = runtime(async () => { calls++; }, '');
    app.actions.kind = 'pause';
    app.actions.preview = {eligible: true, expected_head: 'head'};
    await app.actions.executeLifecycle();
    assert.match(app.actions.errorMessage, /session expired/i);
    assert.equal(calls, 0);
});

test('JSON security rejection shows refresh guidance', async () => {
    const app = runtime(async () => response(403, 'application/json', {
        code: 'csrf_validation_failed', message: 'The security check failed.',
    }));
    app.actions.kind = 'pause';
    app.actions.preview = {eligible: true, expected_head: 'head'};
    await app.actions.executeLifecycle();
    assert.match(app.actions.errorMessage, /session expired.*Refresh the page/i);
});
