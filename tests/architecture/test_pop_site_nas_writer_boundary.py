"""Existing NAS site links are changed only by the POP/BTS site editor."""

from inspect import signature
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.catalog import NasDeviceUpdate
from app.web.admin import nas


def test_nas_update_adapters_cannot_reassign_pop_site():
    assert "pop_site_id" not in NasDeviceUpdate.model_fields
    with pytest.raises(ValidationError, match="POP/BTS site edit page"):
        NasDeviceUpdate.model_validate({"pop_site_id": str(uuid4())})
    assert "pop_site_id" not in signature(nas.device_update).parameters
