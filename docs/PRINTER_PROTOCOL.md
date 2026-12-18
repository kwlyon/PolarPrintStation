# Native Polar3D protocol

The user-supplied polar_research.zip has SHA-256 715D69B2DFED8333F6FE0AEA2D266E65752D0631CCB0A95D41C9D2607046EA36. It contains the browser client. Line numbers below refer to polar_interface.html unless noted.

| Feature | Browser evidence | Hardware evidence supplied by operator |
| --- | --- | --- |
| Socket.IO | io() at 698, bundled socket.io.js Socket.IO revision 4 | socketio 4.6.1 / engineio 3.14.2 connected |
| Identity | getVersion at 1616, 1632–1636, array of identity objects | P3D02412, firmware 17.10.11 |
| Status | statusUpdate at 1372–1438, temperature scalar at 1361–1364 | code 1, Serial Connection, 21.4 °C, job ID 0 |
| Files | getStlFiles at 1595–1615, name and path entries | 26 objects, including 3DBenchy-Thing763622.stl |
| Other queries | getNetworkStatus at 1579–1592. checkCamera and getMAC at 1617–1619, MAC shown at 1627 | No network-status response captured |
| Upload | POST /uploadStl, multipart stlFile, 328–332 and 1445–1453 | Pending |
| Native start | printFile at 926–937 and 1470–1494, job_id string 123, local flag 1, printer-loopback config and printer-address file URL | Pending |
| Profiles | Four filenames at 313–316. G-code recognized at 732–737 | Contents and execution pipeline pending |
| Camera | camOn / camOff at 750–760. changeSource at 1439–1440 uses HTTP port 8080 | Pending |
| Job controls | killJob, coldPause, changeFilament, pauseJob and resumeJob at 1112–1145, no payload | Pending |
| Maintenance | calibrationWizzard, lightsOff, zAxisUp, homeAndCenter, zcal, xcal, ycal, toggleCamera at 804–859, no payload | Pending |
| Calibration | calibration and calDone at 763–770. calAdjust at 983–1010 and 1216–1235, request without payload, responds with offset data | Pending |
| Other controls | deleteFile takes filename at 950–957, setTemperature takes string at 1499–1510, gCode takes string at 1512–1521 | Pending |
| Replies | cmdResponse text at 1239–1254, genericMessage at 1269, disablePrintFileUI and enablePrintFileUI at 1841–1847 | Pending |

The browser shows Pause for code 3, Resume for 4, Resume from Cold Pause for 9 and Resume Printing after filament change for 10. It hides job controls at 0/1/6 and blocks at 8. These associations describe browser behavior. Code 1 does not authorize print start. Confirm a ready signature and terminal transitions during commissioning. An event emission alone cannot establish execution.

Both captured browser clients hide active-print controls at code 6 and separately use `enablePrintFileUI` and `disablePrintFileUI` to control the print button. In the station, a fresh code-6 packet from a commissioned printer can permit dispatch if it explicitly clears the active model, has well-formed progress consistent with an ended print, and the current socket has seen native print enable since its last observed activity or start request. The usual identity, file list, profile, queue and plate checks still apply.

The operator verified two idle signatures on firmware 17.10.11. Polar1 (P3D02412) reports `[0, ""]` and Polar2 (P3D05429) reports `[0, "Idle"]`. Both report `file: null`, repeatedly emit `enablePrintFileUI`, and can print through the native interface. Polar3 subsequently reported `[0, "Idle"]` with blank progress in its commissioning record. The station accepts either variant for records commissioned with one of the pair. A reported blank progress field still requires explicit print enable on the current connection. Code 0 alone conveys no ready state.

As of 0.4.2 the station uses **Open printer web controls** for heater, homing, calibration and other manual adjustments. The tables document the original clients' wire protocol. Commissioned print controls, including **Change Filament** in Maintenance, remain available on the printer page.

## Firmware 1.4.01

The user-supplied `polar4-research.zip` has SHA-256 `8C5F1E603F7AEF858FB10AAA9245E2E18508609E995DBFC934E4519546D5C3E6`. It contains `polar4.html` and the Socket.IO bundle from Polar4. Both bundles declare Engine.IO revision 3 and Socket.IO revision 4. The station selects the adapter from the whitespace-trimmed firmware version after matching identity. Other versions allow read-only diagnostics.

