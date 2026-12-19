/* Browser choice for an admin-approved main-list catalog. */
(function () {
  'use strict';

  function parse(value) {
    try { return JSON.parse(value); } catch (_error) { return null; }
  }

  function initPicker(picker) {
    if (picker.dataset.tableReady === 'true') return;
    var key = picker.getAttribute('data-table-picker');
    var table = Array.from(document.querySelectorAll('[data-table-view]'))
      .find(function (item) { return item.getAttribute('data-table-view') === key; });
    if (!table) return;
    var catalog = parse(picker.getAttribute('data-table-columns'));
    var defaults = parse(picker.getAttribute('data-table-defaults'));
    var required = parse(picker.getAttribute('data-table-required'));
    if (!Array.isArray(catalog) || !Array.isArray(defaults) ||
        !Array.isArray(required) || !catalog.length) return;
    var keys = catalog.map(function (column) { return column.key; });
    if (new Set(keys).size !== keys.length ||
        !required.every(function (item) { return keys.includes(item); })) return;
    var labels = Object.create(null);
    catalog.forEach(function (column) { labels[column.key] = column.label; });
    var scope = picker.getAttribute('data-table-scope');
    var exportCookie = picker.getAttribute('data-table-export-cookie');
    var storageKey = scope ? 'dotmac.table.columns.v1:' + scope + ':' + key : null;
    var saved = null;
    try { if (storageKey) saved = parse(localStorage.getItem(storageKey)); }
    catch (_error) { /* The picker still works when browser storage is blocked. */ }
    var selection = Array.isArray(saved) ? saved.filter(function (item, index) {
      return keys.includes(item) && saved.indexOf(item) === index;
    }) : [];
    if (!selection.length) selection = defaults.filter(function (item) { return keys.includes(item); });
    selection = required.filter(function (item) { return !selection.includes(item); })
      .concat(selection);
    var order = selection.concat(keys.filter(function (item) { return !selection.includes(item); }));
    var list = picker.querySelector('[data-table-picker-list]');
    var status = picker.querySelector('[data-table-picker-status]');

    function apply() {
      var visible = new Set(selection);
      table.querySelectorAll('tr').forEach(function (row) {
        var cells = Array.from(row.cells).filter(function (cell) {
          return cell.hasAttribute('data-column-key');
        });
        if (cells.length) {
          var byKey = Object.create(null);
          var fixedEnd = row.querySelector('[data-table-fixed-end]');
          cells.forEach(function (cell) { byKey[cell.getAttribute('data-column-key')] = cell; });
          order.forEach(function (columnKey) {
            var cell = byKey[columnKey];
            if (!cell) return;
            cell.style.display = visible.has(columnKey) ? '' : 'none';
            row.insertBefore(cell, fixedEnd);
          });
        }
      });
      table.querySelectorAll('[data-table-mobile-summary]').forEach(function (summary) {
        var echoes = Object.create(null);
        summary.querySelectorAll('[data-table-mobile-echo]').forEach(function (item) {
          echoes[item.getAttribute('data-table-mobile-echo')] = item;
        });
        order.forEach(function (columnKey) {
          var echo = echoes[columnKey];
          if (!echo) return;
          echo.style.display = visible.has(columnKey) ? '' : 'none';
          summary.appendChild(echo);
        });
      });
      var empty = table.querySelector('[data-table-empty]');
      if (empty) empty.colSpan = selection.length +
        (table.getAttribute('data-selection-enabled') === 'true' ? 1 : 0) +
        table.querySelectorAll('thead [data-table-fixed-end]').length;
      if (exportCookie === 'ticket_columns' || exportCookie === 'project_columns') {
        document.cookie = exportCookie + '=' + selection.join(',') +
          '; path=/; max-age=31536000; SameSite=Lax';
      }
    }

    function save() {
      var stored = Boolean(storageKey);
      try { if (storageKey) localStorage.setItem(storageKey, JSON.stringify(selection)); }
      catch (_error) { stored = false; }
      apply();
      return stored;
    }

    function render() {
      list.textContent = '';
      order.forEach(function (columnKey, index) {
        var row = document.createElement('div');
        row.className = 'flex items-center gap-2 rounded-lg px-1 py-1 text-sm text-slate-700 dark:text-slate-200';
        row.setAttribute('data-column-option', columnKey);
        row.draggable = true;
        var label = document.createElement('label');
        label.className = 'flex min-w-0 flex-1 items-center gap-2';
        var box = document.createElement('input');
        box.type = 'checkbox';
        box.value = columnKey;
        box.checked = selection.includes(columnKey);
        box.disabled = required.includes(columnKey);
        var name = document.createElement('span');
        name.className = 'truncate';
        name.textContent = labels[columnKey];
        label.appendChild(box);
        label.appendChild(name);
        row.appendChild(label);
        ['up', 'down'].forEach(function (direction) {
          var button = document.createElement('button');
          button.type = 'button';
          button.setAttribute('data-move', direction);
          button.setAttribute('aria-label', 'Move ' + labels[columnKey] + ' ' + direction);
          button.textContent = direction === 'up' ? '↑' : '↓';
          button.disabled = direction === 'up' ? index === 0 : index === order.length - 1;
          button.className = 'rounded border border-slate-200 px-1 dark:border-slate-600';
          row.appendChild(button);
        });
        list.appendChild(row);
      });
    }

    list.addEventListener('change', function (event) {
      if (!event.target.matches('input[type="checkbox"]')) return;
      selection = Array.from(list.querySelectorAll('input[type="checkbox"]'))
        .filter(function (box) { return box.checked; }).map(function (box) { return box.value; });
      selection = order.filter(function (item) { return selection.includes(item); });
      if (!selection.length) selection = [defaults[0] || keys[0]];
      status.textContent = save() ? 'View saved on this device.' :
        'View changed, but this browser could not save it.';
    });
    list.addEventListener('click', function (event) {
      var button = event.target.closest('[data-move]');
      if (!button) return;
      var row = button.closest('[data-column-option]');
      var index = order.indexOf(row.getAttribute('data-column-option'));
      var other = button.getAttribute('data-move') === 'up' ? index - 1 : index + 1;
      if (other < 0 || other >= order.length) return;
      var current = order[index];
      order[index] = order[other];
      order[other] = current;
      selection = order.filter(function (item) { return selection.includes(item); });
      render();
      var stored = save();
      var focus = Array.from(list.querySelectorAll('[data-column-option]'))
        .find(function (item) { return item.getAttribute('data-column-option') === current; });
      if (focus) focus.querySelector('[data-move="' + button.getAttribute('data-move') + '"]').focus();
      status.textContent = stored ? 'Field order saved on this device.' :
        'Field order changed, but this browser could not save it.';
    });
    var dragged = null;
    list.addEventListener('dragstart', function (event) {
      dragged = event.target.closest('[data-column-option]');
      if (!dragged) return;
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', dragged.getAttribute('data-column-option'));
    });
    list.addEventListener('dragover', function (event) { if (dragged) event.preventDefault(); });
    list.addEventListener('drop', function (event) {
      if (!dragged) return;
      event.preventDefault();
      var target = event.target.closest('[data-column-option]');
      if (target && target !== dragged) {
        var from = dragged.getAttribute('data-column-option');
        var to = target.getAttribute('data-column-option');
        order.splice(order.indexOf(from), 1);
        order.splice(order.indexOf(to), 0, from);
        selection = order.filter(function (item) { return selection.includes(item); });
        render();
        status.textContent = save() ? 'Field order saved on this device.' :
          'Field order changed, but this browser could not save it.';
      }
      dragged = null;
    });
    list.addEventListener('dragend', function () { dragged = null; });
    picker.querySelector('[data-table-reset]').addEventListener('click', function () {
      selection = defaults.filter(function (item) { return keys.includes(item); });
      selection = required.filter(function (item) { return !selection.includes(item); })
        .concat(selection);
      order = selection.concat(keys.filter(function (item) { return !selection.includes(item); }));
      render();
      status.textContent = save() ? 'Admin defaults restored.' :
        'Defaults restored, but this browser could not save them.';
    });
    render();
    apply();
    picker.dataset.tableReady = 'true';
  }

  function initAll() {
    document.querySelectorAll('[data-table-picker]').forEach(initPicker);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initAll);
  else initAll();
  document.addEventListener('htmx:afterSwap', initAll);
  document.addEventListener('click', function (event) {
    document.querySelectorAll('[data-table-picker] details[open]').forEach(function (details) {
      if (!details.contains(event.target)) details.open = false;
    });
  });
  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape') return;
    document.querySelectorAll('[data-table-picker] details[open]').forEach(function (details) {
      details.open = false;
      details.querySelector('summary').focus();
    });
  });
})();
