# Opentrons OT-2

A SiLA2 connector for the Opentrons OT-2 liquid handling robot that also replaces the
standard Opentrons robot-server HTTP API. Both servers share a single hardware driver
instance so they cannot conflict over the serial port.

> [!WARNING]
> **Robots deployed with the old installer (`deploy_executable.sh` /
> `install_connector_service.sh`, v0.6.0 and earlier) can wear out their SD card.**
> When the connector fails to start, the old systemd unit restarts it every 5 seconds,
> and each start unpacks ~80 MB onto the SD card. One OT-2 ran ~30,000 starts in a
> month (~2.4 TB written) and stopped booting.
>
> **Check a robot** deployed that way:
>
> ```sh
> ssh root@<host> 'systemctl show -p NRestarts --value sila2-connector; ls /var/sila2_ot2/tmp | wc -l'
> ```
>
> A restart count above 0, or more than a handful of entries in `tmp`, means it's
> affected. **Fix:** redeploy with `sh scripts/deploy.sh <host>` from a current checkout.
> Old checkouts can't deploy current releases: the old `deploy_executable.sh` stops with
> "connector binary not found" before touching the robot. See
> [`sd_card_wear_plan.md`](sd_card_wear_plan.md) for the details.

## Architecture

This project runs two servers in the same process when deployed to a real OT-2:

| Server | Protocol | Port | Purpose |
|--------|----------|------|---------|
| SiLA2 connector | gRPC | 50051 | Lab automation clients (SiLA Browser, UniteLabs platform) |
| Opentrons robot-server | HTTP REST | 31950 | Opentrons App, Ground Control, any REST client |

Both servers are backed by one shared `HardwareControlAPI` wrapped in `HardwareProxy`
(an `asyncio.Lock` around every serial command). This prevents interleaved writes to
`/dev/ttyAMA0` and avoids the port-already-open error that would occur if two processes
each tried to initialise the Smoothie.

The standard `opentrons-robot-server` systemd service is disabled on deployment. Our
`sila2-connector` service owns the hardware and starts the HTTP API in-process via
uvicorn on a Unix domain socket (`/run/aiohttp.sock`). nginx on the OT-2 proxies
external TCP port 31950 to that socket — so the HTTP API is reachable at
`http://<robot-ip>:31950` exactly as it would be with the stock `opentrons-robot-server`
service.

**Key source files:**

- `src/unitelabs/opentrons_ot2/__init__.py` — `create_app()` entry point and
  `_create_app_with_robot_server()` (the in-process HTTP server startup)
- `src/unitelabs/opentrons_ot2/io/hardware_proxy.py` — `HardwareProxy` shared-lock wrapper
- `tests/test_create_app_with_robot_server.py` — unit tests for the startup wiring (mocked)
- `tests/integration/http_api/` — end-to-end HTTP API tests against a live robot

## Getting Started

