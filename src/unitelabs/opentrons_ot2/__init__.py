import asyncio
import collections.abc
import contextlib
import dataclasses
import logging
import os
import sys
import tempfile
from importlib.metadata import version

from unitelabs.cdk import Connector, ConnectorBaseConfig, SiLAServerConfig

from .features import (
    CalibrationFeature,
    HeaterShakerFeature,
    MagneticModuleFeature,
    MotionControlFeature,
    PipetteFeature,
    TemperatureModuleFeature,
    ThermocyclerFeature,
)
from .io import (
    HardwareProxy,
    HeaterShakerController,
    MagneticModuleController,
    OT2MotionController,
    TemperatureModuleController,
    ThermocyclerController,
    scan_module_ports,
)

log = logging.getLogger(__name__)

__version__ = version("unitelabs-opentrons-ot2")

# robot-server's settings variable for its images directory, spelled the way Opentrons'
# systemd units spell it. robot-server matches the name case-insensitively.
ROBOT_SERVER_IMAGES_DIRECTORY_ENV = "OT_ROBOT_SERVER_images_directory"


@dataclasses.dataclass
class OpentronsOt2Config(ConnectorBaseConfig):
    """Configuration for the Opentrons OT-2 connector."""

    use_simulator: bool = True
    """Whether to use the simulator backend instead of real hardware."""

    serial_port: str = "/dev/ttyAMA0"
    """Serial port for the Smoothie controller."""

    with_robot_server: bool = False
    """Run the opentrons HTTP robot-server in the same process, sharing one HardwareControlAPI.

    When True, the connector builds a HardwareControlAPI (real or simulated depending on
    ``use_simulator``), wraps it in HardwareProxy, and starts the robot-server FastAPI app
    alongside the SiLA2 gRPC server. Both share a single asyncio.Lock so serial commands
    cannot interleave.

    Requires the opentrons robot_server package to be installed.
    """

    lock_timeout_s: float | None = None
    """Seconds to wait to acquire the hardware serial-port lock before raising an error.

    When with_robot_server=True, the SiLA2 gRPC server and robot_server share a single
    asyncio.Lock. If robot_server holds the lock longer than this, the SiLA2 command
    raises a descriptive TimeoutError rather than hanging until the gRPC deadline expires.
    None (the default) means wait indefinitely — the gRPC client deadline governs instead.
    """

    robot_server_uds: str = "/run/aiohttp.sock"
    """Unix domain socket path for the opentrons HTTP API when with_robot_server=True.

    Used on the OT-2 where nginx proxies external port 31950 to this socket.
    Ignored when robot_server_tcp_port is set.
    """

    robot_server_tcp_port: int | None = None
    """TCP port for the opentrons HTTP API when with_robot_server=True.

    When set, uvicorn binds to 127.0.0.1 on this port instead of robot_server_uds.
    Useful for simulator/testing environments where a Unix socket is not needed.
    """

    robot_server_images_directory: str | None = None
    """Directory where robot-server stores captured images when with_robot_server=True.

    On the robot this is normally left unset: robot/sila2-connector.service sets
    ``OT_ROBOT_SERVER_images_directory=/data/images``, and a value of that variable
    already in the environment, in any case, takes precedence. When neither is set, the
    connector gives robot-server a temporary directory and removes it on shutdown.
    Without that, robot-server creates a new temporary directory on every start and
    never removes it.
    """

    sila_server: SiLAServerConfig = dataclasses.field(
        default_factory=lambda: SiLAServerConfig(
            name="Opentrons OT-2",
            type="LiquidHandler",
            description="SiLA2 connector for Opentrons OT-2 motion and GPIO control",
            version=str(__version__),
            vendor_url="https://opentrons.com/",
        )
    )


