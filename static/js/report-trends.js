/** Enhance the shared report trend card with the chart runtime already in use. */
(function () {
    const colors = ['#0f766e', '#2563eb', '#d97706', '#be123c'];

    function renderTrends(root) {
        if (!root || !root.querySelectorAll) return;
        root.querySelectorAll('script[data-report-trend-for]').forEach((source) => {
            const id = source.dataset.reportTrendFor;
            const canvas = document.getElementById(id);
            if (!canvas || canvas.dataset.trendRendered === 'true') return;
            const charts = window.DotmacCharts;
            if (!charts) return;

            function showError() {
                const errorState = document.getElementById(`${id}-error`);
                if (errorState) errorState.hidden = false;
            }

            let projection;
            try {
                projection = JSON.parse(source.textContent);
            } catch (error) {
                showError();
                return;
            }
            if (!Array.isArray(projection.series) || !projection.series.length) {
                showError();
                return;
            }
            const secondary = source.dataset.reportTrendSecondaryAxis === 'true';
            const mode = source.dataset.reportTrendMode || 'line';
            const datasets = projection.series.map((series, index) => ({
                label: series.label,
                data: series.values,
                borderColor: colors[index % colors.length],
                backgroundColor: colors[index % colors.length],
                fill: mode === 'area',
                yAxisID: secondary && index === 1 ? 'y1' : 'y',
            }));
            const options = secondary ? {
                scales: {
                    y: { type: 'linear', position: 'left', title: { display: true, text: projection.series[0].label } },
                    y1: { type: 'linear', position: 'right', grid: { drawOnChartArea: false }, title: { display: true, text: projection.series[1].label } },
                },
            } : {};
            const data = { labels: projection.labels, datasets };
            const create = mode === 'area' ? charts.createAreaChart
                : mode === 'bar' ? charts.createBarChart : charts.createLineChart;
            try {
                const chart = create(canvas, data, options);
                if (!chart) {
                    showError();
                    return;
                }
                charts.registerChart(id, chart);
                canvas.dataset.trendRendered = 'true';
            } catch (error) {
                showError();
            }
        });
    }

    document.addEventListener('DOMContentLoaded', () => renderTrends(document));
    document.addEventListener('htmx:afterSwap', (event) => renderTrends(event.detail?.target || document));
})();