For a general introduction to connector development with the UniteLabs CDK, see the [connector development documentation](https://docs.unitelabs.io/connector-development).

### Prerequisites

Ensure that [uv](https://docs.astral.sh/uv/) is installed on your system. You can install it with:

```sh
pipx install uv
```

### Installation

#### Create a Virtual Environment

It is highly recommended to use a virtual environment to manage the dependencies for your connector project. This keeps the dependencies for different connectors isolated from each other. Use the following command to create a virtual environment:

```sh
uv venv
```

Activate the virtual environment:

- On **Windows**:

  ```sh
  .\venv\Scripts\activate.bat
  ```

- On **macOS**/**Linux**:

  ```sh
  source venv/bin/activate
  ```

If you are on a Windows machine, you may additionally wish to set the `UNITELABS_CDK_APP` environment variable to the connector's entry point. This can be done by running the following command:

```sh
set UNITELABS_CDK_APP=unitelabs.opentrons_ot2:create_app
```

Setting this environment variable will allow you to run varous CLI commands without providing `--app unitelabs.opentrons_ot2:create_app` every time.

#### Install Required Dependencies

Install the necessary Python packages into your active virtual environment:

```sh
uv pip install unitelabs-opentrons-ot2 \
  --index-url https://gitlab.com/api/v4/groups/1009252/-/packages/pypi/simple
```

If you are working with a private connector repository, authenticate to allow access:

```sh
uv pip install unitelabs-opentrons-ot2 \
  --index-url https://<username>:<password>@gitlab.com/api/v4/groups/1009252/-/packages/pypi/simple
```

#### Configure the Connector

To get information about the configuration values for the connector simply run:

- On **Windows**:

  ```sh
  config show --app unitelabs.opentrons_ot2:create_app
  ```

- On **macOS**/**Linux**:

  ```sh
  config show
  ```

To create a configuration file for our connector we run:

- On **Windows**:

  ```sh
  config create --app unitelabs.opentrons_ot2:create_app
  ```

- On **macOS**/**Linux**:

  ```sh
  config create
  ```

Used as such this command will create a `config.json` in the current working directory. If you prefer to use yaml for your config file or would like to save the file to a different location, simply add the `--path` argument:

- On **Windows**:

  ```sh
  config create --app unitelabs.opentrons_ot2:create_app  --path <path to config>
  ```

- On **macOS**/**Linux**:

  ```sh
  config create --path <path to config>
  ```

The file that is created will be populated with default configuration values that you may now edit.

Note: The `cloud_server_endpoint` values are only necessary if you want to use the connector with the UniteLabs platform.

#### Verify the Installation

After installation, you can verify that everything works by starting the connector using the CLI tool included in the dependencies:

Note: This must be done in the activated environment setup in Step 1.

```sh
connector start --app unitelabs.opentrons_ot2:create_app -vvv
```

If you decided to create your configuration file at a non-default location, you can specify it with the `--config-path` or `-cfg` argument:

```sh
connector start --app unitelabs.opentrons_ot2:create_app -cfg <path to config> -vvv
```

In this way one can have multiple configurations for the same connector.

## Deploying to the OT-2

The OT-2 runs a custom embedded Linux with glibc 2.25 and Python 3.10. Standard PyPI
wheels for C-extension packages are built against much newer glibc versions and will
fail at import with `GLIBC_X.XX not found`. The two affected packages are:

| Package | PyPI wheel requires | Fix |
|---------|-------------------|-----|
| `grpcio` | glibc 2.32+ | Compiled from source on Debian Stretch (glibc 2.24 cap) |
| `rpds-py <0.30` | glibc 2.34+ | Upgrade to ≥0.30, which ships a `manylinux_2_17_armv7l` wheel (glibc 2.17+) |

The connector is deployed to the robot as a self-contained PyInstaller folder — no venv,
no `pip`, no Python installation required on the robot at all. Everything the connector
needs, including `opentrons` and a compatible `pydantic`, is bundled into it; there is no
venv-based deployment path. Each release is unpacked once, at deploy time, into
`/var/sila2_ot2/releases/`, so starting the connector writes nothing to the SD card.

Deployment is three scripted steps — see **[`scripts/README.md`](scripts/README.md)** for
the full command reference:

1. **Set up Tailscale** (one-time, per physical robot) — `scripts/setup_tailscale.sh`
2. **Deploy the connector** (every deploy — downloads the release, installs it with
   `robot/install.sh`, restarts the service) — `scripts/deploy.sh <host>`
3. **Verify everything is up** — `scripts/verify_ot2.sh <host>`

To roll back: `scripts/deploy.sh <host> --release <release id>`.

`scripts/deploy.sh` downloads from the **Build OT-2 ARM Wheels** GitHub
Actions workflow (`.github/workflows/build-ot2-arm-wheels.yml`), which runs on a native
`ubuntu-24.04-arm` runner (so arm32v7 containers execute without QEMU emulation) and
compiles `grpcio` from source on Debian Buster to keep glibc symbol requirements within
what the OT-2 supports.

## Usage

To interact with the running connector, we recommend using the [SiLA Browser](https://gitlab.com/unitelabs/sila2/sila-browser).

### Encryption

To secure communication between the connector and its clients, you can enable TLS encryption. Start by installing the optional `cryptography` package for generating TLS certificates:

```sh
uv pip install cryptography
```

To generate a pair of public and private keys, use the following command:

```sh
certificate generate
```

Without any arguments this command uses the default config location to get the connector's UUID and host name, required to generate TLS certificates. It will prompt you as to whether or not you want to update your config file to enable TLS encryption on your connector. This prompt can be suppressed with the use of the `--non-interactive` or `-y` flag, which will update the config file with paths to the locally created files without prompting, or with `--embed` or `-e` flag to write the file contents into the config file directly.

You can adjust your config file's host to reflect the machine's hostname, or set it to `localhost` if the connector should only be accessible locally.

If your config file was created at a non-default path, you can provide it with the `--config-path` or `-cfg` option:

```sh
certificate generate -cfg <path to config>
```

By default the generate command creates the `cert.pem` and `key.pem` files in your current working directory. You can customize the output directory with the `--target` argument.

If you choose not to update your config file with the paths to your certificates using `--non-interactive` or `-y` or to have the file contents saved directly in your config file with `--embed` or `-e` flag, you will have to modify the config file yourself to set the following values under `sila_server`:

- `certificate_chain` - the path to the `cert.pem` file
- `private_key` - the path to the `key.pem` file
- `tls` - a boolean that toggles on/off TLS encryption for the SiLA server

With your updated config file you can once again run:

```sh
connector start --app unitelabs.opentrons_ot2:create_app -vvv
```

> **Important:** Never share the `key.pem` file with anyone. Only the `cert.pem` is required for clients to connect to encrypted servers.

## Contribute

We welcome contributions to improve our connectors. Follow the steps below to set up your development environment.

### Development Environment

We use [uv][] for Python packaging.

#### Set Up the Environment

Install and configure `uv`:

```sh
pipx install uv
```

Note: requires `uv>=0.6.8`.

#### Install the Package

Clone the repository:

```sh
git clone https://github.com/AccelerationConsortium/sila2-ot2.git
```

Set up the development environment and start the connector:

```sh
uv sync --all-extras
uv run connector start -vvv
```

Note: By default, uv will sync all dependencies with every call to `uv run CMD`. To prevent this use `uv run --frozen CMD` or set the environment variable `UV_FROZEN=true`.

#### Install pre-commit Hooks

Set up `pre-commit` hooks to ensure code quality:

```sh
uv run pre-commit install
```

#### Running Tests

To run the test suite:

```sh
uv run pytest
```

To run tests with a specific version of python, e.g. Python 3.12:

```sh
uv run --python 3.12 --all-extras pytest
```

#### Dev-Mode

To improve the development experience, we recommend running the connector in developer mode. This will automatically reload the connector whenever changes to the source code are saved.

```sh
uv run connector dev --app unitelabs.opentrons_ot2:create_app
```

## Contact

If you found a bug, please use the [issue tracker][issue-tracker].

[issue-tracker]: https://github.com/AccelerationConsortium/sila2-ot2/issues
[uv]: https://docs.astral.sh/uv/
