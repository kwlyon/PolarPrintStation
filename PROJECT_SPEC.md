# PolarPrintStation — Complete Local Multi-Printer Management Application

## 1. Project objective

Develop a complete, professional, maintainable desktop application called **PolarPrintStation** for managing multiple legacy Polar3D 3D printers entirely through a local Ethernet network, without relying on the Polar Cloud service.

This application will be part of a Physics Student Prototyping Station in a university electronics shop. Students should be able to prepare models, configure prints, submit jobs, monitor printers, and perform ordinary printing operations through an intuitive, unified interface.

The goal is not merely to reproduce the existing Polar3D web interface. The goal is to build a substantially better modern interface around the original printer firmware and its existing communication capabilities.

Implement the actual application, not merely a development plan, skeleton, or visual mockup.

## 2. Workspace and version control

Create a new, independent project in:

`C:\Users\kwlyon\Box\Codex\PolarPrintStation`

If the current Codex environment uses a different filesystem layout, locate the existing Codex workspace and create the project there.

Initialize a local Git repository using the `main` branch.

Do not create a remote GitHub repository or push anything to GitHub. The user will perform this manually later.

Do not modify unrelated projects in the Codex workspace.

Create appropriate `.gitignore` rules for virtual environments, caches, build artifacts, generated G-code, uploaded models, logs, databases, credentials, local configuration, and third-party reference material that should not be redistributed.

Commit meaningful, tested milestones throughout development. Do not wait until the entire project is finished to make the first commit.

## 3. CRITICAL: Resumable development

This project may exceed the available Codex usage allowance in a single session. It must be possible to interrupt development at virtually any point and resume in a completely new Codex conversation without losing substantial progress or repeating research.

Create and maintain the following files from the beginning:

- `AGENTS.md` — persistent instructions for future coding agents.
- `PROJECT_SPEC.md` — complete requirements and acceptance criteria.
- `ARCHITECTURE.md` — architecture, design decisions, module responsibilities, and rationale.
- `PROJECT_STATUS.md` — current progress, completed milestones, remaining work, known bugs, and the precise next task.
- `TASKS.md` — detailed prioritized development checklist.
- `docs/PRINTER_PROTOCOL.md` — documented native Polar3D communication protocol, payloads, verified behavior, and unresolved questions.
- `docs/HARDWARE_TESTING.md` — real-hardware test procedures and results.
- `docs/DEPLOYMENT.md` — installation and deployment instructions.
- `CHANGELOG.md` — significant changes.
- `README.md` — overview, setup instructions, and development instructions.

Update the status and task files continuously, especially before and after significant changes.

Break large tasks into small, independently testable units. Whenever a coherent unit is finished:

1. Run relevant automated tests.
2. Record the results.
3. Update project documentation.
4. Create a local Git commit.
5. Record the next concrete task.

Do not rely on the conversation history as the sole record of any technical discovery or design decision.

If development is interrupted unexpectedly, the repository and documentation should contain enough information for another agent to recover the current state.

When resuming this project, read `AGENTS.md`, `PROJECT_STATUS.md`, `TASKS.md`, `ARCHITECTURE.md`, and the protocol documentation. Inspect Git status, recent commits, and unfinished changes before proceeding. Do not restart completed work or overwrite working code unnecessarily.

## 4. Target deployment environment

The application will ultimately run on a dedicated Debian Linux workstation in the university electronics shop.

Known environment:

- Debian 13, XFCE desktop.
- Hostname: `eShopStudentHost`.
- Administrative user: `eshop`.
- Python 3 and Python virtual environments.
- PyQt5 and PyQt6 installed.
- NumPy, SciPy, Matplotlib, Requests, Git, and other development tools installed.
- Cura and CuraEngine 5.0 installed.
- PrusaSlicer installed.
- FreeCAD and OpenSCAD installed.
- A 500 GB primary system drive.
- A secondary 1 TB drive available for project storage and backups, not yet configured.

The initial development environment may be Windows. The application should therefore be reasonably cross-platform, with Debian Linux being the primary deployment target.

Use a native Python Qt desktop application. Prefer PyQt5 for the initial implementation because its availability has already been verified on the target workstation, unless there is a compelling technical reason to choose PyQt6.

Avoid unnecessary heavyweight frameworks and cloud dependencies.

The application should run as an ordinary unprivileged user. Root access should not be required for normal printing operations.

