"""Tests for genieacs service."""

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from app.services.genieacs_client import (
    GenieACSClient,
    GenieACSError,
    GenieACSTaskRejectedError,
)


@pytest.fixture
def client():
    """Create GenieACS client."""
    return GenieACSClient("http://genieacs:7557", timeout=10.0)


@pytest.fixture
def mock_response():
    """Create a mock HTTP response."""

    def _create(
        status_code=200, json_data=None, text="", headers=None, reason_phrase=""
    ):
        response = MagicMock(spec=httpx.Response)
        response.status_code = status_code
        response.text = text if text else (json.dumps(json_data) if json_data else "")
        response.json.return_value = json_data or {}
        response.headers = headers or {}
        response.reason_phrase = reason_phrase
        response.raise_for_status.return_value = None
        return response

    return _create


# =============================================================================
# Client Initialization Tests
# =============================================================================


class TestGenieACSClientInit:
    """Tests for GenieACSClient initialization."""

    def test_initializes_with_base_url(self):
        """Test initializes with base URL."""
        client = GenieACSClient("http://localhost:7557")
        assert client.base_url == "http://localhost:7557"

    def test_strips_trailing_slash(self):
        """Test strips trailing slash from base URL."""
        client = GenieACSClient("http://localhost:7557/")
        assert client.base_url == "http://localhost:7557"

    def test_sets_default_timeout(self):
        """Test sets default timeout."""
        client = GenieACSClient("http://localhost:7557")
        assert client.timeout == 30.0

    def test_accepts_custom_timeout(self):
        """Test accepts custom timeout."""
        client = GenieACSClient("http://localhost:7557", timeout=60.0)
        assert client.timeout == 60.0

    def test_normalize_tr069_serial_removes_formatting(self):
        from app.services.genieacs_client import normalize_tr069_serial

        assert normalize_tr069_serial("HWTC-7D47 33:C3") == "HWTC7D4733C3"


# =============================================================================
# Request Error Handling Tests
# =============================================================================


