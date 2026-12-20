# Project status

## Model preparation overhaul

The Pi candidate adds None, Build Plate Only, and Everywhere selectors with exact-preset commissioning and dispatch checks. It migrates the temporary desktop, menu, and autostart launchers at the first live start from the activated runtime. Windows offscreen validation passed 110 tests with three Linux-only skips. Native ARM64 and supervised printing are pending. See the [development checkpoint](docs/MODEL_PREPARATION_PROGRESS.md).

The next Pi candidate supports commissioned build-plate support presets on 17.10.11 and automatic experimental Cura definitions. Support presets require one-time provisioning of sibling files on each printer. The Cura generator uses the commissioned geometry and verified stock settings or a read-only stock preset from the legacy printer. Device verification and provisioning instructions are in [POLAR_SLICING_COMPATIBILITY.md](docs/POLAR_SLICING_COMPATIBILITY.md).

The model preparation candidate has a shaded depth-buffer viewport, verified native profiles and integrity checks for staged STL files. Maintenance can export and inspect Cura toolpaths locally. Windows offscreen validation ran 102 tests with three platform skips. Native ARM64 deployment and physical Pi rendering benchmarks remain pending. See the [development checkpoint](docs/MODEL_PREPARATION_PROGRESS.md).

## Raspberry Pi ARM64 v0.4.5 r2

The physical station rejected r1 when Qt segfaulted during the offscreen GUI suite. The [investigation log](docs/PI_QT_UPDATE_INVESTIGATION.md) records the baseline, confirmed lifetime defects, and on-device diagnostics. The replacement shares one test QApplication, disposes widgets on the GUI thread, and closes the worker signal bridge before destroying the window. Next, verify native ARM64 and retry on the physical station.

## Raspberry Pi ARM64 v0.4.5 r1

Optional pickup email uses the existing verified print completion transition and a transactional SQLite outbox. Microsoft Graph client credentials are kept outside the station data and update backups. The email console requires the local email administration password. See the [Pi email setup guide](docs/EMAIL_NOTIFICATIONS.md) for UARK IT approval, setup, testing and retention.

On Windows, `QT_QPA_PLATFORM=offscreen` with `python -m unittest discover -s tests -q` ran 90 tests with 87 passes and three platform-dependent skips. The suite covers mocked Microsoft Graph delivery, modern and legacy print outcomes, retries and uncertainty, recipient privacy, schema-1 migration and rollback, and compact email controls. Next, verify native ARM64 deployment and test the real mailbox with an operator-owned recipient after UARK IT approves the application.

## Raspberry Pi ARM64 v0.4.4 r4

The on-device r3 test reported 3 px of vertical overflow for four cards with a 1008 × 700 client area. The layout now budgets 16 px of vertical headroom and can reduce the camera preview height from 76 px to 64 px when needed. The 1024 × 768 and 1008 × 700 zero-scrollbar checks are unchanged. An additional test simulates taller controls and checks for clearance below the last card.

With `QT_QPA_PLATFORM=offscreen` on Windows, `python -m unittest discover -s tests -q` ran 78 tests with 75 passes and three platform-dependent skips. Next, verify the native ARM64 workflow and retry through Check for Updates on the physical station.

The failed Pi update log contains GTK drawable and pixmap warnings during two GUI tests that use the default Qt style. Both pass, and the responsive geometry failure appears separately. A possible cause is an inherited GTK style or platform theme interacting with Qt's offscreen backend. To confirm on the Pi, compare the offscreen `test_gui.py` run with `QT_DEBUG_PLUGINS=1` against a second run that unsets `QT_QPA_PLATFORMTHEME` and sets `QT_STYLE_OVERRIDE=Fusion` for that command.

## Raspberry Pi ARM64 v0.4.4 r3

The dashboard reflows to two columns on the shop's 1024 × 768 display and adjusts card spacing and camera height to fit the viewport. Long card labels retain their full text in tooltips. The sidebar and queue action rows compact on narrower windows. The Pi in-app updater still checks the configured `origin/pi-arm64` branch and uses the existing install, backup and rollback procedures.

On Windows with `QT_QPA_PLATFORM=offscreen`, `python -m unittest discover -s tests -q` ran 77 tests with 74 passes and three platform-dependent skips. The new tests check four simultaneous camera cards at 1024 × 768, a smaller client area for desktop panels and window decorations, two larger resolutions, and vertical overflow with a fifth printer. They also exercise navigation, queue controls, model preparation, printer details, and the Manage Printers, Printer Settings and Commission Printer dialogs. Next, check native ARM64 CI and verify the display on the installed Pi.

## Raspberry Pi ARM64 v0.4.4 r2

