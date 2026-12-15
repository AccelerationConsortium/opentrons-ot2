"""Integration tests for create_app() with with_robot_server=True.

Exercises _create_app_with_robot_server() end-to-end with all hardware and
external server boundaries mocked. Catches import errors, wiring mistakes, and
shutdown regressions for the in-process robot-server mode.

Boundaries:
  robot_server  — stubbed in conftest.py (Opentrons-internal, not on PyPI)
  uvicorn       — real package (test dep); Server.startup/main_loop/shutdown mocked to
                  avoid binding ports
  hardware      — mocked at API.build_hardware_controller
"""

import asyncio
import contextlib
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# These tests exercise the robot_server stub installed by tests/conftest.py.
# When the real robot_server package is installed the stub is absent and the
# mock-call assertions below would break, so skip the whole module.
_rs_app_mod = sys.modules.get("robot_server.app")
if _rs_app_mod is None or not isinstance(getattr(_rs_app_mod, "app", None), MagicMock):
    pytest.skip("real robot_server installed; stub-based tests skipped", allow_module_level=True)

from unitelabs.opentrons_ot2 import ROBOT_SERVER_IMAGES_DIRECTORY_ENV, OpentronsOt2Config, create_app
from unitelabs.opentrons_ot2.features import CalibrationFeature, MotionControlFeature, PipetteFeature
from unitelabs.opentrons_ot2.io import HardwareProxy


_CONFIG = OpentronsOt2Config(use_simulator=False, with_robot_server=True, robot_server_uds="/run/aiohttp.sock")


@pytest.fixture(autouse=True)
def _clear_images_directory_env(monkeypatch):
    """Start each test without OT_ROBOT_SERVER_images_directory set, in any case."""
    monkeypatch.delenv(ROBOT_SERVER_IMAGES_DIRECTORY_ENV, raising=False)
    monkeypatch.delenv(ROBOT_SERVER_IMAGES_DIRECTORY_ENV.upper(), raising=False)


@pytest.fixture(autouse=True)
def _reset_robot_server_stubs():
    """Reset robot_server stub call counts between tests."""
    sys.modules["robot_server.hardware"]._hw_api_accessor.reset_mock()
    sys.modules["robot_server.hardware"]._init_task_accessor.reset_mock()
    sys.modules["robot_server.app"].app.reset_mock()
    sys.modules["robot_server.runs.dependencies"].start_light_control_task.reset_mock()
    sys.modules["robot_server.runs.dependencies"].mark_light_control_startup_finished.reset_mock()


@contextlib.asynccontextmanager
async def _run(config=_CONFIG, module_ports=None):
    """Run create_app(with_robot_server=True) with all external deps mocked.

    Yields a namespace with:
      api          — mock returned by API.build_hardware_controller
      registered   — list of features registered on the connector
      uv_server    — mock uvicorn.Server instance
    """
    mock_api = AsyncMock()
    mock_uv_server = MagicMock()
    mock_uv_server.startup = AsyncMock()
    mock_uv_server.main_loop = AsyncMock()
    mock_uv_server.shutdown = AsyncMock()
    mock_uv_server.should_exit = False
    mock_connector = MagicMock()
    registered = []
    mock_connector.register.side_effect = registered.append

    with (
        patch(
            "opentrons.hardware_control.API.build_hardware_controller",
            new_callable=AsyncMock,
            return_value=mock_api,
        ),
        patch("unitelabs.opentrons_ot2.OT2MotionController.from_api", return_value=MagicMock()),
        patch("unitelabs.opentrons_ot2.scan_module_ports", return_value=module_ports or {}),
        patch("unitelabs.opentrons_ot2.Connector", return_value=mock_connector),
        patch("uvicorn.Server", return_value=mock_uv_server),
        patch("uvicorn.Config"),
    ):
        gen = create_app(config)
        await gen.__anext__()
        await asyncio.sleep(0)  # let the uvicorn task be scheduled

        class _Result:
            pass

        result = _Result()
        result.api = mock_api
        result.registered = registered
        result.uv_server = mock_uv_server

        yield result

        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()


# ── import coverage ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_no_import_errors():
    """All deferred imports in _create_app_with_robot_server resolve without error.

    This test will fail with ModuleNotFoundError if any import inside the
    function is missing from the test environment or not stubbed in conftest.
    """
    async with _run():
        pass


