(function () {
  function init() {
    const form = document.getElementById('usage-by-plan-filters');
    const feedback = document.getElementById('usage-plan-feedback');
    const loading = document.getElementById('usage-plan-loading');
    const error = document.getElementById('usage-plan-error');
    const clear = document.getElementById('usage-plan-clear');
    if (!form || !feedback || !loading || !error || !clear) return;

    const updatePlanSummary = () => {
      const summary = form.querySelector('details summary');
      if (!summary) return;
      const selected = form.querySelectorAll('input[name="offer_id"]:checked').length;
      summary.textContent = selected ? `Plans (${selected} selected)` : 'Plans (all)';
    };
    form.addEventListener('change', (event) => {
      if (event.target.matches('input[name="offer_id"]')) updatePlanSummary();
    });

    clear.addEventListener('click', (event) => {
      event.preventDefault();
      form.querySelectorAll('input[name="search"], select').forEach((control) => {
        control.value = '';
      });
      form.querySelectorAll('input[name="offer_id"]').forEach((control) => {
        control.checked = false;
      });
      updatePlanSummary();
      form.querySelector('details')?.removeAttribute('open');
      if (window.htmx) {
        window.htmx.trigger(form, 'change');
      } else {
        window.location.assign(form.action);
      }
    });

    let pending = 0;
    const isReportRequest = (event) => event.detail?.target?.id === 'usage-by-plan-results';
    const showFeedback = () => {
      loading.hidden = pending === 0;
      loading.style.display = loading.hidden ? 'none' : 'inline-flex';
      feedback.hidden = loading.hidden && error.hidden;
      feedback.style.display = feedback.hidden ? 'none' : 'block';
      const results = document.getElementById('usage-by-plan-results');
      if (results) results.setAttribute('aria-busy', pending > 0 ? 'true' : 'false');
    };
    const showError = (message) => {
      error.textContent = message;
      error.hidden = false;
      error.style.display = 'block';
      loading.hidden = true;
      loading.style.display = 'none';
      feedback.hidden = false;
      feedback.style.display = 'block';
    };

    document.body.addEventListener('htmx:beforeRequest', (event) => {
      if (!isReportRequest(event)) return;
      pending += 1;
      error.hidden = true;
      error.style.display = 'none';
      error.textContent = '';
      showFeedback();
    });
    document.body.addEventListener('htmx:afterRequest', (event) => {
      if (!isReportRequest(event)) return;
      pending = Math.max(0, pending - 1);
      showFeedback();
    });
    document.body.addEventListener('htmx:responseError', (event) => {
      if (!isReportRequest(event)) return;
      showError(event.detail.xhr?.status >= 500
        ? 'The report failed on the server. Please try again.'
        : 'The filters could not be applied. Please try again.');
    });
    document.body.addEventListener('htmx:sendError', (event) => {
      if (isReportRequest(event)) showError('The report could not reach the server. Please try again.');
    });
    document.body.addEventListener('htmx:timeout', (event) => {
      if (isReportRequest(event)) showError('The report is taking too long. Please try again.');
    });
    document.body.addEventListener('htmx:afterSwap', (event) => {
      if (!isReportRequest(event)) return;
      error.hidden = true;
      error.style.display = 'none';
      error.textContent = '';
      const exportLink = document.querySelector('a[href^="/admin/reports/extended-export/usage-by-plan"]');
      if (exportLink && event.detail.xhr?.responseURL) {
        const requestUrl = new URL(event.detail.xhr.responseURL, window.location.href);
        exportLink.href = `/admin/reports/extended-export/usage-by-plan${requestUrl.search}`;
      }
      showFeedback();
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
}());
