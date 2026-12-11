document.addEventListener('DOMContentLoaded', () => {
    const timestamps = document.querySelectorAll('[data-online-activity-relative]');
    const formatter = new Intl.RelativeTimeFormat('en', { numeric: 'auto' });

    function refreshRelativeTimes() {
        const now = Date.now();
        timestamps.forEach((element) => {
            const observed = Date.parse(element.dataset.timestamp || '');
            if (Number.isNaN(observed)) return;
            const elapsedMinutes = Math.max(0, Math.floor((now - observed) / 60000));
            if (elapsedMinutes < 1) {
                element.textContent = 'just now';
            } else if (elapsedMinutes < 60) {
                element.textContent = formatter.format(-elapsedMinutes, 'minute');
            } else {
                element.textContent = formatter.format(-Math.floor(elapsedMinutes / 60), 'hour');
            }
        });
    }

    refreshRelativeTimes();
    setInterval(refreshRelativeTimes, 60000);
});
