document.addEventListener('DOMContentLoaded', () => {
  const form = document.getElementById('usage-plan-search-form');
  const search = document.getElementById('usage-plan-search');
  const feedback = document.getElementById('usage-plan-feedback');
  const exportLink = document.querySelector('a[href*="/admin/reports/extended-export/usage-by-plan"]');
  let results = document.getElementById('usage-plan-results');
  if (!form || !search || !feedback || !results) return;

  let controller = null;
  let timer = null;
  let requestNumber = 0;

  function setFeedback(message, isError = false) {
    feedback.replaceChildren();
    feedback.className = `mb-3 min-h-5 text-sm ${isError ? 'text-rose-700 dark:text-rose-300' : 'text-slate-600 dark:text-slate-300'}`;
    if (!message) return;
    if (!isError) {
      const spinner = document.createElement('span');
      spinner.className = 'mr-2 inline-block h-3 w-3 animate-spin rounded-full border-2 border-teal-600 border-t-transparent align-middle';
      spinner.setAttribute('aria-hidden', 'true');
      feedback.append(spinner);
    }
    const label = document.createElement('span');
    label.textContent = message;
    feedback.append(label);
    if (isError) {
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'ml-2 underline font-medium';
      retry.textContent = 'Retry';
      retry.addEventListener('click', () => navigate(pendingNavigation.url, pendingNavigation.push));
      feedback.append(retry);
    }
  }

  let pendingNavigation = null;
  async function navigate(target, push = true) {
    const url = new URL(target, window.location.href);
    url.searchParams.delete('fragment');
    pendingNavigation = { url, push };
    if (controller) controller.abort();
    const requestController = new AbortController();
    controller = requestController;
    const currentRequest = ++requestNumber;
    const timeout = window.setTimeout(() => requestController.abort(), 15000);
    results.setAttribute('aria-busy', 'true');
    setFeedback('Loading plans...');
    const fetchUrl = new URL(url);
    fetchUrl.searchParams.set('fragment', '1');
    try {
      const response = await fetch(fetchUrl, {
        credentials: 'same-origin',
        headers: { 'Accept': 'text/html' },
        signal: requestController.signal,
      });
      if (!response.ok) throw new Error('Request failed');
      const documentResult = new DOMParser().parseFromString(await response.text(), 'text/html');
      const nextResults = documentResult.getElementById('usage-plan-results');
      if (!nextResults) throw new Error('Missing results');
      if (currentRequest !== requestNumber) return;
      results.replaceWith(nextResults);
      results = nextResults;
      if (push) window.history.pushState(null, '', url);
      if (exportLink) {
        const exportUrl = new URL(exportLink.pathname, window.location.origin);
        const selectedSearch = url.searchParams.get('search');
        if (selectedSearch) exportUrl.searchParams.set('search', selectedSearch);
        exportLink.href = exportUrl;
      }
      setFeedback('');
    } catch (error) {
      if (currentRequest === requestNumber) {
        setFeedback('Could not load plans. The previous results are still shown.', true);
      }
    } finally {
      window.clearTimeout(timeout);
      if (currentRequest === requestNumber) results.removeAttribute('aria-busy');
    }
  }

  document.addEventListener('click', (event) => {
    const link = event.target.closest('[data-usage-plan-page]');
    if (!link || !results.contains(link)) return;
    event.preventDefault();
    navigate(link.href);
  });
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    window.clearTimeout(timer);
    const url = new URL(form.action);
    if (search.value.trim()) url.searchParams.set('search', search.value.trim());
    navigate(url);
  });
  search.addEventListener('input', () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => form.requestSubmit(), 350);
  });
  window.addEventListener('popstate', () => {
    window.clearTimeout(timer);
    search.value = new URL(window.location.href).searchParams.get('search') || '';
    navigate(window.location.href, false);
  });
});
