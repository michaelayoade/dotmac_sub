(function () {
    function initComplaintsView(view) {
        if (view.dataset.nccReady === "true") {
            return;
        }
        view.dataset.nccReady = "true";

        var choices = Array.from(view.querySelectorAll("[data-ncc-column-choice]"));
        var cells = Array.from(view.querySelectorAll("[data-ncc-column]"));
        var available = choices.map(function (choice) {
            return choice.getAttribute("data-ncc-column-choice");
        });
        var defaults = choices.filter(function (choice) {
            return choice.checked;
        }).map(function (choice) {
            return choice.getAttribute("data-ncc-column-choice");
        });
        var pinned = choices.filter(function (choice) {
            return choice.disabled;
        }).map(function (choice) {
            return choice.getAttribute("data-ncc-column-choice");
        });
        var storageKey = view.getAttribute("data-ncc-storage-key");

        function applyColumns(keys) {
            var visible = new Set(keys.filter(function (key) {
                return available.includes(key);
            }).concat(pinned));
            choices.forEach(function (choice) {
                choice.checked = visible.has(choice.getAttribute("data-ncc-column-choice"));
            });
            cells.forEach(function (cell) {
                cell.hidden = !visible.has(cell.getAttribute("data-ncc-column"));
            });
        }

        function selectedColumns() {
            return choices.filter(function (choice) {
                return choice.checked;
            }).map(function (choice) {
                return choice.getAttribute("data-ncc-column-choice");
            });
        }

        function saveColumns() {
            try {
                window.localStorage.setItem(storageKey, JSON.stringify(selectedColumns()));
            } catch (_error) {
                // The current page still works when browser storage is unavailable.
            }
        }

        try {
            var saved = JSON.parse(window.localStorage.getItem(storageKey));
            if (Array.isArray(saved) && saved.every(function (key) {
                return typeof key === "string";
            })) {
                applyColumns(saved);
            } else {
                applyColumns(defaults);
            }
        } catch (_error) {
            applyColumns(defaults);
        }

        choices.forEach(function (choice) {
            choice.addEventListener("change", function () {
                applyColumns(selectedColumns());
                saveColumns();
            });
        });

        view.querySelector("[data-ncc-show-all]").addEventListener("click", function () {
            applyColumns(available);
            saveColumns();
        });
        view.querySelector("[data-ncc-reset-columns]").addEventListener("click", function () {
            applyColumns(defaults);
            try {
                window.localStorage.removeItem(storageKey);
            } catch (_error) {
                // Reset still applies to the current page.
            }
        });

        view.querySelectorAll("[data-ncc-open]").forEach(function (button) {
            var dialog = document.getElementById(button.getAttribute("data-ncc-open"));
            if (!dialog) {
                return;
            }
            button.addEventListener("click", function () {
                dialog.showModal();
            });
            dialog.addEventListener("close", function () {
                button.focus();
            });
        });
    }

    function initAll(root) {
        if (root.matches && root.matches("[data-ncc-complaints-view]")) {
            initComplaintsView(root);
        }
        root.querySelectorAll("[data-ncc-complaints-view]").forEach(initComplaintsView);
    }

    // Delegate once so replaced HTMX views do not retain document listeners.
    /** @param {MouseEvent} event */
    function dismissColumnMenus(event) {
        if (!(event.target instanceof Node)) {
            return;
        }
        document.querySelectorAll("[data-ncc-column-menu][open]").forEach(function (menu) {
            if (menu instanceof HTMLDetailsElement && !menu.contains(event.target)) {
                menu.open = false;
            }
        });
    }

    /** @param {KeyboardEvent} event */
    function dismissColumnMenusOnEscape(event) {
        if (event.key !== "Escape") {
            return;
        }
        document.querySelectorAll("[data-ncc-column-menu][open]").forEach(function (menu) {
            if (menu instanceof HTMLDetailsElement) {
                menu.open = false;
                var summary = menu.querySelector("summary");
                if (summary) {
                    summary.focus();
                }
            }
        });
    }

    document.addEventListener("click", dismissColumnMenus, true);
    document.addEventListener("keydown", dismissColumnMenusOnEscape);

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", function () {
            initAll(document);
        });
    } else {
        initAll(document);
    }
    document.addEventListener("htmx:load", function (event) {
        initAll(event.detail && event.detail.elt ? event.detail.elt : document);
    });
})();
