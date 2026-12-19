"""HTTP regression for bulk history filters and page size query parameters."""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from app.db import get_db
from app.services import customer_bulk_messages
from app.web.admin import notifications


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(notifications.router, prefix="/admin")
    app.dependency_overrides[get_db] = lambda: object()
    for route in notifications.router.routes:
        for dependency in getattr(route, "dependencies", ()):
            if dependency.dependency is not None:
                app.dependency_overrides[dependency.dependency] = lambda: None
    return TestClient(app)


@pytest.mark.parametrize("detail", [False, True])
@pytest.mark.parametrize("per_page", [25, 50])
def test_bulk_history_accepts_filter_and_pagination_query_strings(
    monkeypatch: pytest.MonkeyPatch, detail: bool, per_page: int
) -> None:
    captured: list[
        customer_bulk_messages.BulkHistoryQuery
        | customer_bulk_messages.BulkHistoryDetailQuery
    ] = []
    monkeypatch.setattr(
        notifications, "_require_bulk_history_staff", lambda request: None
    )
    monkeypatch.setattr("app.web.admin.get_current_user", lambda request: None)
    monkeypatch.setattr("app.web.admin.get_sidebar_stats", lambda db: {})
    monkeypatch.setattr(
        notifications.templates,
        "TemplateResponse",
        lambda **kwargs: HTMLResponse("history rendered"),
    )
    monkeypatch.setattr(
        customer_bulk_messages,
        "history" if not detail else "history_detail",
        lambda db, *, query: captured.append(query) or object(),
    )

    path = "/admin/notifications/bulk-message-history"
    if detail:
        path += f"/{uuid4()}"
    response = _client().get(
        path,
        params={
            "search": "maintenance",
            "status": "queued",
            "page": "2",
            "per_page": str(per_page),
        },
    )

    assert response.status_code == 200
    assert response.text == "history rendered"
    assert len(captured) == 1
    assert captured[0].list_query.search == "maintenance"
    assert captured[0].list_query.filter_value("status") == "queued"
    assert captured[0].list_query.page == 2
    assert captured[0].list_query.per_page == per_page


@pytest.mark.parametrize("detail", [False, True])
def test_bulk_history_rejects_unsupported_page_size(
    monkeypatch: pytest.MonkeyPatch, detail: bool
) -> None:
    monkeypatch.setattr(
        notifications, "_require_bulk_history_staff", lambda request: None
    )
    path = "/admin/notifications/bulk-message-history"
    if detail:
        path += f"/{uuid4()}"
    response = _client().get(path, params={"per_page": "30"})

    assert response.status_code == 400
