/* Table policy editor: order is submitted alongside the enabled/default keys. */
(function () {
  'use strict';

  var form = document.querySelector('[data-table-policy-editor]');
  if (!form) return;
  if (!form.querySelector('button[type="submit"]')) return;
  var rows = form.querySelector('[data-column-rows]');
  var orderInput = form.querySelector('[data-column-order]');
  var dragging = null;

  function sync() {
    orderInput.value = Array.from(rows.querySelectorAll('[data-column-row]'))
      .map(function (row) { return row.getAttribute('data-column-row'); }).join(',');
    rows.querySelectorAll('[data-column-row]').forEach(function (row) {
      var available = row.querySelector('[data-available]');
      var defaultBox = row.querySelector('[data-default]');
      if (!available.checked && !defaultBox.disabled) defaultBox.checked = false;
      if (!row.querySelector('input[type="hidden"][name="default_columns"]')) {
        defaultBox.disabled = !available.checked;
      }
      var up = row.querySelector('[data-move="up"]');
      var down = row.querySelector('[data-move="down"]');
      up.disabled = row === rows.firstElementChild;
      down.disabled = row === rows.lastElementChild;
    });
  }

  form.addEventListener('change', function (event) {
    if (event.target.matches('[data-available]')) sync();
  });
  form.addEventListener('click', function (event) {
    var button = event.target.closest('[data-move]');
    if (!button || !rows.contains(button)) return;
    var row = button.closest('[data-column-row]');
    var direction = button.getAttribute('data-move');
    var sibling = direction === 'up' ? row.previousElementSibling : row.nextElementSibling;
    if (!sibling) return;
    if (direction === 'up') rows.insertBefore(row, sibling);
    else rows.insertBefore(sibling, row);
    sync();
    button.focus();
  });
  rows.addEventListener('dragstart', function (event) {
    dragging = event.target.closest('[data-column-row]');
    if (!dragging || dragging.getAttribute('draggable') !== 'true') return;
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', dragging.getAttribute('data-column-row'));
  });
  rows.addEventListener('dragover', function (event) {
    if (dragging) event.preventDefault();
  });
  rows.addEventListener('drop', function (event) {
    if (!dragging) return;
    event.preventDefault();
    var target = event.target.closest('[data-column-row]');
    if (target && target !== dragging) {
      var before = event.clientY < target.getBoundingClientRect().top + target.offsetHeight / 2;
      rows.insertBefore(dragging, before ? target : target.nextElementSibling);
      sync();
    }
    dragging = null;
  });
  rows.addEventListener('dragend', function () { dragging = null; });
  sync();
})();
