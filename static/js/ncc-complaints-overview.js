(() => {
    "use strict";

    const chart = document.querySelector("[data-ncc-openings-chart]");
    const table = document.querySelector("[data-ncc-opening-counts]");
    if (!chart || !table) return;

    const values = Array.from(table.tBodies[0].rows, ({cells}) => ({
        day: cells[0].dataset.day,
        selected: Number(cells[1].textContent),
        prior: Number(cells[2].textContent),
    }));
    const highest = Math.max(...values.flatMap(({selected, prior}) => [selected, prior]));
    const step = Math.max(1, Math.ceil(highest / 4));
    const theme = document.documentElement;

    function draw() {
        const {width, height} = chart.getBoundingClientRect();
        if (width < 80 || !height) return;
        const ratio = window.devicePixelRatio || 1;
        chart.width = Math.round(width * ratio);
        chart.height = Math.round(height * ratio);
        const ctx = chart.getContext("2d");
        if (!ctx) return;
        ctx.scale(ratio, ratio);

        const dark = theme.classList.contains("dark");
        const left = 32;
        const right = width - 16;
        const bottom = height - 22;
        const x = (i) => left + (right - left) * i / (values.length - 1);
        const y = (count) => bottom - (bottom - 8) * count / (4 * step);
        ctx.font = "11px system-ui";
        ctx.fillStyle = dark ? "#cbd5e1" : "#475569";
        ctx.strokeStyle = dark ? "#475569" : "#dbe3ed";
        ctx.textAlign = "right";
        for (let count = 0; count <= 4 * step; count += step) {
            ctx.beginPath();
            ctx.moveTo(left, y(count));
            ctx.lineTo(right, y(count));
            ctx.stroke();
            ctx.fillText(count, left - 6, y(count) + 3);
        }
        ctx.textAlign = "center";
        values.forEach(({day}, i) => ctx.fillText(day, x(i), height - 6));

        function series(key, color, dashed) {
            ctx.strokeStyle = color;
            ctx.fillStyle = color;
            ctx.lineWidth = 2;
            ctx.setLineDash(dashed ? [4, 4] : []);
            ctx.beginPath();
            ctx.moveTo(x(0), y(values[0][key]));
            values.slice(1).forEach((item, i) => ctx.lineTo(x(i + 1), y(item[key])));
            ctx.stroke();
            if (!dashed) {
                values.forEach((item, i) => {
                    ctx.beginPath();
                    ctx.arc(x(i), y(item[key]), 3, 0, 2 * Math.PI);
                    ctx.fill();
                });
            }
        }
        series("prior", dark ? "#94a3b8" : "#64748b", true);
        series("selected", dark ? "#fbbf24" : "#b45309", false);
    }

    draw();
    new ResizeObserver(draw).observe(chart);
    new MutationObserver(draw).observe(theme, {attributes: true, attributeFilter: ["class"]});
})();