## 5. Established network architecture

The Debian workstation has two independent network interfaces:

- USB Wi-Fi adapter connected to the university network for internet access.
- Built-in Ethernet adapter dedicated to the private printer network.

Printer network configuration:

- Workstation interface: `enp0s31f6`
- Workstation static address: `192.168.10.100/24`
- Subnet: `192.168.10.0/24`
- No default gateway or DNS on the printer-facing interface.
- IPv4 and IPv6 forwarding disabled.

The printers will all connect to an isolated Ethernet switch. The switch will not be connected directly to the university network.

The following addresses have been assigned or reserved:

| Printer | Address | Current status |
|---|---|---|
| P3D02412 | 192.168.10.101 | Connected and communication verified |
| P3D02413 | 192.168.10.102 | Planned |
| P3D05429 | 192.168.10.103 | Planned |
| Additional printer | 192.168.10.104 | Reserved |

Do not hard-code the number of printers. The application must support adding, editing, removing, identifying, enabling, and disabling printers through the GUI.

Printers may be added gradually over time. The application must operate correctly with one printer, several printers, disconnected printers, or no printers.

Do not modify the host's network configuration as part of application development. Do not enable IP forwarding, NAT, bridging, or internet sharing.

Any optional discovery functionality must be restricted to the explicitly configured printer network. Do not scan the university network.

## 6. Existing research material

The user has extracted the original Polar3D browser interface from a functioning printer.

Locate the archive:

`polar_research.zip`

It contains:

- `polar_interface.html`
- `network.js`
- `socket.io.js`

Extract these files into a local research/reference directory and thoroughly examine them.

The original HTML contains a substantial amount of embedded JavaScript implementing actual printer controls. Treat this as primary protocol documentation.

The archive does not contain the full internal Node.js server implementation. Do not assume that it does.

Document discoveries with references to the relevant source filenames, functions, and line numbers.

Keep third-party source material separate from original application code. Do not redistribute or publish proprietary firmware or browser code without appropriate authorization.

If additional information is needed, the original printer's browser interface remains available. A complete microSD disk image also exists, but its large size makes transferring it impractical.

SSH access is currently unavailable because the printer's root password is unknown. The application must not depend on SSH.

## 7. Verified printer communication protocol

The original printer runs an embedded Linux system on a Raspberry Pi with a Node.js/Express web server and legacy Socket.IO communication.

The first printer has been successfully contacted at:

`http://192.168.10.101`

HTTP returns `200 OK`.

The legacy Socket.IO protocol is compatible with:

- `python-socketio==4.6.1`
- `python-engineio==3.14.2`

These versions have already been installed and successfully tested on the Debian workstation.

The original browser library implements Socket.IO protocol revision 4 and Engine.IO revision 3.

Do not blindly upgrade these packages to current major versions, because newer protocol versions may be incompatible.

Isolate the legacy communication implementation behind a dedicated transport abstraction so that it can be maintained or replaced independently of the GUI.

The following Python communication test has already succeeded on physical hardware:

```python
import socketio

sio = socketio.Client(reconnection=False)

@sio.event
def connect():
    print("CONNECTED TO POLAR3D")
    sio.emit("getVersion")
    sio.emit("getStlFiles")
    sio.emit("getNetworkStatus")

@sio.on("getVersion")
def version(data):
    print("VERSION:", data)

@sio.on("getStlFiles")
def files(data):
    print("FILES:", data)

@sio.on("statusUpdate")
def status(data):
    print("STATUS:", data)

@sio.on("temperature")
def temperature(data):
    print("TEMPERATURE:", data)

try:
    sio.connect("http://192.168.10.101")
    sio.sleep(10)
finally:
    if sio.connected:
        sio.disconnect()
```

The actual printer returned:

```json
[
  {
    "currentVersion": "17.10.11",
    "serialNumber": "P3D02412"
  }
]
```

The file-list response contained 26 entries, with objects structured as follows:

```json
{
  "name": "3DBenchy-Thing763622.stl",
  "path": "/usr/share/polar3d/server/public/files/stl/3DBenchy-Thing763622.stl"
}
```

A real status response was:

