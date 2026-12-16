General, High-Level Feature Design and Grouping
Seed input:
Use an abstraction level suitable for lab staff with no/little technical expertise.
Grouping multiple device models and types from the same vendor that use the same transport protocol into a single SiLA Server is recommended over developing individual SiLA Servers for each of them. Relying on dynamic checking of device type / feature-set and subsequent feature registration on startup
Moving everything into a single feature is bad practice. Group endpoints according to functional groups (See Section 7: Separation of Concerns)
Aim for os-independent implementations wherever possible
Keep descriptions of Server and Feature in a vendor neutral tone
When implementing observable commands, make use of intermediate responses and execution updates (time remaining, progress, execution status)

DO NOT USE OPTIONAL PARAMETERS WITH UNITECDK

Unobservable
Observable
Property
A single value to read

Best for:
Unchanging data sources, e.g.
Serial Number
Server Settings / Configuration
Use with Client-side subscription / polling mechanisms
A stream of values to read

Best For:
Values where Client should be notified on change, e.g.
Sensor read
Status

Command
An action with at most one response

Best For:
Parameterized data accession
Changing settings / configuration
An action which can have status updates and intermediate responses before its final response

Best For:

- Long-running actions
- Robotic movements
- Sensitive Response Data

Error Handling
Seed input:
Never use a boolean response "Success" or similar to indicate the success/failure of a method. This was flagged as a recurring mistake in AI-generated features.
Always create Defined Execution Errors for expected failure modes. Defined Execution Errors should contain as much information as is necessary to enable users to recover from error states.
Any un-annotated exceptions that are thrown will be Undefined Execution Errors and represent unexpected failures for the user.
Surface error codes from the Hardware and don't obfuscate information that could be useful for e.g. the vendor support.
Error messages should be understandable by an operator and be explicit. If possible/applicable, they should contain resolution strategies or suggestions as to what the error could be.
If you adhere to using observable commands for robotic movement, allow cancellation of these movements

Constraints
Seed input:
Every parameter that has a bounded range or a known set of valid values should have constraints that ensure that the user cannot send invalid data to the device.
Exception: In cases of dynamic ranges, i.e. if supporting multiple device models where each model may have a different range of valid inputs, bounds cannot be applied dynamically, and thus should be documented rather than programmatically enforced via constraints.
Enforcement of dynamic constraints should be done through active raising of errors with clear guidance as to the device-specific value ranges.
For numerical input values consider using the Unit constraint to provide context to the user and enable conversions. (Scientists maxim: numbers without units are meaningless)
Use constraints as annotations to add context, not just to enforce value ranges, i.e. by annotating response values.
Use the Set constraint to describe the possible values of a property, e.g. instrument status.
Use the Content Type constraint "image/png" when sending PNG images, or "application/pdf" when sending PDF files as binary data.
Use enums and Set constraints. Don't use strings and raise non Validation error exceptions

Data Types
Seed input:
Use strings (or enums) instead of integers to model instrument status, so features are self-contained and don't require additional context for common interactions.
Integers don't contain context about the state. Context would have to be provided in an additional way, e.g. via parameter description
String contains both (can also be easier understood by AI ;) )
Use dedicated inline structures or custom datatypes for structured responses.
Data sent over a cable/connection should generally be Binary, not String. Using String forces a hardcoded encoding assumption (probably ASCII) that may not match the device.
Try to avoid using unannotated string types for sending xml or json payloads. Take the time to create an inline structure or custom datatype. Passing an xml or json inside a string defeats the purpose of introspection and presents a black box to the user.

Units and Identifiers
Seed input:
Do not embed units in command/property identifiers (e.g. "TimeoutMs"). Use a unit constraint instead and keep the identifier unit-free.
Follow the standard's conventions for converting from Identifier to Display Name.
Consider the user context when naming and try to avoid redundancy. For a feature named TemperatureController prefer start_ramp as method name over start_temperature_ramp, or get_current over get_current_temperature.

Naming Conventions
Seed input:
How much to generalize? E.g. "PlateReaderFeature" or "AnalysisFeature"? "ReadPlate", "ScanPlate", or just "Read" (depending on the feature name)?
“Feature” should not be in the Feature name
Always adhere to Part A best practices using “Controller”, “Provider”, “Service” suffix in feature names
What are default names for common actions?
Examples
Type
Example
Command
SetX, StartX, StopX, VerbAdjectiveNoun
Property
CurrentX, TargetX, AdjectiveNoun
…

No "Get” in unobservable property identifiers. It is implicit.
No "Subscribe” in observable property identifiers. It is implicit.
No Abbreviations
Check SiLA Git repository for existing features and endpoint names <https://gitlab.com/SiLA2/sila_base/-/tree/master/feature_definitions?ref_type=heads>
The SiLA standard (Part A) gives guidance on naming in the Feature Definition sections
SiLA Server Category Naming:
LiquidHandler vs. LiquidHandling? Instrument category or action category
SiLA Feature Category Naming:
Pipettor or Pipetting? Module category or action?