class TestRequestErrorHandling:
    """Tests for _request error handling."""

    def test_raises_on_http_error(self, client):
        """Test raises GenieACSError on HTTP error."""
        with patch("httpx.Client") as mock_client:
            mock_response = MagicMock()
            mock_response.status_code = 404
            mock_response.text = "Not found"
            mock_response.raise_for_status.side_effect = httpx.HTTPStatusError(
                "Not found", request=MagicMock(), response=mock_response
            )
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response
            )

            with pytest.raises(GenieACSError) as exc_info:
                client._request("GET", "/devices/test")

            assert "API error: 404" in str(exc_info.value)

    def test_raises_on_connection_error(self, client):
        """Test raises GenieACSError on connection error."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.side_effect = (
                httpx.RequestError("Connection refused")
            )

            with pytest.raises(GenieACSError) as exc_info:
                client._request("GET", "/devices")

            assert "Request error" in str(exc_info.value)


# =============================================================================
# Device Operations Tests
# =============================================================================


class TestDeviceOperations:
    """Tests for device operations."""

    def test_list_devices(self, client, mock_response):
        """Test list_devices returns devices."""
        devices = [{"_id": "device1"}, {"_id": "device2"}]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=devices)
            )

            result = client.list_devices()

            assert result == devices
            mock_client.return_value.__enter__.return_value.request.assert_called_once()

    def test_list_devices_with_query(self, client, mock_response):
        """Test list_devices with query filter."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=[])
            )

            client.list_devices(query={"_tags": "test"})

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            assert "params" in call_args.kwargs
            assert "query" in call_args.kwargs["params"]

    def test_list_devices_with_projection(self, client, mock_response):
        """Test list_devices with projection."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=[])
            )

            client.list_devices(projection={"_id": 1})

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            assert "params" in call_args.kwargs
            assert "projection" in call_args.kwargs["params"]

    def test_get_device(self, client, mock_response):
        """Test get_device returns device using query lookup."""
        device = {"_id": "ABC-Model-123"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=[device])
            )

            result = client.get_device("ABC-Model-123")

            assert result == device
            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            assert call_args.args[:2] == ("GET", "http://genieacs:7557/devices")
            assert json.loads(call_args.kwargs["params"]["query"]) == {
                "_id": "ABC-Model-123"
            }

    def test_get_device_uses_serial_suffix_regex_when_exact_id_missing(self, client):
        """Test get_device can resolve by serial suffix when exact ID is missing."""
        device = {"_id": "ABC-Model-123"}

        with patch.object(
            client,
            "list_devices",
            side_effect=[[], [device]],
        ) as mock_list_devices:
            result = client.get_device("ABC-Model-123")

            assert result == device
            assert mock_list_devices.call_args_list[0].kwargs == {
                "query": {"_id": "ABC-Model-123"}
            }
            assert mock_list_devices.call_args_list[1].kwargs == {
                "query": {"_id": {"$regex": ".*-123$"}}
            }

    def test_get_device_does_not_probe_direct_device_endpoint(self, client):
        """Test get_device avoids deployments that reject GET /devices/{id}."""
        with patch.object(client, "list_devices", return_value=[]) as mock_list_devices:
            with pytest.raises(GenieACSError, match="Device not found"):
                client.get_device("ABC-Model-123")

            assert mock_list_devices.call_count == 2

    def test_delete_device(self, client, mock_response):
        """Test delete_device succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.delete_device("ABC-Model-123")

    def test_count_devices(self, client, mock_response):
        """Test count_devices returns count."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(headers={"X-Total-Count": "42"})
            )

            result = client.count_devices()

            assert result == 42

    def test_count_devices_with_query(self, client, mock_response):
        """Test count_devices with query."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(headers={"X-Total-Count": "10"})
            )

            result = client.count_devices(query={"_tags": "test"})

            assert result == 10

    def test_count_devices_missing_header(self, client, mock_response):
        """Test count_devices returns 0 if header missing."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            result = client.count_devices()

            assert result == 0


# =============================================================================
# Task Operations Tests
# =============================================================================


class TestTaskOperations:
    """Tests for task operations."""

    def test_create_task(self, client, mock_response):
        """Test create_task returns result."""
        task_result = {"_id": "task123"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=task_result, text=json.dumps(task_result))
            )

            result = client.create_task("device1", {"name": "reboot"})

            assert result == task_result

    def test_create_task_logs_summary_without_parameter_values(
        self, client, mock_response, caplog
    ):
        """Task lifecycle logs should be short and credential-safe."""
        task_result = {"_id": "task123"}
        task = {
            "name": "setParameterValues",
            "parameterValues": [
                ["Device.PPP.Interface.1.Password", "secret-value", "xsd:string"]
            ],
        }

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=task_result, text=json.dumps(task_result))
            )

            with caplog.at_level("INFO", logger="app.services.genieacs_client"):
                result = client.create_task("device1", task)

        assert result == task_result
        assert "secret-value" not in caplog.text
        begin = next(
            record
            for record in caplog.records
            if record.__dict__.get("event") == "genieacs_task_create_begin"
        )
        complete = next(
            record
            for record in caplog.records
            if record.__dict__.get("event") == "genieacs_task_create_complete"
        )
        assert begin.__dict__["task_name"] == "setParameterValues"
        assert begin.__dict__["value_count"] == 1
        assert complete.__dict__["task_id"] == "task123"

    def test_create_task_empty_response(self, client, mock_response):
        """Test create_task handles empty response."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(text="")
            )

            result = client.create_task("device1", {"name": "reboot"})

            assert result == {}

    def test_create_task_with_connection_request_false(self, client, mock_response):
        """Test create_task with connection_request=False."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.create_task("device1", {"name": "reboot"}, connection_request=False)

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            assert call_args.kwargs["params"]["connection_request"] == "false"

    def test_create_task_captures_connection_request_error_from_reason_phrase(
        self, client, mock_response
    ):
        """Test create_task captures device offline error from HTTP reason phrase."""
        task_result = {"_id": "task123"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(
                    status_code=202,
                    json_data=task_result,
                    text=json.dumps(task_result),
                    reason_phrase="Device is offline",
                )
            )

            result = client.create_task("device1", {"name": "reboot"})

            assert result["_id"] == "task123"
            assert result["connectionRequestError"] == "Device is offline"

    def test_create_task_captures_connection_request_error_ehostunreach(
        self, client, mock_response
    ):
        """Test create_task captures EHOSTUNREACH error from HTTP reason phrase."""
        task_result = {"_id": "task123"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = mock_response(
                status_code=202,
                json_data=task_result,
                text=json.dumps(task_result),
                reason_phrase="Connection request error: connect EHOSTUNREACH 10.0.0.1:7547",
            )

            result = client.create_task("device1", {"name": "reboot"})

            assert result["connectionRequestError"] == (
                "Connection request error: connect EHOSTUNREACH 10.0.0.1:7547"
            )

    def test_create_task_preserves_existing_connection_request_error(
        self, client, mock_response
    ):
        """Test create_task doesn't overwrite connectionRequestError from JSON body."""
        task_result = {"_id": "task123", "connectionRequestError": "From JSON body"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(
                    status_code=202,
                    json_data=task_result,
                    text=json.dumps(task_result),
                    reason_phrase="Device is offline",
                )
            )

            result = client.create_task("device1", {"name": "reboot"})

            # Should keep the JSON body error, not overwrite with reason phrase
            assert result["connectionRequestError"] == "From JSON body"

    def test_create_task_no_error_on_success(self, client, mock_response):
        """Test create_task doesn't add connectionRequestError on clean success."""
        task_result = {"_id": "task123"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(
                    status_code=202,
                    json_data=task_result,
                    text=json.dumps(task_result),
                    reason_phrase="Accepted",
                )
            )

            result = client.create_task("device1", {"name": "reboot"})

            assert "connectionRequestError" not in result

    def test_create_task_reuses_matching_pending_task(self, client, mock_response):
        pending = [{"_id": "task123", "name": "reboot", "device": "device1"}]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=pending)
            )

            result = client.create_task("device1", {"name": "reboot"})

            assert result["_id"] == "task123"
            assert result["alreadyPending"] is True
            assert (
                mock_client.return_value.__enter__.return_value.request.call_count == 1
            )

    def test_create_task_replaces_pending_parameter_write(self, client, mock_response):
        pending = [
            {
                "_id": "old-task",
                "name": "setParameterValues",
                "device": "device1",
                "parameterValues": [
                    ["Device.PPP.Interface.1.Username", "old", "xsd:string"]
                ],
            }
        ]
        accepted = {"_id": "new-task"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.side_effect = [
                mock_response(json_data=pending),
                mock_response(),
                mock_response(json_data=accepted, text=json.dumps(accepted)),
            ]

            result = client.set_parameter_values(
                "device1",
                {"Device.PPP.Interface.1.Username": "new"},
            )

            assert result["_id"] == "new-task"
            calls = (
                mock_client.return_value.__enter__.return_value.request.call_args_list
            )
            assert calls[1].args[0] == "DELETE"
            assert calls[2].args[0] == "POST"

    def test_create_task_deletes_stale_pending_tasks_before_enqueue(
        self, client, mock_response
    ):
        pending = [
            {
                "_id": "old-task",
                "name": "refreshObject",
                "device": "device1",
                "objectName": "Device.WiFi",
                "timestamp": "2024-01-01T00:00:00Z",
            }
        ]
        accepted = {"_id": "new-task"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.side_effect = [
                mock_response(json_data=pending),
                mock_response(),
                mock_response(json_data=accepted, text=json.dumps(accepted)),
            ]

            result = client.create_task(
                "device1",
                {"name": "reboot"},
            )

            assert result["_id"] == "new-task"
            calls = (
                mock_client.return_value.__enter__.return_value.request.call_args_list
            )
            assert calls[1].args[0] == "DELETE"
            assert calls[2].args[0] == "POST"

    def test_create_task_rejects_when_pending_limit_is_reached(
        self, client, mock_response
    ):
        pending = [
            {"_id": f"task-{idx}", "name": "reboot", "device": "device1"}
            for idx in range(3)
        ]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=pending)
            )

            with pytest.raises(GenieACSTaskRejectedError, match="already has 3"):
                client.create_task(
                    "device1",
                    {"name": "factoryReset"},
                    max_pending_tasks=3,
                )

            calls = (
                mock_client.return_value.__enter__.return_value.request.call_args_list
            )
            assert len(calls) == 1
            assert calls[0].args[0] == "GET"

    def test_create_task_dedupe_runs_before_pending_limit(self, client, mock_response):
        pending = [
            {"_id": "existing", "name": "reboot", "device": "device1"},
            {"_id": "other-1", "name": "factoryReset", "device": "device1"},
            {"_id": "other-2", "name": "getParameterValues", "device": "device1"},
        ]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=pending)
            )

            result = client.create_task(
                "device1",
                {"name": "reboot"},
                max_pending_tasks=3,
            )

            assert result["_id"] == "existing"
            assert result["alreadyPending"] is True
            assert (
                mock_client.return_value.__enter__.return_value.request.call_count == 1
            )

    def test_inform_safe_mode_rejects_refresh_when_device_has_backlog(
        self, client, mock_response
    ):
        pending = [
            {
                "_id": "existing",
                "name": "setParameterValues",
                "device": "device1",
                "timestamp": "2999-01-01T00:00:00Z",
            }
        ]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=pending)
            )

            with pytest.raises(GenieACSTaskRejectedError, match="Inform-safe mode"):
                client.refresh_object("device1", "Device.WiFi.")

            assert (
                mock_client.return_value.__enter__.return_value.request.call_count == 1
            )

    def test_inform_safe_mode_rejects_read_when_device_has_backlog(
        self, client, mock_response
    ):
        pending = [
            {
                "_id": "existing",
                "name": "setParameterValues",
                "device": "device1",
                "timestamp": "2999-01-01T00:00:00Z",
            }
        ]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=pending)
            )

            with pytest.raises(GenieACSTaskRejectedError, match="Inform-safe mode"):
                client.get_parameter_values(
                    "device1",
                    ["Device.DeviceInfo.SerialNumber"],
                )

            assert (
                mock_client.return_value.__enter__.return_value.request.call_count == 1
            )

    def test_inform_safe_mode_allows_explicit_read_override(
        self, client, mock_response
    ):
        pending = [
            {
                "_id": "existing",
                "name": "setParameterValues",
                "device": "device1",
                "timestamp": "2999-01-01T00:00:00Z",
            }
        ]
        accepted = {"_id": "read-task"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.side_effect = [
                mock_response(json_data=pending),
                mock_response(json_data=accepted, text=json.dumps(accepted)),
            ]

            result = client.get_parameter_values(
                "device1",
                ["Device.DeviceInfo.SerialNumber"],
                allow_when_pending=True,
            )

            assert result["_id"] == "read-task"
            calls = (
                mock_client.return_value.__enter__.return_value.request.call_args_list
            )
            assert calls[0].args[0] == "GET"
            assert calls[1].args[0] == "POST"

    def test_inform_safe_mode_still_allows_config_write_with_backlog(
        self, client, mock_response
    ):
        pending = [
            {
                "_id": "existing",
                "name": "reboot",
                "device": "device1",
                "timestamp": "2999-01-01T00:00:00Z",
            }
        ]
        accepted = {"_id": "write-task"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.side_effect = [
                mock_response(json_data=pending),
                mock_response(json_data=accepted, text=json.dumps(accepted)),
            ]

            result = client.set_parameter_values(
                "device1",
                {"Device.WiFi.SSID.1.SSID": "DotMac"},
            )

            assert result["_id"] == "write-task"
            calls = (
                mock_client.return_value.__enter__.return_value.request.call_args_list
            )
            assert calls[0].args[0] == "GET"
            assert calls[1].args[0] == "POST"

    def test_refresh_object_rejects_root_refresh_by_default(self, client):
        with patch("httpx.Client") as mock_client:
            with pytest.raises(GenieACSTaskRejectedError, match="Broad root"):
                client.refresh_object("device1", "Device.")

            assert (
                mock_client.return_value.__enter__.return_value.request.call_count == 0
            )

    def test_refresh_object_allows_root_refresh_when_explicit(
        self, client, mock_response
    ):
        accepted = {"_id": "root-refresh"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.side_effect = [
                mock_response(json_data=[]),
                mock_response(json_data=accepted, text=json.dumps(accepted)),
            ]

            result = client.refresh_object(
                "device1",
                "Device.",
                allow_broad_refresh=True,
            )

            assert result["_id"] == "root-refresh"
            calls = (
                mock_client.return_value.__enter__.return_value.request.call_args_list
            )
            assert calls[0].args[0] == "GET"
            assert calls[1].args[0] == "POST"

    def test_get_parameter_values(self, client, mock_response):
        """Test get_parameter_values creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.get_parameter_values("device1", ["Device.DeviceInfo.SerialNumber"])

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["name"] == "getParameterValues"
            assert "parameterNames" in task

    def test_set_parameter_values(self, client, mock_response):
        """Test set_parameter_values creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.set_parameter_values("device1", {"Device.WiFi.SSID": "TestNetwork"})

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["name"] == "setParameterValues"
            assert "parameterValues" in task

    def test_set_parameter_values_types_boolean_enable_paths(
        self, client, mock_response
    ):
        """Boolean Enable paths must be sent as xsd:boolean for strict ONTs."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.set_parameter_values(
                "device1",
                {
                    "InternetGatewayDevice.LANDevice.1.WLANConfiguration.1.Enable": "true",
                    "InternetGatewayDevice.LANDevice.1.WLANConfiguration.1.SSID": "Dotmac-isp",
                    "InternetGatewayDevice.LANDevice.1.WLANConfiguration.1.BeaconType": (
                        "WPAand11i"
                    ),
                },
            )

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["parameterValues"] == [
                [
                    "InternetGatewayDevice.LANDevice.1.WLANConfiguration.1.Enable",
                    "true",
                    "xsd:boolean",
                ],
                [
                    "InternetGatewayDevice.LANDevice.1.WLANConfiguration.1.SSID",
                    "Dotmac-isp",
                    "xsd:string",
                ],
                [
                    "InternetGatewayDevice.LANDevice.1.WLANConfiguration.1.BeaconType",
                    "WPAand11i",
                    "xsd:string",
                ],
            ]

    def test_refresh_object(self, client, mock_response):
        """Test refresh_object creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.refresh_object("device1", "Device.WiFi.")

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["name"] == "refreshObject"
            assert task["objectName"] == "Device.WiFi"

    def test_reboot_device(self, client, mock_response):
        """Test reboot_device creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.reboot_device("device1")

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["name"] == "reboot"

    def test_factory_reset(self, client, mock_response):
        """Test factory_reset creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.factory_reset("device1")

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["name"] == "factoryReset"

    def test_create_task_and_wait_succeeds_after_task_is_consumed(
        self, client, mock_response
    ):
        """Synchronous UI tasks only succeed after GenieACS consumes them."""
        with (
            patch("httpx.Client") as mock_client,
            patch.object(
                client,
                "wait_for_task_completion",
                return_value=(True, "Task completed"),
            ) as wait_for_task,
            patch.object(client, "list_faults", return_value=[]),
        ):
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data={"_id": "task1", "name": "reboot"})
            )

            result = client.create_task_and_wait(
                "device1", {"name": "reboot"}, timeout_sec=5
            )

            assert result["_id"] == "task1"
            request_call = mock_client.return_value.__enter__.return_value.request
            assert request_call.call_args.kwargs["params"] == {
                "connection_request": "true"
            }
            wait_for_task.assert_called_once_with("device1", "task1", timeout_sec=5)

    def test_create_task_and_wait_deletes_and_fails_pending_task(self, client):
        """A task that remains pending is failure, not UI success."""
        with (
            patch.object(
                client,
                "create_task",
                return_value={"_id": "task1", "name": "factoryReset"},
            ),
            patch.object(
                client,
                "wait_for_task_completion",
                return_value=(False, "Task task1 did not complete within 1s"),
            ),
            patch.object(client, "list_faults", return_value=[]),
            patch.object(client, "delete_task") as delete_task,
        ):
            with pytest.raises(GenieACSError) as exc_info:
                client.create_task_and_wait(
                    "device1", {"name": "factoryReset"}, timeout_sec=1
                )

            assert "did not complete synchronously" in str(exc_info.value)
            delete_task.assert_called_once_with("task1")

    def test_factory_reset_and_wait_creates_synchronous_factory_reset(self, client):
        with patch.object(client, "create_task_and_wait") as create_task_and_wait:
            client.factory_reset_and_wait("device1", timeout_sec=5)

            create_task_and_wait.assert_called_once_with(
                "device1", {"name": "factoryReset"}, timeout_sec=5
            )

    def test_download(self, client, mock_response):
        """Test download creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.download(
                "device1", "1 Firmware Upgrade Image", "http://example.com/fw.bin"
            )

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["name"] == "download"
            assert task["fileType"] == "1 Firmware Upgrade Image"
            assert task["url"] == "http://example.com/fw.bin"

    def test_download_with_filename(self, client, mock_response):
        """Test download with filename creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.download(
                "device1",
                "1 Firmware Upgrade Image",
                "http://example.com/fw.bin",
                filename="fw.bin",
            )

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["filename"] == "fw.bin"

    def test_add_object(self, client, mock_response):
        """Test add_object creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.add_object("device1", "Device.NAT.PortMapping.")

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["name"] == "addObject"
            assert task["objectName"] == "Device.NAT.PortMapping"

    def test_refresh_object_does_not_queue_full_refresh_seed(
        self, client, mock_response
    ):
        """refreshObject should not queue the broken full-refresh provision first."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.refresh_object("device1", "InternetGatewayDevice.DeviceInfo.")

            request_calls = (
                mock_client.return_value.__enter__.return_value.request.call_args_list
            )
            post_calls = [call for call in request_calls if call.args[0] == "POST"]
            assert len(post_calls) == 1
            task = post_calls[0].kwargs["json"]
            assert task["name"] == "refreshObject"
            assert task["objectName"] == "InternetGatewayDevice.DeviceInfo"

    def test_delete_object(self, client, mock_response):
        """Test delete_object creates correct task."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            client.delete_object("device1", "Device.NAT.PortMapping.1.")

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            task = call_args.kwargs["json"]
            assert task["name"] == "deleteObject"
            assert task["objectName"] == "Device.NAT.PortMapping.1."

    def test_get_pending_tasks(self, client, mock_response):
        """Test get_pending_tasks returns tasks."""
        tasks = [{"_id": "task1"}, {"_id": "task2"}]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=tasks)
            )

            result = client.get_pending_tasks("device1")

            assert result == tasks

    def test_delete_task(self, client, mock_response):
        """Test delete_task succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.delete_task("task123")


# =============================================================================
# Preset Operations Tests
# =============================================================================


class TestPresetOperations:
    """Tests for preset operations."""

    def test_list_presets(self, client, mock_response):
        """Test list_presets returns presets."""
        presets = [{"_id": "preset1"}, {"_id": "preset2"}]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=presets)
            )

            result = client.list_presets()

            assert result == presets

    def test_list_presets_page_filters_before_remote_limit(self, client, mock_response):
        rows = [{"_id": "client[1]"}]
        with patch("httpx.Client") as mock_client:
            request = mock_client.return_value.__enter__.return_value.request
            request.return_value = mock_response(
                json_data=rows, headers={"total": "27"}
            )

            result, total = client.list_presets_page(
                search="client[1]", sort_dir="asc", limit=25, skip=25
            )

        assert result == rows
        assert total == 27
        params = request.call_args.kwargs["params"]
        assert params["limit"] == 25
        assert params["skip"] == 25
        assert json.loads(params["query"]) == {
            "_id": {"$regex": r"client\[1\]", "$options": "i"}
        }
        assert json.loads(params["sort"]) == {"_id": 1}

    def test_get_preset(self, client, mock_response):
        """Test get_preset returns preset."""
        preset = {"_id": "preset1", "channel": "default"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=preset)
            )

            result = client.get_preset("preset1")

            assert result == preset

    def test_create_preset(self, client, mock_response):
        """Test create_preset returns preset."""
        preset = {"_id": "new_preset", "channel": "bootstrap"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=preset, text=json.dumps(preset))
            )

            result = client.create_preset(preset)

            assert result == preset

    def test_create_preset_empty_response(self, client, mock_response):
        """Test create_preset handles empty response."""
        preset = {"_id": "new_preset", "channel": "bootstrap"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(text="")
            )

            result = client.create_preset(preset)

            assert result == preset

    def test_delete_preset(self, client, mock_response):
        """Test delete_preset succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.delete_preset("preset1")


# =============================================================================
# Provision Operations Tests
# =============================================================================


class TestProvisionOperations:
    """Tests for provision operations."""

    def test_list_provisions(self, client, mock_response):
        """Test list_provisions returns provisions."""
        provisions = [{"_id": "prov1"}, {"_id": "prov2"}]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=provisions)
            )

            result = client.list_provisions()

            assert result == provisions

    def test_list_provisions_page_requires_exact_total(self, client, mock_response):
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=[{"_id": "prov1"}])
            )
            with pytest.raises(GenieACSError, match="omitted total"):
                client.list_provisions_page(
                    search=None, sort_dir="desc", limit=25, skip=0
                )

    def test_get_provision(self, client, mock_response):
        """Test get_provision returns provision."""
        provision = {"_id": "prov1", "script": "const now = Date.now();"}

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=provision)
            )

            result = client.get_provision("prov1")

            assert result == provision

    def test_create_provision(self, client, mock_response):
        """Test create_provision succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.create_provision("prov1", "const now = Date.now();")

    def test_delete_provision(self, client, mock_response):
        """Test delete_provision succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.delete_provision("prov1")


# =============================================================================
# Fault Operations Tests
# =============================================================================


class TestFaultOperations:
    """Tests for fault operations."""

    def test_list_faults(self, client, mock_response):
        """Test list_faults returns faults."""
        faults = [{"_id": "fault1"}, {"_id": "fault2"}]

        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=faults)
            )

            result = client.list_faults()

            assert result == faults

    def test_list_faults_with_device_id(self, client, mock_response):
        """Test list_faults with device filter."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response(json_data=[])
            )

            client.list_faults(device_id="device1")

            call_args = (
                mock_client.return_value.__enter__.return_value.request.call_args
            )
            assert "params" in call_args.kwargs
            assert "query" in call_args.kwargs["params"]

    def test_delete_fault(self, client, mock_response):
        """Test delete_fault succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.delete_fault("fault1")

    def test_retry_fault(self, client, mock_response):
        """Test retry_fault succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.retry_fault("fault1")