```json
{
  "status": 1,
  "progress": "Serial Connection",
  "progressDetail": "",
  "estimatedTime": 0,
  "filamentUsed": 0,
  "startTime": 0,
  "printSeconds": 0,
  "bytesRead": 0,
  "fileSize": 0,
  "temperature": "21.4",
  "temperature_2": 0,
  "temperature_bed": "0.0",
  "targetTemperature": "0",
  "jobID": 0,
  "file": null,
  "config": null,
  "sliceDetails": "",
  "securityCode": ""
}
```

These are genuine hardware observations, not simulated data.

Handle inconsistent numeric types, missing fields, null values, unknown status codes, and malformed messages gracefully.

The `getNetworkStatus` request was issued but no corresponding response was captured in the successful test. Do not claim that its behavior has been verified.

## 8. Known Socket.IO events

The original browser source contains the following events.

Read-only queries and incoming events:

- `getVersion`
- `getStlFiles`
- `getNetworkStatus`
- `statusUpdate`
- `temperature`
- `checkCamera`
- `getMAC`
- `cmdResponse`
- `genericMessage`
- `camOn`
- `camOff`
- `calibration`
- `calDone`
- `disablePrintFileUI`
- `enablePrintFileUI`

Control events:

- `printFile`
- `killJob`
- `pauseJob`
- `resumeJob`
- `coldPause`
- `changeFilament`
- `setTemperature`
- `gCode`
- `homeAndCenter`
- `calibrationWizzard`
- `toggleCamera`
- `deleteFile`
- `zcal`
- `xcal`
- `ycal`
- `calAdjust`
- `zAxisUp`
- `lightsOff`

Note that `calibrationWizzard` is spelled exactly that way in the original protocol.

Inspect the reference implementation to determine the direction, argument structure, expected responses, and semantics of each event before implementing it.

The presence of an event in the source code does not prove that it works on physical hardware. Clearly distinguish source-confirmed behavior, simulator-tested behavior, and hardware-verified behavior.

Do not implement firmware updates, network resets, printer factory resets, serial number changes, password manipulation, or other destructive administration features.

## 9. Print submission protocol

The original interface submits print jobs through the `printFile` Socket.IO event.

The source implementation constructs a payload with the following structure:

```json
{
  "job_id": "123",
  "config_file": "http://127.0.0.1/files/config/200center.cfg",
  "stl_file": "http://192.168.10.101/files/stl/example.stl",
  "file_name": "example.stl",
  "isLocal": 1
}
```

The configuration URL uses `127.0.0.1` because it is interpreted by the printer itself.

The original browser uses a constant string `"123"` for `job_id`. Preserve compatibility initially. Maintain a separate unique application-side job identifier, and investigate whether the firmware accepts alternative identifiers before changing native behavior.

Known onboard configuration options found in the HTML:

| Display name | Configuration path |
|---|---|
| 320 Radius | `/files/config/320radius.cfg` |
| 200 Radius | `/files/config/200radius.cfg` |
| 320 Center | `/files/config/320center.cfg` |
| 200 Center | `/files/config/200center.cfg` |

Do not infer the physical meaning of these configuration names without examining their contents.

Retrieve the configuration files through HTTP when physical hardware becomes available, if the server exposes them.

Investigate the exact handling of `.gcode` files. The existing interface recognizes them, but the external G-code conversion and execution pipeline has not yet been independently verified.

## 10. HTTP file management and camera

The original interface contains this upload form:

- Method: `POST`
- Endpoint: `/uploadStl`
- Encoding: `multipart/form-data`
- File field: `stlFile`

Implement file uploads using this protocol, with appropriate timeouts, transfer progress, filename validation, and error handling.

Refresh the printer's file list after uploading to verify success.

The camera stream is identified in the source as:

`http://PRINTER_IP:8080/?action=stream`

For the first printer:

`http://192.168.10.101:8080/?action=stream`

This URL is source-confirmed but has not yet been independently tested in the application.

Implement MJPEG streaming with reconnect handling, timeouts, and efficient frame decoding. A failed or unavailable camera must not prevent normal printer communication.

Allow users to disable individual camera feeds to conserve CPU and network resources.

## 11. Application architecture

Build a modular application with clear separation of responsibilities.

Suggested structure:

```text
PolarPrintStation/
    AGENTS.md
    README.md
    PROJECT_SPEC.md
    PROJECT_STATUS.md
    ARCHITECTURE.md
    TASKS.md
    CHANGELOG.md
    pyproject.toml
    requirements.txt
    src/
        polarprintstation/
            app.py
            models/
            transport/
            printers/
            cameras/
            jobs/
            slicing/
            storage/
            services/
            ui/
            resources/
    tests/
        unit/
        integration/
        fixtures/
    simulator/
    profiles/
    scripts/
    docs/
    research/
```

