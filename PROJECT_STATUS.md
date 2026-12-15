# Project status

PolarPrintStation 0.1.0 is a local release candidate. The app, simulated multi-printer operation, native transport, camera, STL/OBJ preparation, persistent queue, CuraEngine export and Debian deployment material are implemented. Original third-party browser source is extracted under ignored `research/`. The workstation was not modified and there is no remote configured.

## Verification

- The Python 3.12 suite passes 18 tests with two skips. It covers message parsing and command payloads, a loopback multipart exchange, isolated reconnect, malformed status and interrupted upload, simulated upload and printing, pause/resume, recovery without replay, registry uniqueness, mesh validation, Cura argument generation and toolpath parsing, and JPEG frame assembly.
- Python compilation and an offline wheel build from a clean temporary copy passed. Wheel contents and both legacy dependency pins were checked. Debian installation, Qt display and a real CuraEngine run remain pending.
- This Windows sandbox did not resolve the package index. The dependency-sensitive Qt and legacy Socket.IO loopback tests were skipped. No physical printers were contacted. The Debian launcher generator compiled, but Git Bash could not start in this sandbox.

## Next task

Resume from the local repository. Read AGENTS.md, TASKS.md, ARCHITECTURE.md and docs/PRINTER_PROTOCOL.md, then inspect `git status --short --branch` and `git log -5 --oneline`. On Debian run `sh scripts/install-debian.sh`, then `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v`. Start `.venv/bin/polarprintstation --demo`, exercise the workflow in README.md, and run real CuraEngine export with the installed resource bundle. Record results before commissioning P3D02412 using docs/HARDWARE_TESTING.md.

## Known scope limits

The viewer handles one STL or OBJ at a time. 3MF and multiple-model arrangement are outside this implementation. Native maintenance supports source-derived calibration, home/center, raise Z and diagnostic G-code. General motion commands and external hardware G-code remain gated pending validation. Native heater, pause/resume, stop and start still need supervised hardware verification.