async def create_app(config: OpentronsOt2Config) -> collections.abc.AsyncGenerator[Connector, None]:
    """
    Create the connector application.

    When ``config.with_robot_server`` is False (the default / simulator mode) this starts
    only the SiLA2 gRPC server.

    When ``config.with_robot_server`` is True this starts *both* the SiLA2 gRPC server
    and the opentrons HTTP robot-server in the same process, sharing one
    ``HardwareControlAPI`` via ``HardwareProxy``.  The HTTP API is served on
    ``config.robot_server_uds`` (default ``/run/aiohttp.sock``), which nginx on the OT-2
    proxies to TCP port 31950.  This replaces the stock ``opentrons-robot-server`` systemd
    service, which must be disabled before deployment.

    See ``_create_app_with_robot_server`` for the in-process HTTP server startup details.
    """
    log.info(
        "Starting Opentrons OT-2 connector v%s (simulate=%s, port=%s)",
        __version__,
        config.use_simulator,
        config.serial_port,
    )
    _restore_library_path_for_child_processes()

    if config.with_robot_server:
        with _robot_server_images_directory(config):
            async for connector in _create_app_with_robot_server(config):
                yield connector
        return

    motion_controller = await OT2MotionController.build(
        port=config.serial_port,
        simulate=config.use_simulator,
        lock_timeout_s=config.lock_timeout_s,
    )

    app = Connector(config)
    app.register(MotionControlFeature(motion_controller))
    app.register(PipetteFeature(motion_controller))
    app.register(CalibrationFeature(motion_controller))

    if not config.use_simulator:
        module_ports = scan_module_ports()
        module_controllers = []

        if "heater_shaker" in module_ports:
            hs = await HeaterShakerController.build(port=module_ports["heater_shaker"])
            app.register(HeaterShakerFeature(hs))
            module_controllers.append(hs)

        if "thermocycler" in module_ports:
            tc = await ThermocyclerController.build(port=module_ports["thermocycler"])
            app.register(ThermocyclerFeature(tc))
            module_controllers.append(tc)

        if "temperature" in module_ports:
            temp = await TemperatureModuleController.build(port=module_ports["temperature"])
            app.register(TemperatureModuleFeature(temp))
            module_controllers.append(temp)

        if "magnetic" in module_ports:
            mag = await MagneticModuleController.build(port=module_ports["magnetic"])
            app.register(MagneticModuleFeature(mag))
            module_controllers.append(mag)
    else:
        module_controllers = []

    log.info(
        "SiLA server listening on %s:%d",
        config.sila_server.hostname,
        config.sila_server.port,
    )

    yield app

    for mc in module_controllers:
        await mc.disconnect()
    await motion_controller.disconnect()


def _restore_library_path_for_child_processes() -> None:
    """
    Put back the LD_LIBRARY_PATH the connector was started with, in a PyInstaller build.

    PyInstaller's bootloader points LD_LIBRARY_PATH at the bundle so the connector finds
    its own libraries, and saves the original value in LD_LIBRARY_PATH_ORIG. Programs the
    connector starts inherit the bundle's path, so system tools that robot-server runs
    load the bundle's libraries instead of their own. On the OT-2, hostnamectl then fails
    on the bundled libcrypto (``OPENSSL_3.4.0 not found``) and GET /health returns 500.

    The dynamic loader only reads LD_LIBRARY_PATH when a process starts, so changing it
    here doesn't affect the libraries the connector itself loads.
    """
    if not getattr(sys, "frozen", False):
        return
    original = os.environ.get("LD_LIBRARY_PATH_ORIG")
    if original is None:
        os.environ.pop("LD_LIBRARY_PATH", None)
    else:
        os.environ["LD_LIBRARY_PATH"] = original


@contextlib.contextmanager
def _robot_server_images_directory(config: OpentronsOt2Config) -> collections.abc.Iterator[None]:
    """
    Make sure robot-server has an images directory for as long as it runs.

    If robot-server's images directory isn't set, it makes a new temporary directory on
    every start and never removes it. When the connector's TMPDIR was on the SD card,
    those piled up until the directory hit ext4's subdirectory limit and every start
    failed.

    A value already in the environment, in any case, is left alone: robot-server matches
    the name case-insensitively, and whichever spelling was added last would win.
    Otherwise this uses ``config.robot_server_images_directory``, or a temporary
    directory that's removed when the context exits.
    """
    already_set = [name for name in os.environ if name.lower() == ROBOT_SERVER_IMAGES_DIRECTORY_ENV.lower()]
    if already_set:
        log.info("robot-server images directory: %s (from %s)", os.environ[already_set[0]], already_set[0])
        yield
        return

    if config.robot_server_images_directory is not None:
        os.environ[ROBOT_SERVER_IMAGES_DIRECTORY_ENV] = config.robot_server_images_directory
        log.info("robot-server images directory: %s", config.robot_server_images_directory)
        yield
        return

    with tempfile.TemporaryDirectory(prefix="sila2-ot2-robot-server-images-") as images_directory:
        os.environ[ROBOT_SERVER_IMAGES_DIRECTORY_ENV] = images_directory
        log.info("robot-server images directory: %s (temporary)", images_directory)
        try:
            yield
        finally:
            del os.environ[ROBOT_SERVER_IMAGES_DIRECTORY_ENV]