# ── hardware init ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_hardware_built_on_configured_port():
    """API.build_hardware_controller is awaited once with the configured serial port."""
    with (
        patch(
            "opentrons.hardware_control.API.build_hardware_controller",
            new_callable=AsyncMock,
            return_value=AsyncMock(),
        ) as mock_build,
        patch("unitelabs.opentrons_ot2.OT2MotionController.from_api", return_value=MagicMock()),
        patch("unitelabs.opentrons_ot2.scan_module_ports", return_value={}),
        patch("unitelabs.opentrons_ot2.Connector", return_value=MagicMock()),
        patch(
            "uvicorn.Server",
            return_value=MagicMock(startup=AsyncMock(), main_loop=AsyncMock(), shutdown=AsyncMock(), should_exit=False),
        ),
        patch("uvicorn.Config"),
    ):
        gen = create_app(_CONFIG)
        await gen.__anext__()
        mock_build.assert_awaited_once_with(port=_CONFIG.serial_port)
        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()


# ── app.state pre-population ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_app_state_receives_init_task():
    """_init_task_accessor.set_on is called once with a completed asyncio.Task."""
    rs_hw = sys.modules["robot_server.hardware"]
    async with _run():
        rs_hw._init_task_accessor.set_on.assert_called_once()
        _, task_arg = rs_hw._init_task_accessor.set_on.call_args[0]
        assert isinstance(task_arg, asyncio.Task)
        assert task_arg.done()


@pytest.mark.asyncio
async def test_app_state_receives_hardware_proxy():
    """_hw_api_accessor.set_on is called once with a HardwareProxy instance."""
    rs_hw = sys.modules["robot_server.hardware"]
    async with _run():
        rs_hw._hw_api_accessor.set_on.assert_called_once()
        _, proxy_arg = rs_hw._hw_api_accessor.set_on.call_args[0]
        assert isinstance(proxy_arg, HardwareProxy)


# ── uvicorn startup ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_uvicorn_configured_on_unix_socket():
    """uvicorn.Config is constructed with the configured robot_server_uds socket path."""
    with (
        patch("uvicorn.Config") as mock_cfg,
        patch(
            "opentrons.hardware_control.API.build_hardware_controller",
            new_callable=AsyncMock,
            return_value=AsyncMock(),
        ),
        patch("unitelabs.opentrons_ot2.OT2MotionController.from_api", return_value=MagicMock()),
        patch("unitelabs.opentrons_ot2.scan_module_ports", return_value={}),
        patch("unitelabs.opentrons_ot2.Connector", return_value=MagicMock()),
        patch(
            "uvicorn.Server",
            return_value=MagicMock(startup=AsyncMock(), main_loop=AsyncMock(), shutdown=AsyncMock(), should_exit=False),
        ),
    ):
        gen = create_app(_CONFIG)
        await gen.__anext__()
        _, kwargs = mock_cfg.call_args
        assert kwargs["uds"] == _CONFIG.robot_server_uds
        with contextlib.suppress(StopAsyncIteration):
            await gen.__anext__()


@pytest.mark.asyncio
async def test_uvicorn_startup_and_main_loop_started():
    """uvicorn.Server.startup is awaited, then main_loop is used for the background task.

    serve() is deliberately not called: it is split into startup() -> main_loop() so the
    light-control callbacks below can run in between, once startup() (which runs the ASGI
    lifespan, including the task runner they depend on) has completed.
    """
    async with _run() as r:
        r.uv_server.startup.assert_awaited_once()
        r.uv_server.main_loop.assert_called_once()


@pytest.mark.asyncio
async def test_robot_server_startup_failure_raises(tmp_path, monkeypatch):
    """A failed robot-server lifespan startup raises a clear error instead of continuing.

    The connector's temporary images directory is removed on the way out.
    """
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", None)

    async def _failed_startup():
        # What uvicorn does when the ASGI lifespan reports startup failure.
        mock_uv_server.should_exit = True

    mock_uv_server = MagicMock()
    mock_uv_server.should_exit = False
    mock_uv_server.startup = AsyncMock(side_effect=_failed_startup)

    with (
        patch("opentrons.hardware_control.API.build_hardware_controller", new_callable=AsyncMock),
        patch("unitelabs.opentrons_ot2.OT2MotionController.from_api", return_value=MagicMock()),
        patch("uvicorn.Server", return_value=mock_uv_server),
        patch("uvicorn.Config"),
        pytest.raises(RuntimeError, match="robot-server failed to start"),
    ):
        await create_app(_CONFIG).__anext__()

    deps = sys.modules["robot_server.runs.dependencies"]
    deps.start_light_control_task.assert_not_awaited()
    assert ROBOT_SERVER_IMAGES_DIRECTORY_ENV not in os.environ
    assert list(tmp_path.iterdir()) == []