# =============================================================================
# Tag Operations Tests
# =============================================================================


class TestTagOperations:
    """Tests for tag operations."""

    def test_add_tag(self, client, mock_response):
        """Test add_tag succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.add_tag("device1", "production")

    def test_remove_tag(self, client, mock_response):
        """Test remove_tag succeeds."""
        with patch("httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.request.return_value = (
                mock_response()
            )

            # Should not raise
            client.remove_tag("device1", "production")


# =============================================================================
# Helper Method Tests
# =============================================================================


class TestHelperMethods:
    """Tests for helper methods."""

    def test_build_device_id(self, client):
        """Test build_device_id creates correct format."""
        device_id = client.build_device_id("001122", "RouterX", "SN123456")
        assert device_id == "001122-RouterX-SN123456"

    def test_parse_device_id(self, client):
        """Test parse_device_id extracts components."""
        oui, product_class, serial = client.parse_device_id("001122-RouterX-SN123456")
        assert oui == "001122"
        assert product_class == "RouterX"
        assert serial == "SN123456"

    def test_parse_device_id_invalid_format(self, client):
        """Test parse_device_id raises on invalid format."""
        with pytest.raises(ValueError) as exc_info:
            client.parse_device_id("invalid")

        assert "Invalid device ID format" in str(exc_info.value)

    def test_extract_parameter_value_simple(self, client):
        """Test extract_parameter_value for simple value."""
        device = {"Device": {"DeviceInfo": {"SerialNumber": {"_value": "SN123"}}}}
        value = client.extract_parameter_value(device, "Device.DeviceInfo.SerialNumber")
        assert value == "SN123"

    def test_extract_parameter_value_not_found(self, client):
        """Test extract_parameter_value returns None if not found."""
        device = {"Device": {}}
        value = client.extract_parameter_value(device, "Device.DeviceInfo.SerialNumber")
        assert value is None

    def test_extract_parameter_value_no_value_field(self, client):
        """Test extract_parameter_value returns dict if no _value field."""
        device = {"Device": {"DeviceInfo": {"Manufacturer": "TestCorp"}}}
        value = client.extract_parameter_value(device, "Device.DeviceInfo.Manufacturer")
        assert value == "TestCorp"

    def test_extract_parameter_value_non_dict_intermediate(self, client):
        """Test extract_parameter_value returns None for non-dict intermediate."""
        device = {"Device": "not_a_dict"}
        value = client.extract_parameter_value(device, "Device.DeviceInfo.SerialNumber")
        assert value is None
