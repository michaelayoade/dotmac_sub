// Paginate read-only tables whose complete rows are already present on the page.
document.addEventListener('DOMContentLoaded', () => {
    for (const table of document.querySelectorAll('table[data-page-size]')) {
        const pageSize = Number(table.dataset.pageSize);
        const rows = Array.from(table.tBodies[0]?.rows || []);
        const controls = document.getElementById(`${table.id}-pagination`);
        if (!controls || !Number.isInteger(pageSize) || pageSize < 1 || rows.length === 0) continue;

        const previous = controls.querySelector('[data-page-previous]');
        const next = controls.querySelector('[data-page-next]');
        const status = controls.querySelector('[data-page-status]');
        const number = controls.querySelector('[data-page-number]');
        if (!previous || !next || !status || !number) continue;

        const totalPages = Math.ceil(rows.length / pageSize);
        let page = 1;
        const render = () => {
            const start = (page - 1) * pageSize;
            rows.forEach((row, index) => { row.hidden = index < start || index >= start + pageSize; });
            status.textContent = `Showing ${start + 1} to ${Math.min(start + pageSize, rows.length)} of ${rows.length} ${table.dataset.itemLabel || 'items'}`;
            number.textContent = `Page ${page} of ${totalPages}`;
            previous.disabled = page === 1;
            next.disabled = page === totalPages;
        };
        previous.addEventListener('click', () => { if (page > 1) { page--; render(); } });
        next.addEventListener('click', () => { if (page < totalPages) { page++; render(); } });
        controls.classList.remove('hidden');
        controls.classList.add('flex');
        render();
    }
});