| Feature | Comparison and Polar4 source evidence |
| --- | --- |
| Identity and files | Polar4 responds with `1.4.01\n`, a one-object MAC array with `wlan0MAC` and optionally `eth0MAC`, and relative stored paths such as `public/files/stl/part.stl`. The page selects the returned filename. The station validates its basename and builds the request within the configured printer's own STL directory. See lines 1484–1496 and 1533–1545. |
| Profile discovery and upload | Both pages use the same four `/files/config/*.cfg` URLs and multipart POST to `/uploadStl` with field `stlFile`. Onboard configurations must be retrieved and inspected before approval. See lines 158–177. |
| Dispatch and file deletion | Both pages send `printFile` with string `job_id` of `123`, loopback `config_file`, printer-address `stl_file`, `file_name`, and integer `isLocal` of 1. `deleteFile` takes a single filename. See lines 748–780 and 1317–1343. |
| Print controls | Both use `killJob`, `pauseJob`, `resumeJob`, `coldPause` and `changeFilament` without a payload. Polar4 uses `resumeColdPause` for status 9 and `resumeChangeFilament` for status 10. Status 4 uses ordinary resume, and status 3 is printing. See lines 1071–1113 and 1263–1295. |
| Maintenance | Modern firmware keeps its dedicated events. Polar4 uses `gCode` for the heater and fan, double home and centering, a relative Z raise followed by absolute mode, and `M501` to reload saved settings. Each translation requires a fresh, matching controller session and its own approval. The interactive legacy calibration and EEPROM writing stay in the original interface. See lines 647–742 and 1349–1365. |
| Camera | Polar4's browser uses HTTP port 8080 with `/?action=stream` or `/?action=snapshot`. The station tries the stream and can fall back to snapshots. Polar4 receives no modern camera-toggle or status command. See lines 1128–1135 and 1298–1304. |

Polar4's captured idle frame reports status 0, blank progress, `stl: null`, `config: null` and job ID 0. An explicit null or exact empty string clears the active model. Missing, malformed or conflicting fields leave it unknown. The station requires fresh job status, verified identity, matching commissioning and native print enable on the current connection for blank progress.

The legacy browser handles `statusUpdate` and `temperature` independently. Its startup queries and reconnect handler show no supported read-only job-status polling event. One operator capture received a status packet after opening a connection. Repeated connections and their physical effect during a print are unverified. **Refresh printer status** is an explicit maintenance action for a physically confirmed idle unit. It also accepts a stale post-print frame if the last evidence meets the post-print clearance conditions. It refuses an occupied queue or evidence of controller activity, drops the old session's authorization and waits for real status and enable events on the new socket. It never reconnects automatically just because status is stale.

The captured idle status has temperature 0 and no target or bed value, followed by a separate ambient measurement. The adapter treats the idle status zero as a placeholder and timestamps actual measurements separately. No Polar4 `M105` response was captured. The original page displays arbitrary, possibly fragmented `cmdResponse` text. The station does not issue `M105` automatically or infer targets from those responses. It displays a firmware-reported target when available and labels any last requested target separately.

While a legacy job runs, only matching model telemetry confirms that it belongs to the queue. If a job is tracked on the same connection until the controller clears it and confirms readiness, the queue releases the reservation. The commissioned terminal signature can confirm completion. A return to idle with an unknown outcome is recorded as **Ended**. Missing or malformed model fields or a connection loss can still require reconciliation. An explicit clear idle frame after an approved stop confirms cancellation.

The browser maps network status values 1 to Ethernet, 2 to Wi-Fi and 3 to hotspot. The app reports this response as diagnostic data. Temperature targets go over the wire as strings, and diagnostic G-code is a single string. File paths supplied by the device are diagnostic data. HTTP upload is followed by a fresh file-list check before native dispatch. Reported estimatedTime requires unit verification before the app displays it as estimated seconds on physical printers.

The simulator and loopback servers exercise the network stack and reconnect logic. Camera, uploads, temperature and print controls on the physical unit require the checks in HARDWARE_TESTING.md. **Commission Printer** reads the four known configuration files from the registered printer for operator review. Profile retrieval uses bounded direct HTTP requests and rejects redirects and HTML responses. The read-only inspection command can also capture the files on the isolated network.

The [python-socketio compatibility chart](https://python-socketio.readthedocs.io/en/stable/intro.html#version-compatibility) lists the legacy pairing.
