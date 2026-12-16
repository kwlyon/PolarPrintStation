# Hardware commissioning

## Starting evidence

The operator previously connected to P3D02412 at `192.168.10.101`. HTTP returned 200. The legacy Socket.IO client returned firmware `17.10.11`, 26 files, and controller status `1` / `Serial Connection`. That status inhibits physical starts. All current project tests use simulation or loopback.

## Read-only checks first

On the Debian workstation, install the station and run:

```sh
.venv/bin/python -m polarprintstation.inspect_printer 192.168.10.101 --seconds 20 --configs local/p3d02412-configs
```

The capture uses only the source-derived read queries and known configuration URLs. Use a fresh directory for each capture. Check that the UI shows the observed serial and version and that a printer with an unresponsive controller remains unavailable. Confirm uncabled and reconnected behavior. Check the camera at `http://192.168.10.101:8080/?action=stream` if enabled.

## Supervised checkout

1. With the station in read-only mode, observe the original local interface on one printer. Establish its physical stop procedure before any heating or motion. Identify a genuinely idle status signature and observe when its file field becomes clear. Verify the connection-only and fault cases.
2. Review the captured onboard configuration contents and verify build-plate diameter, printable height, material temperature ceiling, coordinate conventions, and allowable motion with that exact unit. Record the approved configurations by name. Keep unverified profiles disabled.
3. Under supervision, verify heater-off and target regulation, homing and centering, and the native calibration commands separately. Use only verified limits. Check that cold extrusion and unapproved manual motion are unavailable.
4. Upload a small member-verified STL and use a single approved onboard configuration on a clear plate. Observe slicing, heating, actual extrusion, elapsed time, filenames, and native status transitions. Record pause, resume, cold pause, filament change, stop and completion separately. A socket response alone does not establish motion or printer state.
5. Observe a disconnect during a supervised print and confirm its physical behavior before reconnecting. Confirm stale commands are inhibited, no job restarts itself and an occupied plate requires operator action. Test a print started in the original interface and verify the station never sends a competing start.
6. Enable only the capabilities recorded below. Repeat as necessary for a different printer or firmware. Test the station against the captured state signatures before enabling student use.

## Commissioning record

Copy `profiles/commissioned.example.json` to `live/commissioned.json` under the station data root and populate its array with one object per commissioned unit. Restart the station after edits. The empty sample enables read-only status, file listing and active camera viewing. Populate values only from the technician's observations.

| Field | Value to supply |
| --- | --- |
| serial, firmware | Exactly as returned by getVersion |
| ready | Two-element array of observed integer status code and idle progress string. The empty string is allowed only with code 0 and requires a current-session `enablePrintFileUI` event |
| complete | Optional two-element array of observed terminal status code and exact progress string |
| profiles | Array of exact display names from the inspected onboard configs, such as `200 Center` after verification |
| diameter_mm, height_mm | Measured permitted circular printing envelope. Both required for locally prepared STL dispatch |
| max_temperature_c | Approved extruder limit. Required for the explicit temperature controls |
| controls | Verified keys from `heat`, `motion`, `calibration`, `filament`, `console`, `delete`, `camera`, `pause`, `resume`, `cold_pause`, `stop`, `estimate_seconds` |

For the two observed 17.10.11 units, review the matching records in `/data/Printing/PolarPrintStation/live/commissioned.json`. Set only the `ready` field for Polar1 (P3D02412) to `[0, ""]` and for Polar2 (P3D05429) to `[0, "Idle"]` if their current values differ. Preserve their measured geometry, profiles, and other commissioned capabilities. Restart the station after editing. An empty signature requires an explicit empty progress field, an explicit null or empty active file, fresh telemetry, a matching identity, and the latest print-UI event on that connection to be `enablePrintFileUI`. A disable event or reconnect removes that authorization. A `Serial Connection` progress message never authorizes printing.

Select a queued job to see all currently unmet start conditions grouped by printer. The app still checks that a local STL fits the selected build volume before asking the operator to confirm a clear plate.

Save an observation for each test in the table below.

| Date | Unit / firmware | Command or observation | Status and response | Physical outcome |
| --- | --- | --- | --- | --- |
| Prior operator test | P3D02412 / 17.10.11 | Read-only connect / getVersion / getStlFiles | HTTP 200, 26 files, 1 / Serial Connection | Printer-controller readiness unknown |
| 2026-12-16, operator observation | Polar1 / P3D02412 / 17.10.11 | Native interface at 192.168.10.101 | Status 0, empty progress string, file null, repeated `enablePrintFileUI` | Native print succeeded |
| 2026-12-16, operator observation | Polar2 / P3D05429 / 17.10.11 | Native interface at 192.168.10.102 | Status 0, progress `Idle`, file null, repeated `enablePrintFileUI` | Native print succeeded |

A software stop depends on a working network and firmware. Use the established physical stop procedure when required. Record whether the machine continues after link loss. Before considering external G-code, inspect a known working file and the complete conversion path on this firmware, including coordinate conventions, extrusion and machine limits. The current release only exports external G-code.