async def _create_app_with_robot_server(
    config: OpentronsOt2Config,
) -> collections.abc.AsyncGenerator[Connector, None]:
    """
    Start both the SiLA2 gRPC server and the opentrons HTTP robot-server in one process.

    Startup sequence
    ----------------
    1. ``API.build_hardware_controller`` opens ``/dev/ttyAMA0`` once.
    2. ``HardwareProxy`` wraps it with an ``asyncio.Lock`` — every serial command from
       either server acquires this lock, preventing interleaved writes.
    3. **App-state pre-population**: before uvicorn starts its lifespan, we set
       ``_init_task_accessor`` to a completed noop task and ``_hw_api_accessor`` to our
       proxy on ``robot_server_app.state``.  This causes ``start_initializing_hardware()``
       (called in the lifespan) to skip its own hardware init (it only acts when the task
       is ``None``), so the serial port is never opened a second time.
    4. That same skip also silently drops ``start_initializing_hardware()``'s startup
       callbacks -- notably ``start_light_control_task``/``mark_light_control_startup_finished``
       -- since they only ever run from inside the hardware-build routine we bypassed.
       We call ``uv_server.startup()`` directly (instead of ``uv_server.serve()``), which
       runs the ASGI lifespan startup (task runner, persistence, etc. -- everything
       ``_lifespan()`` does except the now-skipped hardware build) and binds the socket,
       then invoke those two callbacks ourselves against our own ``proxy`` before starting
       ``uv_server.main_loop()``. Without this, any endpoint needing the light controller
       (e.g. ``POST /runs``) permanently 503s with ``HardwareNotYetInitialized``.
    5. uvicorn serves ``robot_server_app`` on ``config.robot_server_uds`` (a Unix domain
       socket).  nginx on the OT-2 proxies TCP 31950 → that socket.
    6. The SiLA2 ``Connector`` is built and yielded; modules are registered as found.

    Deferred imports
    ----------------
    ``robot_server`` is not on PyPI -- only in the Opentrons monorepo on GitHub, bundled
    into the connector executable from git at build time (alongside a fixed, matched
    fastapi/pydantic set -- see Dockerfile.build's comments for why) rather than relying
    on whatever's installed on any given robot's system Python. All imports from it are
    deferred to this function so that the rest of the package can be imported in a dev
    environment without robot-server installed.
    """
    import uvicorn
    from opentrons.hardware_control import API

    # Set environment variables the robot-server expects before importing it.
    # RUNNING_ON_PI enables real GPIO/hardware paths; OT_SMOOTHIE_ID identifies the port.
    # Only set these for real hardware — setting RUNNING_ON_PI=true in simulator mode
    # causes the opentrons library to attempt Pi-specific hardware init that hangs in CI.
    if not config.use_simulator:
        os.environ.setdefault("RUNNING_ON_PI", "true")
        os.environ.setdefault("OT_SMOOTHIE_ID", "AMA")

    from robot_server.hardware import _hw_api_accessor, _init_task_accessor  # type: ignore[import]
    from robot_server.app import app as robot_server_app  # type: ignore[import]
    from robot_server.runs.dependencies import (  # type: ignore[import]
        mark_light_control_startup_finished,
        start_light_control_task,
    )

    if config.use_simulator:
        log.info("Building shared HardwareControlAPI (simulator)")
        shared_hardware = await API.build_hardware_simulator()
    else:
        log.info("Building shared HardwareControlAPI on %s", config.serial_port)
        shared_hardware = await API.build_hardware_controller(port=config.serial_port)

    shared_lock = asyncio.Lock()
    proxy = HardwareProxy(shared_hardware, lock=shared_lock, lock_timeout_s=config.lock_timeout_s)
    motion_controller = OT2MotionController.from_api(
        shared_hardware, lock=shared_lock, lock_timeout_s=config.lock_timeout_s
    )

    # Pre-populate robot_server app state before uvicorn starts its lifespan.
    # start_initializing_hardware() skips hardware init when initialize_task is not None,
    # so setting it here prevents robot_server from opening /dev/ttyAMA0 a second time.
    async def _noop() -> None:
        pass

    init_task: asyncio.Task[None] = asyncio.create_task(_noop())
    await init_task  # ensure .done() is True before lifespan reads it
    _init_task_accessor.set_on(robot_server_app.state, init_task)
    _hw_api_accessor.set_on(robot_server_app.state, proxy)

    # Start robot_server on either a TCP port (simulator/test) or a Unix domain socket
    # (production OT-2, where nginx proxies external port 31950 to the socket).
    if config.robot_server_tcp_port is not None:
        uv_config = uvicorn.Config(
            robot_server_app,
            host="127.0.0.1",
            port=config.robot_server_tcp_port,
            ws="wsproto",
            loop="none",
            log_level="info",
        )
        log.info("robot-server starting on 127.0.0.1:%d", config.robot_server_tcp_port)
    else:
        uv_config = uvicorn.Config(
            robot_server_app,
            uds=config.robot_server_uds,
            ws="wsproto",
            loop="none",
            log_level="info",
        )
    uv_server = uvicorn.Server(uv_config)

    # uvicorn.Server.serve() is just startup() -> main_loop() -> shutdown(), but it also
    # does two things first that startup() itself assumes are already done: loading the
    # config and constructing self.lifespan (config.lifespan_class(config)) -- normally
    # done inside serve()'s own body, which we bypass here to run the light-control
    # callbacks in between startup() and main_loop().
    if not uv_config.loaded:
        uv_config.load()
    uv_server.lifespan = uv_config.lifespan_class(uv_config)

    # startup() runs the ASGI lifespan (task runner, persistence, etc. -- see docstring
    # point 4 above) and binds the socket, which is the first moment those callbacks' own
    # dependencies (namely the task runner) are guaranteed ready.
    await uv_server.startup()
    # When robot-server's lifespan startup fails, uvicorn logs the traceback and sets
    # should_exit instead of raising. Without this check we'd fail a few lines later
    # with "Task runner was not initialized", which hides the real cause.
    if uv_server.should_exit:
        msg = "robot-server failed to start. See the 'Application startup failed' traceback above."
        raise RuntimeError(msg)
    await start_light_control_task(robot_server_app.state, proxy)
    await mark_light_control_startup_finished(robot_server_app.state, proxy)
    robot_server_task = asyncio.create_task(uv_server.main_loop())
    if config.robot_server_tcp_port is None:
        log.info("robot-server starting on %s", config.robot_server_uds)

    # Build SiLA connector. Motion/pipette/calibration features share the motion
    # controller; module features wrap the shared hardware's attached modules (below).
    connector = Connector(config)
    connector.register(MotionControlFeature(motion_controller))
    connector.register(PipetteFeature(motion_controller))
    connector.register(CalibrationFeature(motion_controller))

    # Modules are owned by the shared HardwareControlAPI, which opened their serial
    # ports during build_hardware_controller() (an initial scan runs synchronously,
    # so attached_modules is already populated here). Wrap those same module objects
    # rather than opening the ttys a second time — each module's own poller serialises
    # concurrent callers, so SiLA and the HTTP /modules API cannot collide on the wire.
    from opentrons.hardware_control.modules.types import ModuleType

    module_factories = {
        ModuleType.HEATER_SHAKER: (HeaterShakerController, HeaterShakerFeature),
        ModuleType.THERMOCYCLER: (ThermocyclerController, ThermocyclerFeature),
        ModuleType.TEMPERATURE: (TemperatureModuleController, TemperatureModuleFeature),
        ModuleType.MAGNETIC: (MagneticModuleController, MagneticModuleFeature),
    }

    for module in shared_hardware.attached_modules:
        factory = module_factories.get(module.MODULE_TYPE)
        if factory is None:
            log.info("Skipping unsupported module type %s", module.MODULE_TYPE.name)
            continue
        controller_cls, feature_cls = factory
        connector.register(feature_cls(controller_cls.from_module(module)))
        log.info("Registered SiLA feature for module %s", module.MODULE_TYPE.name)

    log.info(
        "SiLA server listening on %s:%d",
        config.sila_server.hostname,
        config.sila_server.port,
    )

    yield connector

    # Shutdown robot_server gracefully. main_loop() (unlike serve()) only exits the
    # polling loop -- it does not close listeners or run the lifespan shutdown, so we
    # call shutdown() ourselves afterward, mirroring what serve() would have done.
    uv_server.should_exit = True
    await asyncio.gather(robot_server_task, return_exceptions=True)
    await uv_server.shutdown()

    # The shared HardwareControlAPI owns the modules it attached, so its clean_up()
    # closes their serial ports — the module-backed controllers do not own them.
    await shared_hardware.clean_up()
