from pathlib import Path


def _source(path: str) -> str:
    return Path(path).read_text(encoding="utf-8")


def test_project_detail_renders_owner_provided_customer_route_only_on_detail_page():
    detail = _source("templates/admin/projects/project_detail.html")
    project_list = _source("templates/admin/projects/_table.html")

    assert 'href="{{ project_customer.detail_url }}"' in detail
    assert "project_customer.detail_url" not in project_list


def test_ticket_detail_renders_owner_provided_customer_route_only_on_detail_page():
    detail = _source("templates/admin/support/tickets/detail.html")
    ticket_list = _source("templates/admin/support/tickets/_table.html")

    assert 'href="{{ customer_details.detail_url }}"' in detail
    assert "customer_details.detail_url" not in ticket_list


def test_customer_profile_links_only_assigned_reseller_with_read_permission():
    detail = _source("templates/admin/customers/detail.html")
    profile = detail.split("Customer Profile &amp; Location", maxsplit=1)[1].split(
        "Identity details", maxsplit=1
    )[0]

    assert profile.index("Connection Type") < profile.index("Managed by")
    assert (
        "reseller_attribution.reseller_id and can(request, 'reseller:read')" in profile
    )
    assert 'href="/admin/resellers/{{ reseller_attribution.reseller_id }}"' in profile


def test_reseller_read_only_surface_hides_write_controls():
    reseller_list = _source("templates/admin/resellers/index.html")
    reseller_detail = _source("templates/admin/resellers/detail.html")

    assert "{% if can(request, 'reseller:write') %}" in reseller_list
    assert "{% if can(request, 'reseller:write') %}" in reseller_detail
    assert (
        "{% if can(request, 'reseller:write') and can(request, 'rbac:assign') %}"
        in reseller_detail
    )
    assert "{% if can(request, 'reseller:impersonate') %}" in reseller_detail


def test_customer_edit_form_links_the_saved_reseller_for_readers():
    form = _source("templates/admin/customers/form.html")
    reseller_field = form.split('id="customer-reseller-field"', maxsplit=1)[1].split(
        'id="connection-type"', maxsplit=1
    )[0]

    assert (
        "customer and reseller_attribution.reseller_id and can(request, 'reseller:read')"
        in reseller_field
    )
    assert (
        'href="/admin/resellers/{{ reseller_attribution.reseller_id }}"'
        in reseller_field
    )
    assert "{{ reseller_attribution.label }}" in reseller_field
