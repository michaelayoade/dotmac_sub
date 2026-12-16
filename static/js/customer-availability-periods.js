/**
 * Invoice-backed period options for the admin availability cards.
 * This adapter reads recorded intervals; it never calculates availability.
 */
(function () {
    'use strict';

    /**
     * @typedef {Readonly<{
     *   key: string, invoiceId: string, subscriptionId: string,
     *   startsAt: string, endsAt: string, label: string
     * }>} InvoiceServicePeriod
     */
    /**
     * @typedef {Readonly<{
     *   id: string, account_id: string, invoice_number: string | null,
     *   status: string, is_active: boolean, is_proforma: boolean,
     *   billing_period_start: string | null, billing_period_end: string | null,
     *   lines: ReadonlyArray<{
     *     subscription_id: string | null, is_active: boolean,
     *     description: string, metadata?: {kind?: string} | string | null
     *   }>
     * }>} InvoiceRead
     */

    const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    const ISSUED_STATES = new Set(['issued', 'partially_paid', 'paid', 'overdue']);

    /** @param {string} timestamp */
    function readableInstant(timestamp) {
        return new Intl.DateTimeFormat('en-GB', {
            day: '2-digit', month: 'short', year: 'numeric',
            hour: '2-digit', minute: '2-digit', timeZone: 'UTC',
        }).format(new Date(timestamp));
    }

    /**
     * @param {ReadonlyArray<InvoiceRead>} invoices
     * @param {string} customerId
     * @returns {ReadonlyArray<InvoiceServicePeriod>}
     */
    function invoicePeriods(invoices, customerId) {
        const options = new Map();
        for (const invoice of invoices) {
            if (!invoice || invoice.account_id !== customerId
                || !UUID.test(invoice.id) || invoice.is_active === false
                || invoice.is_proforma || !ISSUED_STATES.has(invoice.status)) continue;
            const start = invoice.billing_period_start;
            const end = invoice.billing_period_end;
            if (typeof start !== 'string' || typeof end !== 'string'
                || !Number.isFinite(Date.parse(start)) || !Number.isFinite(Date.parse(end))
                || Date.parse(start) >= Date.parse(end) || !Array.isArray(invoice.lines)) continue;
            for (const line of invoice.lines) {
                if (!line || line.is_active === false || !UUID.test(line.subscription_id || '')) continue;
                let metadata = line.metadata;
                if (typeof metadata === 'string') {
                    try { metadata = JSON.parse(metadata); } catch (_) { metadata = null; }
                }
                if (metadata && metadata.kind
                    && !['base_subscription', 'base_service'].includes(metadata.kind)) continue;
                const key = invoice.id + ':' + line.subscription_id;
                if (options.has(key)) continue;
                options.set(key, Object.freeze({
                    key, invoiceId: invoice.id, subscriptionId: line.subscription_id,
                    startsAt: start, endsAt: end,
                    label: readableInstant(start) + ' – ' + readableInstant(end)
                        + ' UTC · ' + (invoice.invoice_number || invoice.id.slice(0, 8))
                        + ' · ' + line.subscription_id.slice(0, 8).toUpperCase(),
                }));
            }
        }
        return Object.freeze([...options.values()].sort(
            (a, b) => Date.parse(b.startsAt) - Date.parse(a.startsAt)
                || a.key.localeCompare(b.key),
        ));
    }

    /**
     * Read every page of this customer's existing invoice endpoint.
     * @param {string} customerId
     * @param {AbortSignal} signal
     * @param {typeof fetch} [request]
     * @returns {Promise<ReadonlyArray<InvoiceServicePeriod>>}
     */
    async function loadInvoicePeriods(customerId, signal, request = window.fetch.bind(window)) {
        if (!UUID.test(customerId)) throw new Error('Invalid customer identifier.');
        const invoices = [];
        const seen = new Set();
        let offset = 0;
        for (;;) {
            const query = new URLSearchParams({
                account_id: customerId, is_active: 'true', limit: '200',
                offset: String(offset), order_by: 'created_at', order_dir: 'desc',
            });
            const response = await request('/api/v1/invoices?' + query.toString(), {
                credentials: 'same-origin', headers: { Accept: 'application/json' }, signal,
            });
            if (!response.ok) {
                if (response.status === 401) throw new Error('Sign in again to load invoice periods.');
                if (response.status === 403) throw new Error('Invoice read permission is required to load service periods.');
                throw new Error('Service periods could not be loaded. Please retry.');
            }
            const payload = await response.json();
            if (!Array.isArray(payload.items) || !Number.isInteger(payload.limit)
                || payload.limit < 1 || payload.limit > 200 || payload.offset !== offset) {
                throw new Error('The invoice endpoint returned an invalid page.');
            }
            for (const invoice of payload.items) {
                if (!invoice || typeof invoice.id !== 'string' || seen.has(invoice.id)) {
                    throw new Error('Invoice pagination changed. Please reload the periods.');
                }
                seen.add(invoice.id);
                invoices.push(invoice);
            }
            if (payload.items.length < payload.limit) break;
            offset += payload.items.length;
        }
        return invoicePeriods(invoices, customerId);
    }

    /**
     * Adapt the invoice's half-open interval to the EXISTING inclusive UTC-day
     * query. The UI explicitly labels these as reporting days, not exact-time SLA.
     * @param {InvoiceServicePeriod} period
     * @param {Date} [now]
     * @returns {Readonly<{startDate: string, endDate: string}>}
     */
    function reportingRange(period, now = new Date()) {
        const start = Date.parse(period.startsAt);
        const end = Math.min(Date.parse(period.endsAt), now.getTime());
        if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) {
            throw new Error('This service period has not started.');
        }
        return Object.freeze({
            startDate: new Date(start).toISOString().slice(0, 10),
            endDate: new Date(end - 1).toISOString().slice(0, 10),
        });
    }

    /**
     * @typedef {Readonly<{customerId: string}>} AvailabilityConfig
     * @typedef {Readonly<{
     *   request: typeof fetch,
     *   parseHTML: (html: string) => Document,
     *   storage: Storage | null,
     *   now: () => Date
     * }>} AvailabilityIO
     */

    /** @param {AvailabilityConfig} config @param {Partial<AvailabilityIO>} [io] */
    function create(config, io = {}) {
        const request = io.request || window.fetch.bind(window);
        const parseHTML = io.parseHTML || (html => new DOMParser().parseFromString(html, 'text/html'));
        const now = io.now || (() => new Date());
        let storage = io.storage;
        if (storage === undefined) {
            try { storage = window.sessionStorage; } catch (_) { storage = null; }
        }
        const storageKey = 'dotmac.availability.invoice.' + config.customerId;
        let periodRequest = null;
        let cardRequest = null;
        let generation = 0;
        let periodGeneration = 0;
        let destroyed = false;

        return {
            options: [],
            selectedKey: '',
            periodsLoading: false,
            figuresLoading: false,
            error: '',
            reportingLabel: '',

            async init() {
                await this.loadPeriods();
            },

            async loadPeriods() {
                const current = ++periodGeneration;
                periodRequest?.abort();
                periodRequest = new AbortController();
                this.periodsLoading = true;
                this.error = '';
                try {
                    const options = await loadInvoicePeriods(config.customerId, periodRequest.signal, request);
                    if (destroyed || current !== periodGeneration) return;
                    this.options = options;
                    let saved = '';
                    try { saved = storage?.getItem(storageKey) || ''; } catch (_) {}
                    const usable = options.filter(option => Date.parse(option.startsAt) < now().getTime());
                    const selected = usable.find(option => option.key === saved)
                        || usable.find(option => Date.parse(option.endsAt) > now().getTime())
                        || usable[0];
                    this.selectedKey = selected?.key || '';
                    if (selected) await this.loadFigures();
                } catch (error) {
                    if (!destroyed && current === periodGeneration && error.name !== 'AbortError') this.error = error.message;
                } finally {
                    if (!destroyed && current === periodGeneration) this.periodsLoading = false;
                }
            },

            /** @param {InvoiceServicePeriod} option */
            hasStarted(option) {
                return Date.parse(option.startsAt) < now().getTime();
            },

            async loadFigures() {
                const option = this.options.find(item => item.key === this.selectedKey);
                if (!option) return;
                const current = ++generation;
                cardRequest?.abort();
                cardRequest = new AbortController();
                this.figuresLoading = true;
                this.error = '';
                try {
                    const range = reportingRange(option, now());
                    const query = new URLSearchParams({
                        usage_period: 'custom', usage_start_date: range.startDate,
                        usage_end_date: range.endDate,
                    });
                    const response = await request('/admin/customers/person/'
                        + encodeURIComponent(config.customerId) + '/stats?' + query.toString(), {
                        credentials: 'same-origin', headers: { Accept: 'text/html' },
                        signal: cardRequest.signal,
                    });
                    if (!response.ok) throw new Error('Availability could not be loaded. Please retry.');
                    const page = parseHTML(await response.text());
                    const pair = page.querySelector('[data-availability-customer]');
                    const uptime = pair?.querySelector('[data-availability-content="uptime"]');
                    const downtime = pair?.querySelector('[data-availability-content="downtime"]');
                    if (!pair || pair.dataset.availabilityCustomer !== config.customerId
                        || !uptime || !downtime) {
                        throw new Error('The stats response did not contain both availability cards.');
                    }
                    const services = JSON.parse(pair.dataset.availabilitySubscriptions || '[]');
                    if (!Array.isArray(services) || services.some(id => id !== option.subscriptionId)) {
                        throw new Error('The existing stats response selected a different service. Previous figures are still shown.');
                    }
                    if (destroyed || current !== generation) return;
                    // Only trusted server-rendered card bodies are copied. The
                    // usage form, totals, table, chart, export and live widget
                    // are never swapped or assigned new values.
                    this.$refs.uptimeContent.innerHTML = uptime.innerHTML;
                    this.$refs.downtimeContent.innerHTML = downtime.innerHTML;
                    this.reportingLabel = 'UTC reporting days: ' + range.startDate + ' to ' + range.endDate;
                    try { storage?.setItem(storageKey, option.key); } catch (_) {}
                } catch (error) {
                    if (!destroyed && current === generation && error.name !== 'AbortError') {
                        this.error = error.message;
                    }
                } finally {
                    if (!destroyed && current === generation) this.figuresLoading = false;
                }
            },

            destroy() {
                destroyed = true;
                generation += 1;
                periodGeneration += 1;
                periodRequest?.abort();
                cardRequest?.abort();
            },
        };
    }

    window.CustomerAvailabilityPeriods = Object.freeze({
        invoicePeriods, loadInvoicePeriods, reportingRange, create,
    });
})();