You may refine this structure where appropriate. Document architectural decisions.

Implement independent communication sessions for each printer.

Network operations, camera decoding, slicing, and large file operations must never block the GUI thread.

Use appropriate Qt signals, worker threads, or other suitable concurrency mechanisms.

Provide robust shutdown, reconnect behavior, bounded timeouts, and resource cleanup.

A disconnected or malfunctioning printer must not interfere with other printers.

## 12. Main GUI and user experience

Create a polished, professional engineering application.

The interface should be accessible to students who have little experience with 3D printing or Linux, while retaining advanced capabilities for experienced users.

Provide the following primary views.

### A. Printer dashboard

Display all configured printers simultaneously.

Each printer card should contain:

- User-defined display name.
- Printer serial number.
- IP address.
- Firmware version.
- Connection status.
- Operational status.
- Current and target extruder temperature.
- Live camera preview.
- Active filename.
- Job progress bar.
- Elapsed time.
- Estimated remaining time, when supported.
- Available actions.
- Warning or error indicators.

Distinguish clearly between network connectivity, printer-controller readiness, heating, slicing, printing, paused, disconnected, unknown, and error states where these can be established.

Do not invent status codes.

The observed status `1`, with progress text `"Serial Connection"`, must not automatically be interpreted as a ready-to-print state.

Show raw status information in a diagnostic view where useful.

### B. Individual printer view

Selecting a printer should open a detailed view containing:

- Larger live camera feed.
- Temperature history graph.
- Detailed printer status.
- Current job information.
- Stored files.
- Print controls.
- Connection diagnostics.
- Relevant command responses and errors.

Allow returning easily to the multi-printer dashboard.

### C. Printer management

Provide a settings interface for:

- Adding a printer by IP address.
- Testing a connection.
- Automatically retrieving serial number and firmware version.
- Assigning a friendly name.
- Selecting a printer profile.
- Editing or removing printers.
- Enabling or disabling a configured printer.
- Optional discovery limited to the isolated printer subnet.

Persist printer configurations between sessions.

Prevent accidental duplication of a printer identity or address.

## 13. Model preparation and slicing

Provide a model preparation workspace that accepts STL files initially, with OBJ and 3MF support where practical.

Desired functionality:

- File browser and drag-and-drop import.
- Three-dimensional model preview.
- Rotate, translate, and scale models.
- Automatic placement on the virtual build plate.
- Circular build plate representation.
- Build volume validation.
- Model dimensions.
- Multiple-model arrangement where practical.
- Slicing parameter selection.
- Layer height.
- Infill percentage and pattern.
- Wall thickness or perimeter count.
- Extruder temperature.
- Printing speed.
- Supports.
- Brim, skirt, and raft options where supported.
- Estimated print duration and filament consumption.
- Slice and preview generated toolpaths where practical.

The Polar3D printer has unusual mechanics: a rotating circular build plate, radial motion, and vertical motion.

Do not treat it as an ordinary Cartesian printer without understanding how its firmware handles coordinate conversion.

Support two slicing workflows.

### Workflow A: Original onboard slicing

This should be the first working printing workflow.

Upload an STL file to the printer and use its native onboard slicer with an appropriate verified configuration.

Preserve the original firmware's existing slicing and coordinate conversion behavior.

### Workflow B: External slicing

Integrate the locally installed CuraEngine through a properly structured adapter.

Allow selection of machine and material profiles.

Explore whether the printer accepts conventional Cartesian G-code and internally converts it to polar coordinates, or whether conversion must occur before submission.

Inspect the original implementation, available printer files, and known working G-code samples before deciding.

Do not invent a polar conversion algorithm and send its output to real hardware without validation.

Do not assume that an ordinary Cura profile is safe for this printer.

External G-code submission must remain disabled for real hardware until compatibility, build geometry, coordinate conventions, extrusion commands, feed rates, and motion limits have been established.

If necessary, use PrusaSlicer as an optional alternative backend.

The application should support local slicing without requiring cloud access.

## 14. Printer controls

Provide appropriate controls for:

- Start print.
- Pause.
- Resume.
- Cold pause.
- Stop or cancel print.
- Change filament.
- Temperature selection.
- Turn heater off.
- Homing and centering.
- Manual positioning.
- Calibration.
- Camera enable/disable.
- Advanced G-code console.

Separate ordinary student printing controls from advanced maintenance controls.

Implement the original command payloads as determined from the source material.

For example, the original `setTemperature` event sends the selected temperature as a string, and `gCode` sends a G-code string.

Do not assume an event emission constitutes successful execution. Where available, use native state transitions, command responses, and observed printer behavior to determine the result.

Prevent inappropriate operations based on printer state, connection status, telemetry freshness, and validated limits.

Do not expose arbitrary G-code execution to ordinary student users by default.

## 15. Print queue and job management

Implement a persistent print queue covering all configured printers.

Users should be able to:

- Add print jobs.
- Select a particular printer.
- Request the next available compatible printer.
- Reorder pending jobs.
- Cancel pending jobs.
- Inspect job details.
- View estimated duration and material requirements.
- Review completed, canceled, interrupted, and failed jobs.
- Retry a failed job deliberately.

Use SQLite or another suitable lightweight local database.

Maintain unique application-side job identifiers.

Persist job state and history across application restarts.

Implement explicit handling of:

- Printer disconnects.
- Application crashes.
- Workstation shutdowns.
- Interrupted uploads.
- Failed slicing.
- Unknown printer status.
- Unexpected completion.
- Duplicate submissions.
- Printers already printing jobs started outside the application.

Never automatically resend a print-start command after a timeout or reconnect.

Reconcile current printer state before allowing another job to start.

A completed print remains physically on the build plate. Do not automatically start the next queued print merely because the previous job completed.

Require explicit operator confirmation that the build plate has been cleared and prepared.

## 16. Student and administrator workflow

This application will be deployed in a shared university electronics shop.

Provide a simplified student mode and a separate maintenance/administrator mode.

Students should be able to:

- Select a printer.
- Import and inspect a model.
- Select approved print profiles.
- Slice or submit a model.
- Monitor a print.
- Perform approved print controls.
- Cancel an appropriate job.

Maintenance mode should expose additional configuration, calibration, diagnostics, and advanced controls.

Do not represent GUI-only restrictions as genuine security boundaries.

For actual access control, document the appropriate use of Linux user permissions and, if needed, a privileged application service or dedicated printer access architecture.

Never require students to know the administrator's Linux password.

Do not store university network credentials in the application.

Avoid collecting unnecessary personal information.

## 17. Physical equipment safety

These are real machines with moving components and hot extruders.

Design accordingly.

Never initiate movement, heating, calibration, or printing merely because the application starts, reconnects, discovers a printer, or runs an automated test.

No real-hardware command should be issued without an intentional operator action.

Implement conservative printer state validation and limits established from verified profiles and hardware information.

Preserve firmware-side safety mechanisms. Do not bypass thermal protections, motion protections, or endstops.

Prevent cold extrusion where appropriate.

Provide clearly visible stop/cancel functionality when applicable, while recognizing that a software stop command is not a hardware emergency stop.

If telemetry becomes stale or a connection is lost, display this prominently and inhibit inappropriate commands.

Do not assume that disconnecting the network stops an active print.

Require supervised hardware commissioning before enabling student use.

Document a practical checklist for testing temperature control, homing, calibration, print submission, pause/resume, stopping, and reconnect behavior.

## 18. Simulation and development without hardware

This is essential.

The Codex development computer may not be connected to the physical printer network.

Build a realistic simulator or mock transport that allows development and testing of the complete application without physical printers.

Use the genuine captured status, version, and file-list structures as test fixtures.

Simulate multiple independently operating printers and the following conditions:

- Connected and idle.
- Heating.
- Slicing.
- Printing.
- Paused.
- Completed.
- Faulted.
- Disconnected.
- Slow responses.
- Malformed data.
- Stale telemetry.
- Interrupted uploads.
- Reconnection.
- Camera unavailable.
- Printer-controller not ready.

Include an explicit demo/simulator mode selectable at application launch.

Simulated printers must be visibly marked as simulated.

Never silently fall back to simulation when an actual printer is unreachable.

Use dependency injection or an appropriate transport abstraction so the same GUI and job-management logic can be tested against simulated and physical printers.

