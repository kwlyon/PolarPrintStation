# Hardware commissioning

## Starting evidence

The operator previously connected to P3D02412 at `192.168.10.101`. HTTP returned 200. The legacy Socket.IO client returned firmware `17.10.11`, 26 files, and controller status `1` / `Serial Connection`. That status inhibits physical starts. All current project tests use simulation or loopback.

## Read-only checks first

On the Debian workstation, install the station and run:

```sh
.venv/bin/python -m polarprintstation.inspect_printer 192.168.10.101 --seconds 20 --configs local/p3d02412-configs
```

The capture uses only the source-derived read queries and known configuration URLs. It saves validated configuration text and reports individual download failures. Use a fresh directory for each capture. Check that the UI shows the observed serial and version and that a printer with an unresponsive controller remains unavailable. Confirm uncabled and reconnected behavior. Check the camera at `http://192.168.10.101:8080/?action=stream` if enabled.

## Supervised checkout

1. With the station in read-only mode, observe the original local interface on one printer. Establish its physical stop procedure before any heating or motion. Identify a genuinely idle status signature and observe when its file field becomes clear. Verify the connection-only and fault cases.
2. Review the captured onboard configuration contents and verify build-plate diameter, printable height, material temperature ceiling, coordinate conventions, and allowable motion with that exact unit. Record the approved configurations by name. Keep unverified profiles disabled.
3. Under supervision, verify heater-off and target regulation, homing and centering, and the native calibration commands separately. Use only verified limits. Check that cold extrusion and unapproved manual motion are unavailable.
4. Upload a small member-verified STL and use a single approved onboard configuration on a clear plate. Observe slicing, heating, actual extrusion, elapsed time, filenames, and native status transitions. Record pause, resume, cold pause, filament change, stop and completion separately. A socket response alone does not establish motion or printer state.
5. Observe a disconnect during a supervised print and confirm its physical behavior before reconnecting. Confirm stale commands are inhibited, no job restarts itself and an occupied plate requires operator action. Test a print started in the original interface and verify the station never sends a competing start.
6. Enable only the capabilities recorded below. Repeat as necessary for a different printer or firmware. Test the station against the captured state signatures before enabling student use.

## Commission a printer in the maintenance GUI

1. Enter maintenance mode and open **Manage Printers**. Add the printer by its configured address if needed. Select it and choose **Commission Printer**.
2. Compare the discovered serial, firmware, MAC if reported, and live status with the physical printer. The dialog reads telemetry and the four known onboard configuration URLs. Wait for the verified idle signature and use **Review file** to inspect each retrieved profile before approving it.
3. On **Printable limits**, confirm or edit the suggested 190 mm diameter and 140 mm height after measuring the usable envelope. Set a verified heater ceiling before approving heater controls. If you have observed a distinct terminal status after a native print, record its code and progress in the optional completion fields.
4. Use the native interface and supervise the checks described above. Approve each verified operation on **Approved controls**, then complete the **Verification checklist** and save. Commissioning responds immediately in the station and remains tied to the unit's serial and firmware.
5. To review or edit an existing record, select the same printer in **Manage Printers** and reopen **Commission Printer**. Previously approved profiles and controls are preselected. You can review saved values while the printer is offline. To save, reconnect and verify the current identity, live idle status and checklist. A job reserved to the printer must be resolved first.

The dialog stores records in the existing `live/commissioned.json` under the station data root. Demo mode keeps its own records. Updating one unit preserves the records for other serials and firmware versions. The registry and jobs remain in SQLite. Legacy grouped heat, motion and calibration approvals appear as individual controls in the editor, so existing approvals can be narrowed as needed.

### Record fields

| Field | Value to supply |
| --- | --- |
| serial, firmware | Identity from getVersion with surrounding firmware whitespace removed |
| ready | Two-element array of observed integer status code and idle progress string. The empty string is allowed only with code 0 and requires a current-session `enablePrintFileUI` event |
| complete | Optional two-element array of observed terminal status code and exact progress string |
| profiles | Array of exact display names from the inspected onboard configs, such as `200 Center` after verification |
| diameter_mm, height_mm | Measured permitted circular printing envelope. Both required for locally prepared STL dispatch |
| max_temperature_c | Approved extruder limit. Required for the explicit temperature controls |
| controls | Individual verified operations selected in the dialog. Existing records can also contain the legacy `heat`, `motion`, and `calibration` groups. |