Separation of Concerns
Seed input:
Create one feature per domain/concern of a system. Example: two features "Climate Controller" and "Door Controller" for an incubator, not one combined feature.
Model cross-cutting concerns like locking or authorization via Client Metadata in a separate feature. Example: define a Client Metadata field "Access Token" in an auth-specific feature instead of adding an "Access Token" parameter to all commands of another feature. See also the core AuthorizationService feature.
Separate the implementation of the transport protocol (serial, TCP/IP, … protocol) from the feature implementation.
Wire-format logic (byte framing, checksums, encoding) should not be exposed on feature layer
SiLA types and user-facing structures can be isolated to the feature space

Statelessness
Seed input:
A SiLA Server should expose a stateless surface wherever possible. Internal state (connections, caches, device mode) should be managed automatically by the server.
Requiring a user to first establish a connection (e.g. "connect to serial port") before issuing commands introduces a state machine that makes the server harder to use and reason about.
A SiLA Client or the instance that uses many SiLA Clients must/should (?) be aware of state…

AI-Generated Features: Common Pitfalls
AI tools produce syntactically valid features that miss design best practices.
Common issues: boolean success responses, missing constraints, units embedded in identifiers, String where Binary is appropriate, unnecessary statefulness.
Suggestion: converting best practices into an AGENTS.md file for AI agents to follow.

Project Structure
Add recommended project structure for UniteLabs CDK, SiLA Tecan, SiLA C#, … here
Python
Add comprehensive README.md to your SiLA Server implementations
device-and-server-name/
├── CHANGELOG.md
├── README.md
├── config.json/.yaml/.md/.txt/.csv
├── pyproject.toml
├── uv.lock
├── other files (gitignore, etc.)
├── scripts/
│   ├── script-1.py
│   └── script-2.py
│
├── src/
│   └── company-or-author-name/
│       └── device-name/
│           ├── __init__.py
│           ├── __main__.py
│           │
│           ├── features/                     # SiLA 2 feature implementations
│           │   ├── __init__.py
│           │   ├── device_service.py         # Custom Feature 1
│           │   ├── sealing_controller.py     # Custom Feature 2
│           │   ├── simulation_controller.py  # Core Feature
│           │   ├── stage_controller.py       # Custom Feature 3
│           │   └── another_provider.py       # Feature n
│           │
│           └── io/                           # Hardware I/O layer
│               ├── __init__.py
│               ├── errors.py                 # Custom exception types
│               ├── device_protocol.py        # Communication protocol (e.g. UDP)
│               ├── simulation.py             # Hardware simulation backend
│               ├── units.py                  # Unit conversion helpers
│               └── interfaces/               # Shared data contracts
│                   ├── __init__.py
│                   ├── commands.py           # Command definitions
│                   ├── enums.py              # Device state enums
│                   ├── protocol.py           # Protocol interface/ABC
│                   └── sila_data_types.py    # Data type mappings (Cust. Datatypes or Shorthands)
│
└── tests/
   ├── __init__.py
   ├── conftest.py
   ├── test_version.py
   ├── features/
   │   ├── test_feature_1.py
   │   └── test_feature_n.py
   ├── io/
   │   ├── test_protocol.py
   │   └── test_n.py
   └── simulation/
       └── test_simulation_protocol.py
Server Configuration
Leave technical configuration of a SiLA Server like RS232 ports to the server implementation and configuration (e.g. startup parameters), don't model it in the feature. This makes the feature more generically applicable across vendors and connection mechanisms. (See also: Section 8: Statelessness)
NEVER store secrets in code repositories; always enable external provision of secrets through environment variables or CLI args.
Enable passing
of arguments via command line arguments or environment variables
configuration using a json, yaml, or similar configuration file type

Logging
Suggested default logging behaviour:
FileHandler
Path: ~user/.company/…
Type: Rotating file handler
Size of log file: 50 MB
…

Testing
Always add a simulation mode, even if it just returns mocked data. The simulation implementation should be implemented on the transport protocol level, not in the feature implementation
Add unit tests for every endpoint in the transport protocol implementation (simulated)
Add unit tests for every SiLA endpoint

OT-2 Deployment and ARM Wheel Builds
The OT-2 runs glibc 2.25. When a C-extension wheel fails with "GLIBC_X.XX not found", before reaching for a source compile:

1. Check if a newer package version ships a manylinux_2_17_armv7l wheel (glibc 2.17+) — this is often the fix (e.g. rpds-py 0.7 → 0.30).
2. Check if the required dependency (e.g. OpenSSL 1.1.1) is available in a distro backports repo (e.g. debian stretch-backports) before building from source.
3. Only compile from source as a last resort when no pre-built binary exists for glibc <= 2.25.
For grpcio specifically: no pre-built manylinux armv7l wheel exists on PyPI. It must be compiled from source on Debian Stretch (glibc 2.24) using Python 3.10 (also compiled from source, since Stretch predates Python 3.10 packages) with OpenSSL 1.1.1 compiled from source. When compiling OpenSSL on arm32v7 inside a container on an ARM64 host, use `./Configure linux-armv4 ... no-asm` — do NOT use `./config` which auto-detects AArch64 and tries to build ARMv8 NEON assembly that fails to assemble in 32-bit mode.

OT-2 pip.conf pitfall: The OT-2 ships `/etc/pip.conf` containing `root = /var/user-packages`. This silently redirects every `pip install` call — including inside a venv — so packages land in `/var/user-packages/var/<venv>/lib/python3.10/site-packages/` instead of the venv's own site-packages. The venv's Python never sees them and imports fail. Fix: always pass `--root /` to pip when installing into a venv on the OT-2 — this overrides the config-file root on the command line, so packages land in the venv's own site-packages. Note: `--isolated` does NOT fix this; it only suppresses user-level config (~/.pip/pip.conf), not site-level (/etc/pip.conf). Also: call the venv's pip binary directly (`"$VENV_PATH/bin/pip" install --root / ...`) rather than using `source activate`, since the install script runs under `sh` (no bash on OT-2). Do NOT use `#!/bin/bash` in scripts deployed to the OT-2.

OT-2 SD Card Wear
The OT-2 keeps `/` and `/var` on a microSD card. A connector crash loop once ran ~30,000 starts in a month, each unpacking a one-file PyInstaller bundle onto the card, and wore it out (see sd_card_wear_plan.md). Keep these in place:

- Nothing may write to the SD card on every connector start. Ship PyInstaller one-folder builds, unpacked once per deploy by robot/install.sh. Never switch back to `--onefile`, and never point `TMPDIR` at `/var`.
- robot-server gets fixed directories from robot/sila2-connector.service (`OT_ROBOT_SERVER_images_directory`, `OT_ROBOT_SERVER_persistence_directory`). When either is unset, it makes a new temporary directory on every start and never removes it.
- Restarts back off (`RestartSteps`, `RestartMaxDelaySec`; the robot has systemd 256). Never use a short fixed `RestartSec` on its own.
- The journal is capped by robot/journald-sila2.conf.
- `/` is read-only. A script that remounts it read-write must put it back with a trap on EXIT that also catches HUP, INT and TERM and exits, as robot/install.sh and scripts/switch_mode.sh do.
- Programs the frozen connector starts must not inherit PyInstaller's `LD_LIBRARY_PATH`; `create_app` restores the original. Otherwise system tools load the bundle's libraries (hostnamectl failed on the bundled libcrypto and GET /health returned 500).
- The robot runs busybox: no bash, `findmnt`, `pkill` or `stat`. It has no real-time clock, so its time jumps at boot.
- Deploy only with scripts/deploy.sh (rollback: `--release <id>`) and check with scripts/verify_ot2.sh, which fails on any connector restart or a writable `/`.

Hardware Driver Rules
Never use or introduce silent fallback-to-simulation patterns for hardware drivers. If hardware (GPIO, serial, etc.) fails to initialise, raise an error immediately — do not catch the exception and substitute a no-op simulator.
Use concrete driver classes directly (e.g. GPIOCharDev), not wrapper functions with silent fallbacks (e.g. build_gpio_chardev).
Simulation is explicit and opt-in via simulate=True only — never automatic on error.
If you see except (ImportError, OSError): return SimulatingFoo() anywhere, remove it.

OT-2 Axis Reference

| Axis | Description | Limit Switch |
|------|-------------|--------------|
| X | Gantry right (+X) and left (-X) | +X |
| Y | Gantry back, away from front window (+Y) and forward, towards front window (-Y) | +Y |
| Z | Left pipette mount up (+Z) and down (-Z) | +Z |
| A | Right pipette mount up (+A) and down (-A) | +A |
| B | Left pipette plunger up (+B) and down (-B) | +B |
| C | Right pipette plunger up (+C) and down (-C) | +C |

CI Monitoring
When watching a GitHub Actions run, use: `gh run watch <run-id> --repo <owner/repo> --interval 30` in the background, then `tail -f` its output file. Do NOT write custom Python or shell polling loops that parse the GitHub API — they break on shell variable conflicts and other edge cases. Simple and reliable.

Maintainability and Versioning
Use semantic versioning
Document the models of the instrument the sila server was tested with
Adhere to best practice of the programming language you are using, e.g. PEP8 for Python
Enforce with automated linting and code reformatting e.g. via pre-commit hooks
Add a Changelog.md to your repository to track changes