If practical, create a local legacy Socket.IO test server to validate protocol encoding and connection behavior in addition to the in-process simulator.

## 19. Automated testing

Build and maintain meaningful automated tests.

Cover:

- Protocol message parsing.
- Serialization of command payloads.
- File upload request construction.
- Printer identity and configuration persistence.
- Multiple simultaneous printer connections.
- State transitions.
- Timeouts and reconnection.
- Job queue persistence.
- Duplicate print-start prevention.
- Interrupted job recovery.
- Slicing command construction.
- Profile validation.
- Safety-related command gating.
- Simulator behavior.
- GUI responsiveness and essential workflows.

Use pytest and appropriate Qt testing utilities.

Tests must never send commands to actual printers by default.

Keep hardware integration tests explicitly opt-in, with a separate documented procedure.

Run tests at every major milestone.

Record which tests were actually executed and which remain pending.

Do not claim that an untested hardware feature works simply because the code compiles.

## 20. Development milestones

Execute the project in the following order, maintaining a usable application throughout.

### Milestone 0 — Project initialization

Initialize Git, examine reference material, create persistent project documentation, establish dependencies, and document the known protocol.

### Milestone 1 — Communication foundation

Implement the legacy Socket.IO transport, HTTP client, printer models, connection management, and simulator. Reproduce the successful communication test using the application architecture.

### Milestone 2 — Multi-printer dashboard

Build the GUI, printer registry, live telemetry, individual printer views, temperature graphs, camera support, and connection diagnostics.

### Milestone 3 — File management and native printing

Implement stored-file browsing, uploads, native slicing profiles, job submission, and safe ordinary printing controls.

### Milestone 4 — Model preparation and slicing

Implement model import, visualization, positioning, print profiles, and the local slicer integration. Keep unverified physical G-code execution gated.

### Milestone 5 — Print queue

Implement persistent job management, history, printer selection, error recovery, and operator-confirmed queue advancement.

### Milestone 6 — Student and maintenance interfaces

Refine the user experience, simplify ordinary printing, add advanced maintenance tools, and complete documentation.

### Milestone 7 — Deployment

Provide reproducible Debian installation instructions, desktop launcher, dependency installation, configuration migration, database setup, backups, and troubleshooting.

### Milestone 8 — Validation and release

Run the automated test suite, review the architecture, address significant defects, and prepare a supervised physical hardware commissioning checklist.

Produce a usable release candidate even if actual hardware testing must occur later.

Do not stall the entire project merely because a particular physical printer feature cannot be tested from the development environment.

## 21. Deployment deliverables

Provide:

- Complete application source code.
- Reproducible dependency installation.
- Pinned legacy protocol dependencies.
- Development setup for Windows where practical.
- Debian installation script or documented installation commands.
- Linux desktop launcher.
- Sample printer configuration.
- Simulator and demo mode.
- Automated test suite.
- User documentation.
- Administrator documentation.
- Hardware commissioning checklist.
- Backup and restoration instructions.
- Clear instructions for adding additional printers.

The Debian installer must not modify network settings, disable security software, change firewall policies, or install unrelated software.

Any administrative installation steps should be clearly documented and separated from normal application execution.

The user should be able to transfer or clone the finished project onto the Debian workstation and launch it without needing to manually assemble the application.

## 22. Development conduct and completion criteria

Use good software engineering judgment. Make reasonable implementation decisions independently rather than repeatedly asking the user about minor details.

Do not introduce unnecessary complexity.

Prioritize a reliable, maintainable application over flashy but fragile features.

Use clear names, type hints, logging, error handling, and documentation.

Do not fabricate API behavior, hardware test results, printer dimensions, slicing compatibility, or protocol details.

If a requirement cannot be completed without additional hardware information, isolate the dependency, document exactly what is missing, implement all reasonable surrounding functionality, and continue with other work.

Do not stop after producing the architecture or initial GUI. Continue implementing the actual program through the milestones.

When a development session concludes, provide a concise report of:

- Features implemented.
- Tests executed and results.
- Git commits created.
- Remaining work.
- Hardware verification still required.
- Exact instructions for resuming development.
- Exact commands for launching the current application.

Begin now by creating the new project and local Git repository, inspecting the reference archive, establishing the persistent project documentation, and proceeding through the development milestones.

The ultimate goal is a complete, independent, local multi-printer management application suitable for routine use in the Physics Electronics Shop.