The two observed 17.10.11 units detect different ready signatures in the dialog. Polar1 (P3D02412) reports `[0, ""]` and Polar2 (P3D05429) reports `[0, "Idle"]`. An empty signature requires an explicit empty progress field, an explicit null or empty active file, fresh telemetry, a matching identity, and the latest print-UI event on that connection to be `enablePrintFileUI`. A disable event or reconnect removes that authorization. A `Serial Connection` progress message never authorizes printing.

### Verify Polar4 (1.4.01)

After installing 0.4.0, open **Maintenance → Manage Printers → Polar4 → Commission Printer**. Expect serial P3D01032, firmware `1.4.01`, a reported MAC, and ready signature `[0, ""]` from `stl: null` with native print enable. The shell diagnostic can record the same evidence and report which profile files the printer serves:

```sh
.venv/bin/python -m polarprintstation.inspect_printer 192.168.10.104 --seconds 20 --configs local/polar4-configs
```

1. Physically verify idle and a clear plate. If job status is stale, select **Refresh printer status**, confirm idle, and check that a new `statusUpdate` and `enablePrintFileUI` arrive. Repeat while physically idle to establish whether each connection reliably sends a fresh snapshot. During a supervised native print, observe the existing socket without intentionally reconnecting. Record whether status stays fresh and whether the model name agrees.
2. Review the four onboard profiles. Measure the usable diameter and height and verify the proposed 190 × 140 mm limits. Approve a heater ceiling only after physical verification, starting from the editable 200 °C proposal. Verify temperature and the camera on the actual device. If inspecting `M105` in the original maintenance interface, record the complete read-only response and whether it reports a target.
3. Supervise a small print in the original interface on a clear plate. Compare the upload path, start payload and selected profile against [PRINTER_PROTOCOL.md](PRINTER_PROTOCOL.md). Record running and terminal frames, pause and both special resume states if you intend to approve them, and the hardware stop outcome. Leave the optional completion signature unset if the controller returns directly to idle.
4. Approve only the verified profiles and controls. Reconfirm current idle in the dialog just before saving. If status went stale while reviewing, refresh again while physically idle. The dialog retains the same printer's draft and asks for fresh idle confirmation. Interactive calibration and EEPROM changes use the original interface under supervision.
5. Dispatch a small job from the station under supervision. Confirm the queue associates its model, stop and completion with the correct job. If the outcome becomes uncertain, inspect and reconcile it before any retry.

Model Preparation, the printer detail view, and the queue offer **Commission Printer** when commissioning is needed. Select a queued job to see currently unmet start conditions grouped by printer. For local jobs, the station checks that the STL fits the selected build volume before asking the operator to confirm a clear plate.

Save an observation for each test in the table below.

| Date | Unit / firmware | Command or observation | Status and response | Physical outcome |
| --- | --- | --- | --- | --- |
| Prior operator test | P3D02412 / 17.10.11 | Read-only connect / getVersion / getStlFiles | HTTP 200, 26 files, 1 / Serial Connection | Printer-controller readiness unknown |
| 2026-12-16, operator observation | Polar1 / P3D02412 / 17.10.11 | Native interface at 192.168.10.101 | Status 0, empty progress string, file null, repeated `enablePrintFileUI` | Native print succeeded |
| 2026-12-16, operator observation | Polar2 / P3D05429 / 17.10.11 | Native interface at 192.168.10.102 | Status 0, progress `Idle`, file null, repeated `enablePrintFileUI` | Native print succeeded |
| 2026-12-16, operator capture | Polar4 / P3D01032 / 1.4.01 | Socket.IO at 192.168.10.104 | Status 0, blank progress, `stl: null`, `enablePrintFileUI`, structured MAC | Idle observed. Native print, stop and completion capture pending |

A software stop depends on a working network and firmware. Use the established physical stop procedure when required. Record whether the machine continues after link loss. Before considering external G-code, inspect a known working file and the complete conversion path on this firmware, including coordinate conventions, extrusion and machine limits. The current release only exports external G-code.