# ── images directory ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_configured_images_directory_is_passed_to_robot_server():
    """robot_server_images_directory reaches robot-server through its environment variable."""
    config = OpentronsOt2Config(
        use_simulator=False, with_robot_server=True, robot_server_images_directory="/data/images"
    )
    async with _run(config):
        assert os.environ[ROBOT_SERVER_IMAGES_DIRECTORY_ENV] == "/data/images"


@pytest.mark.asyncio
async def test_images_directory_from_environment_is_kept(monkeypatch):
    """An images directory already set in the environment (e.g. by the systemd unit) wins."""
    monkeypatch.setenv(ROBOT_SERVER_IMAGES_DIRECTORY_ENV, "/from/environment")
    config = OpentronsOt2Config(
        use_simulator=False, with_robot_server=True, robot_server_images_directory="/data/images"
    )
    async with _run(config):
        assert os.environ[ROBOT_SERVER_IMAGES_DIRECTORY_ENV] == "/from/environment"
    assert os.environ[ROBOT_SERVER_IMAGES_DIRECTORY_ENV] == "/from/environment"


@pytest.mark.asyncio
async def test_images_directory_from_environment_in_other_case_is_kept(monkeypatch):
    """A differently-cased variable is left alone, and no second spelling is added.

    robot-server matches the name case-insensitively, so a second spelling could
    replace the one that was already set.
    """
    upper_case_name = ROBOT_SERVER_IMAGES_DIRECTORY_ENV.upper()
    monkeypatch.setenv(upper_case_name, "/from/environment")
    config = OpentronsOt2Config(
        use_simulator=False, with_robot_server=True, robot_server_images_directory="/data/images"
    )
    async with _run(config):
        assert os.environ[upper_case_name] == "/from/environment"
        assert ROBOT_SERVER_IMAGES_DIRECTORY_ENV not in os.environ


@pytest.mark.asyncio
async def test_unconfigured_images_directory_is_removed_on_shutdown(tmp_path, monkeypatch):
    """With no images directory configured, the connector's temporary one is gone after shutdown."""
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", None)

    async with _run():
        images_directory = Path(os.environ[ROBOT_SERVER_IMAGES_DIRECTORY_ENV])
        assert images_directory.parent == tmp_path
        assert list(tmp_path.iterdir()) == [images_directory]

    assert ROBOT_SERVER_IMAGES_DIRECTORY_ENV not in os.environ
    assert list(tmp_path.iterdir()) == []


# ── light control ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_light_control_started_after_hardware():
    """start_light_control_task is awaited with our HardwareProxy, not a fresh hardware object.

    Regression test: start_initializing_hardware()'s callback list (which normally does
    this) never runs when its own hardware-build step is skipped in favor of our
    pre-populated proxy, so this must be called explicitly instead.
    """
    deps = sys.modules["robot_server.runs.dependencies"]
    async with _run():
        deps.start_light_control_task.assert_awaited_once()
        _, proxy_arg = deps.start_light_control_task.call_args[0]
        assert isinstance(proxy_arg, HardwareProxy)


@pytest.mark.asyncio
async def test_light_control_startup_marked_finished():
    """mark_light_control_startup_finished is awaited once, completing light-control setup."""
    deps = sys.modules["robot_server.runs.dependencies"]
    async with _run():
        deps.mark_light_control_startup_finished.assert_awaited_once()


# ── feature registration ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_core_features_registered():
    """MotionControlFeature, PipetteFeature, CalibrationFeature are always registered."""
    async with _run() as r:
        types_ = [type(f) for f in r.registered]
        assert MotionControlFeature in types_
        assert PipetteFeature in types_
        assert CalibrationFeature in types_


# ── shutdown ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_shutdown_stops_uvicorn():
    """uv_server.should_exit is set to True on shutdown."""
    async with _run() as r:
        pass  # context exit triggers shutdown
    assert r.uv_server.should_exit is True


@pytest.mark.asyncio
async def test_shutdown_disconnects_hardware():
    """real_api.clean_up is awaited on shutdown."""
    async with _run() as r:
        pass
    r.api.clean_up.assert_awaited_once()
