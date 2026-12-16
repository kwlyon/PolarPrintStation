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

The operator verified two distinct idle signatures on firmware 17.10.11. Polar1 (P3D02412) reports `[0, ""]` and Polar2 (P3D05429) reports `[0, "Idle"]`. Both report `file: null`, repeatedly emit `enablePrintFileUI`, and can print through the native interface. Blank progress requires its own commissioned signature and explicit print enable on the current connection. Code 0 alone conveys no ready state.

## Firmware 1.4.01

Polar4 (P3D01032) connects, responds to `getStlFiles`, and emits `enablePrintFileUI`. The observed `getVersion` reply is an array with one identity object and a trailing newline in `currentVersion`. The observed `getMAC` reply is an array with one `wlan0MAC` object. The station trims the version and accepts both the structured MAC and the scalar MAC shown by newer firmware.

Its idle frame reports status 0, blank progress, `stl: null`, `config: null` and job ID 0. The parser keeps the raw frame for diagnostics and normalizes either `stl` or `file` to the active model basename. Null and the exact empty string explicitly clear the model. Missing, malformed or conflicting fields leave it unknown. If both names appear, both must normalize to the same value. The station still requires fresh telemetry, verified identity, the commissioned idle signature and the current session's print enable for Polar4.

The local interface source in the repository's research archive uses `file` in its status display. It sends `printFile` with `job_id`, `config_file`, `stl_file`, `file_name` and `isLocal`, and sends `killJob` without a payload. That source supplies the four `/files/config/*.cfg` paths in the table above. Polar4's captures establish the read-side differences. Its native command payloads, profile URLs and running and terminal frames still need hardware confirmation. The station uses the existing command format and checks the known configuration paths individually on the registered printer. Discovery reports an error for each unavailable or invalid profile, and no alternate command is replayed when a start is uncertain.

While a legacy job runs, only matching model telemetry confirms that it belongs to the queue. Automatic completion requires the commissioned terminal signature and matching model name. If firmware clears the model before completion can be attributed, the queue keeps the job reserved for review. An explicit clear idle frame after an approved stop confirms cancellation. The idle frame by itself cannot determine how an unobserved print ended.

The browser maps network status values 1 to Ethernet, 2 to Wi-Fi and 3 to hotspot. The app reports this response as diagnostic data. Temperature targets go over the wire as strings, and diagnostic G-code is a single string. File paths supplied by the device are diagnostic data. HTTP upload is followed by a fresh file-list check before native dispatch. Reported estimatedTime requires unit verification before the app displays it as estimated seconds on physical printers.

The demo and loopback HTTP tests exercise application behavior. The real Socket.IO dependency test, camera, uploads, temperature and print controls still require the checks in HARDWARE_TESTING.md. **Commission Printer** reads the four known configuration files from the registered printer for operator review. Profile retrieval uses bounded direct HTTP requests and rejects redirects and HTML responses. The read-only inspection command can also capture the files on the isolated network.

The [python-socketio compatibility chart](https://python-socketio.readthedocs.io/en/stable/intro.html#version-compatibility) lists the legacy pairing.
