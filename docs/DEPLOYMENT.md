# Deployment

## Debian 13 and XFCE

Place the checkout in a stable directory owned by the station account. With Python, venv and the Qt X11 libraries installed, run from the project root as the target user:

```sh
sh scripts/install-debian.sh
.venv/bin/polarprintstation --demo
```

The script creates the virtual environment, installs the app and adds an XFCE menu entry for the live station. Start the demo from the terminal. If the admin needs to provision Python or Qt X11 libraries, do that separately with the workstation package manager. For offline installation, build a compatible wheelhouse beforehand with `python -m pip wheel -w wheelhouse .` on a matching Debian/Python environment and install with `python -m pip install --no-index --find-links wheelhouse polarprintstation` in the station venv. The installer uses Python packages and does not alter the private Ethernet configuration.

To import the four planned addresses as disabled registry entries:

```sh
.venv/bin/polarprintstation --import-printers profiles/printers.example.json
```

Use **Enter maintenance → Manage printers** to add or enable an individual printer, then verify identity and firmware. Existing addresses or serials are preserved when importing. The default subnet is `192.168.10.0/24`. Override it explicitly with `--printer-network` for a different isolated printer subnet. The university Wi-Fi path stays independent of Ethernet. The app does no discovery scans.

## Local data and backup

Live data defaults to `${XDG_DATA_HOME:-$HOME/.local/share}/polarprintstation/live` on Linux or `%LOCALAPPDATA%\polarprintstation\live` on Windows. `--data-dir /path/to/root` selects a different parent for the isolated `live` and `demo` directories. Start the app with the same argument after moving the data. The queued models store absolute paths, so restore to the original location when retaining old queue entries, or requeue model backups after a location change.

Exit the application, then copy the entire live data directory, including `station.sqlite3`, any accompanying WAL files, `commissioned.json` and `models/`. Restore that directory while the application is closed. Keep backup permissions at least as restrictive as the original. Schema setup occurs on first launch. For a version upgrade, back up the data, reinstall from the new checkout using the same venv, and test in demo mode.

The station keeps a small rotating `station.log` beside the database. Use the printer detail view for live raw telemetry and recent native command responses.

Maintenance mode in the GUI is operational separation. A shared Linux account still has its filesystem and Ethernet permissions. For enforced separation, administratively restrict maintenance files and printer-network access to a trusted Linux account or an authenticated broker service on a dedicated host. Students need no administrator password.

## Offline slicing

Set the CuraEngine executable and select a machine definition matching the installed CuraEngine version. Add the matching extruder definition if the machine requires it. If inherited resources cannot be found, start the app with `CURA_ENGINE_SEARCH_PATH` set to Cura's definitions and extruders directories. Cura packages differ in binary and resource paths. Use the CuraEngine version already installed on the station. Exported G-code is a local file; this workflow has no native printer submission route.

## Troubleshooting

- **No printers.** Enable a registered address from maintenance mode. Verify the expected Ethernet address and subnet with shop IT.
- **Online but unavailable.** Open diagnostics. Controller readiness is independent of the Pi and Socket.IO connection. Verify telemetry and commission the specific unit.
- **Cannot start.** Check current status, expected serial, the approved native profile, the measured build envelope, and any queue item needing review.
- **Qt platform plugin fails.** Verify the host's Qt X11 runtime requirements, then rerun `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v` for an offscreen test.
- **Camera unavailable.** Verify port 8080 on the configured printer and whether its stream is enabled. Camera failures leave the printer session running.
- **CuraEngine fails.** Match the machine and extruder resource versions to the executable and consult the failure output in the app.
