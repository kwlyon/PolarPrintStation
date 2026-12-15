# Project status

PolarPrintStation 0.1.0 is a local release candidate. The app, simulated multi-printer operation, native transport, camera, STL/OBJ preparation, persistent queue, CuraEngine export and Debian deployment material are implemented. Original third-party browser source is extracted under ignored `research/`. The workstation was not modified and there is no remote configured.

## Verification

- The Python 3.12 stdlib suite passes 17 tests with two skips. It covers parser and command payloads, a real loopback multipart exchange, isolated reconnect, simulated upload and printing, pause/resume, recovery without replay, registry uniqueness, mesh round trips and circular validation, Cura argument generation and toolpath parsing, and JPEG frame assembly.
- The Python files compile. Build/install procedures, Qt display and real CuraEngine must still be exercised on Debian.
- This Windows sandbox does not resolve the external package index. PyQt5 and the legacy Socket.IO dependencies could not be installed, so the opt-in dependency tests were skipped. No physical printers were contacted. Git Bash is unavailable to this sandbox, so the Debian script has not been executed here.

## Next task

Resume from the local repository. Read AGENTS.md, TASKS.md, ARCHITECTURE.md and docs/PRINTER_PROTOCOL.md, then inspect `git status --short --branch` and `git log -5 --oneline`. On Debian run `sh scripts/install-debian.sh`, then `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v`. Start `.venv/bin/polarprintstation --demo`, exercise the workflow in README.md, and run real CuraEngine export with the installed resource bundle. Record results before commissioning P3D02412 using docs/HARDWARE_TESTING.md.

## Known scope limits

The viewer handles one STL or OBJ at a time. 3MF and multiple-model arrangement are outside this implementation. Native maintenance supports source-derived calibration, home/center, raise Z and diagnostic G-code. General motion commands and external hardware G-code remain gated pending validation. Native heater, pause/resume, stop and start still need supervised hardware verification.