On Raspberry Pi OS, the r1 install completed dependency installation but stopped when pip checked unrelated inherited system distributions such as apt-listchanges and types packages. The Pi deployment now validates the complete reachable installed PolarPrintStation dependency graph and retains the full offscreen test gate. The installer also provisions the executable desktop shortcut, in addition to the menu and XDG autostart entries.

On Windows, `python -m unittest discover -s tests -q` with `QT_QPA_PLATFORM=offscreen` ran 74 tests, with 71 passes and three platform-dependent skips. The native ARM64 workflow recreates the r1 failure using deliberately broken system metadata, then recovers the same checkout and checks its launchers, demo, Cura export, independent update channels and rollback. See the [Pi guide](docs/RASPBERRY_PI.md#retry-an-r1-install-stopped-at-dependency-validation) for the recovery procedure. Verify the menu, desktop click and autostart on the physical Pi.

## Raspberry Pi ARM64 deployment

The `pi-arm64` branch starts at production v0.4.4 and keeps `src/` and the application's dependency declarations identical. ARM64 packaging uses Trixie's system PyQt5 in the managed venv, supports root-backed or mounted `/data`, and creates XDG autostart. Pi updates are restricted to `origin/pi-arm64`; production continues to follow `origin/main`.

Verification on Windows with `QT_QPA_PLATFORM=offscreen` and `python -m unittest discover -s tests -q` ran 73 tests, 70 passed and three were skipped for platform limitations. The branch workflow runs a separate end-to-end check in a native ARM64 Debian 13 container, including install, CuraEngine, simulated startup, independent Git update channels and rollback. See the workflow run for its result. Physical Pi OS desktop, microSD or USB SSD operation, network configuration and live printer behavior remain site acceptance checks. See [the Raspberry Pi deployment guide](docs/RASPBERRY_PI.md).

## 0.4.4 Polar3 idle compatibility

Polar3 reported status 0 and `Idle` after being commissioned with status 0 and blank progress. The queue now recognizes both forms for either commissioning signature. Native print enable is still required when the reported progress is blank. Maintenance can authorize **Print Anyway** for one queued job on a verified connection with an unfamiliar status-0 label and native print enable. The worker rechecks the conditions before upload and dispatch.

Verification on Windows with `QT_QPA_PLATFORM=offscreen`. `python -m unittest discover -s tests -q` ran 73 tests with 70 passes and three platform-dependent skips. Three consecutive `python -m unittest discover -s tests -p test_gui.py -q` runs passed all nine GUI tests. The regression replays the reported Polar3 mismatch with simulated telemetry. Next, update eShopStudentHost and run the queued job through the regular Start button after physically checking the plate.

## 0.4.3 Successive print dispatch

The queue's **Confirm plate & start** control stays clickable and explains current blockers. The original web clients hide active-print controls at status 6. The station now recognizes that post-print state for supported firmware and can dispatch after an explicitly empty active model and new native print enable. A tracked job releases its reservation when the same session confirms renewed readiness. A job without a verified completion result shows **Ended**.

Verification on Windows with `QT_QPA_PLATFORM=offscreen`. `python -m unittest discover -s tests -q` ran 70 tests with 67 passes and three platform-dependent skips. Three consecutive `python -m unittest discover -s tests -p test_gui.py -q` runs passed all eight GUI tests. Simulated status sequences cover both firmware generations, direct return to idle, renewed permission, a supervised legacy refresh, and missing or retained model fields. Next, verify the actual end-of-print status, progress, active-model field and native permission on eShopStudentHost.

## 0.4.2 Maintenance access and queue administration

Maintenance now prompts to set a station password at first entry. Subsequent access and the optional password change use the station's SQLite settings; the public master password works in the normal sign-in prompt. The printer page retains commissioned print controls and puts Change Filament directly on the page for Maintenance. Manual device adjustments use the existing native web shortcut.

Maintenance can remove any selected queue records atomically or record a manual outcome for one job without telemetry. Bulk Clear Finished Jobs still applies to terminal records. Deletion and manual reconciliation preserve STL files and send no printer command. An in-flight start still gates a subsequent dispatch when its history record is edited or deleted.

Verified on Windows with `QT_QPA_PLATFORM=offscreen` using `python -m unittest discover -s tests -v` (67 tests, 64 passed, three platform-dependent skips) and three consecutive runs of `python -m unittest discover -s tests -p test_gui.py -q` (eight passed per run). The tests used simulation or loopback. Next, apply 0.4.2 through Check for Updates on eShopStudentHost, then verify initial password setup and the printer web shortcut.

## 0.4.1 native web controls

In Maintenance mode, open a real printer's detail page and select **Open printer web controls**. The station validates the registered address and opens the printer's native HTTP interface in the default browser. The shortcut is available when station telemetry is stale or disconnected.

Verification on Windows. The suite ran 64 tests with 61 passing and three platform-dependent skips. The offscreen test verifies visibility, the browser URL, and the maintenance, demo and subnet guards.

Next. Confirm the browser handoff and the native zeroing workflow on eShopStudentHost.

## 0.4.0 firmware adapters and queue maintenance

Compared the supplied original browser interfaces and Socket.IO bundles. Firmware 17.10.11 keeps its existing protocol. Firmware 1.4.01 uses separate resume actions, approved legacy G-code translations, relative STL normalization and HTTP camera access. Unrecognized firmware is diagnostic-only. The original sources show no job-status poll. A manually confirmed legacy reconnect waits for actual status and native permission on the new socket. Temperature samples use their own freshness and never establish job readiness.

Maintenance mode can permanently remove selected eligible records or clear finished jobs. SQLite rechecks the exact selected records inside one transaction. Model files, printer registry, existing commissioning data, the database schema and Debian update safeguards are preserved.

Verification on Windows. The complete discovery run executed 63 tests with 60 passing and three platform-dependent skips for the Git shell, directory symlinks and Linux flock. All six offscreen Qt tests passed eight consecutive runs. Loopback tests verify fresh-session status, legacy camera access and command shapes. No live actuation was used.

Next. Install on eShopStudentHost through **Check for Updates**. Follow [the Polar4 checklist](docs/HARDWARE_TESTING.md#verify-polar4-1401) to confirm the real controller's status cadence, physical reconnect behavior while idle, profile availability, supervised jobs and camera. The actual Polar4 `M105`/target response remains unverified.

## 0.3.1 Polar4 telemetry

Polar4's firmware 1.4.01 idle capture uses `stl: null`, status 0 and blank progress. The app normalizes the model aliases and the structured MAC response, and trims the stored firmware string before matching commissioning records. The commissioning dialog and dispatch require an explicit empty model. If the controller reports completion without the queued filename, the job stays reserved for operator reconciliation. The registry and database schema are unchanged.

Verification on Windows. The suite ran 52 tests with 49 passing and three skips for Git's shell subprocess, directory symlinks and Linux flock. All four offscreen GUI tests passed in eight consecutive runs. The tests replay the captured idle and identity shapes and simulate the active, terminal and stop transitions.

Next. Install through **Check for Updates** on eShopStudentHost. Use [HARDWARE_TESTING.md](docs/HARDWARE_TESTING.md) to verify Polar4's onboard profile URLs and capture the native start, stop and terminal behavior before approving the corresponding operations.

## 0.3.0 in-app updates

Managed Debian installations now offer Check for Updates in maintenance mode. The app compares its installed commit with the configured upstream. The detached progress window waits for the station to exit, pins the approved revision, and runs the existing Debian update and rollback gates. It preserves the data directory, printer network, and demo option when reopening. A recovery marker blocks automatic restart after an unfinished cutover.

Verification. The Windows suite ran with PyQt5 and legacy Socket.IO dependencies. Of 45 tests, 42 passed and three platform-dependent Git, symlink and flock tests were skipped. All four offscreen GUI tests passed in eight consecutive runs. Coverage includes release comparison, a changed upstream, active queue protection, exit-before-update, both outcomes of the printer-idle prompt, and reopening with the original arguments. The full first in-app update on the deployed Debian/XFCE station remains pending.

Next. Install 0.3.0 once using the existing Debian updater, then verify Check for Updates in maintenance mode. On a subsequent release, use the GUI to exercise the actual handoff and restart.

## 0.2.1 queue navigation fix

The Debian updater rejected build `727b92b` during offscreen testing. The same failure reproduced with real PyQt5 on Windows. A fast model import completed before Model Preparation's first periodic refresh, leaving the profile selector empty and stopping enqueue before SQLite. Opening that view now loads available profiles immediately. The regression test suspends periodic refresh during staging, verifies the database insert, and then waits for the queue row.

Verification. The full Windows suite ran with PyQt5 and the legacy Socket.IO dependencies. Of 39 tests, 36 passed and three platform-dependent Git/symlink/flock checks were skipped. Both GUI tests passed in 12 consecutive offscreen runs. The updater regression exercises rejection before runtime activation and a successful retry through the orchestration, keeping persistent data and backups. The Linux updater still runs the complete suite before switching environments.

Next, rerun `sh scripts/update-debian.sh` with the Debian station closed and printers idle. The failed candidate stopped before cutover, so the installed environment remains the launch target.

## Maintenance commissioning workflow

Manage Printers now exposes Commission Printer for creating and editing per-serial, per-firmware settings. The dialog reads identity, MAC when available, fresh telemetry and the four original profile URLs. Explicit supervised checks cover the measured geometry, native print/profile review and individual control approvals. An atomic record update preserves other units and takes effect in the current app and on reconnect. Model Preparation, printer detail and the queue expose the same route when commissioning is needed. No storage schema or deployment path changed.

Windows verification. The suite completed with 32 passing tests and six environment-dependent skips. The simulator exercised add, onboard profile retrieval, approval, hot application, editing, and reconnect for both 17.10.11 idle shapes. Loopback HTTP validated profile download and rejected redirects and HTML. Python compilation passed. The offscreen Qt workflows were skipped because PyQt5 is unavailable on the Windows executor.

Next, install the committed update on Debian, run the offscreen GUI suite there, and use [HARDWARE_TESTING.md](docs/HARDWARE_TESTING.md) to commission the next connected unit under supervision.

## Polar3D idle readiness

The operator verified native printing on two firmware 17.10.11 units. Polar1 (P3D02412) reports status 0 with blank progress. Polar2 (P3D05429) reports status 0 with `Idle`. Both report no active file and emit `enablePrintFileUI`. The app now accepts the explicitly commissioned blank signature only with that event on the current connection and displays queue dispatch blockers by printer.

Windows verification. The full suite completed with 29 passing tests and five environment-dependent skips, including the Qt smoke test and legacy Socket.IO test. Python compilation passed. Next, install the committed update on Debian, review the existing `ready` fields using [HARDWARE_TESTING.md](docs/HARDWARE_TESTING.md), and supervise a print from the station queue on each unit.

## Debian updater and rollback

The operator reports that 0.1.0 is deployed on Debian 13/XFCE under `/data/Applications/PolarPrintStation` with the custom data root `/data/Printing/PolarPrintStation`. The 0.2.0 checkout adds staged updates, Git upstream support, read-only activity checks, snapshots for both profiles, transactional migrations, rollback/recovery, the XFCE update menu entry, and an About dialog with installed build identity. The Debian machine has not been updated from this development session.

Verification on the Windows development host. Of 30 tests, 25 passed and five were skipped due to Linux locking, Windows symlink and Git shell restrictions, or unavailable Qt and Socket.IO dependencies. Python compilation and the offline 0.2.0 wheel build passed. The wheel contains the injected Git build identity.

Next session. Follow [DEPLOYMENT.md](docs/DEPLOYMENT.md) to run `sh scripts/update-debian.sh --local` using the committed checkout on the Debian workstation. Verify the existing desktop and autostart launchers, the new updater menu entry, About, and a rollback/reinstall while the printers are idle. Repeat with the configured upstream after the operator establishes it. Keep the backup from the first upgrade.

## 0.1.0 development handoff

PolarPrintStation 0.1.0 is a local release candidate. The app, simulated multi-printer operation, native transport, camera, STL/OBJ preparation, persistent queue, CuraEngine export and Debian deployment material are implemented. Original third-party browser source is extracted under ignored `research/`. The workstation was not modified and there is no remote configured.

## Verification

- The Python 3.12 suite passes 18 tests with two skips. It covers message parsing and command payloads, a loopback multipart exchange, isolated reconnect, malformed status and interrupted upload, simulated upload and printing, pause/resume, recovery without replay, registry uniqueness, mesh validation, Cura argument generation and toolpath parsing, and JPEG frame assembly.
- Python compilation and an offline wheel build from a clean temporary copy passed. Wheel contents and both legacy dependency pins were checked. Debian installation, Qt display and a real CuraEngine run remain pending.
- This Windows sandbox did not resolve the package index. The dependency-sensitive Qt and legacy Socket.IO loopback tests were skipped. No physical printers were contacted. The Debian launcher generator compiled, but Git Bash could not start in this sandbox.

## Next task

Resume from the local repository. Read AGENTS.md, TASKS.md, ARCHITECTURE.md and docs/PRINTER_PROTOCOL.md, then inspect `git status --short --branch` and `git log -5 --oneline`. On Debian run `sh scripts/install-debian.sh`, then `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v`. Start `.venv/bin/polarprintstation --demo`, exercise the workflow in README.md, and run real CuraEngine export with the installed resource bundle. Record results before commissioning P3D02412 using docs/HARDWARE_TESTING.md.

## Known scope limits

The viewer handles one STL or OBJ at a time. 3MF and multiple-model arrangement are outside this implementation. Native maintenance supports source-derived calibration, home/center, raise Z and diagnostic G-code. General motion commands and external hardware G-code remain gated pending validation. Native heater, pause/resume, stop and start still need supervised hardware verification.
