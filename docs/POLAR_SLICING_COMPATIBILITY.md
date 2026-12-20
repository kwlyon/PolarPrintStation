# Original Polar3D slicing compatibility

## Evidence from the controller

The saved 17.10.11 and 1.4.01 browser clients both request `printFile` with an STL URL and a controller-local configuration URL. The four configuration resources are distinct.

| Onboard profile | Controller file |
| --- | --- |
| 200 Center | `200center.cfg` |
| 320 Center | `320center.cfg` |
| 200 Radius | `200radius.cfg` |
| 320 Radius | `320radius.cfg` |

The labels do not establish nozzle diameter, bed origins, exact kinematics, extrusion calibration, or Cura equivalents. The controllers differ in service actions, telemetry and stored-file handling. Polar4 on 1.4.01 uses the existing legacy adapter and keeps its manual status refresh and telemetry safety requirements. Both firmware versions keep their own entries in the versioned native profile registry. Each entry requires the actual reported serial and firmware, a matching commissioning record, an approved resource and positive measured dimensions. An unsupported firmware has no selectable prepared-model profile.

The station sends the full, transformed STL only. The controller still performs native slicing. The student workflow exposes commissioned native presets without presenting local controls whose settings the controller would ignore. Experimental Cura output can be inspected or exported in maintenance mode. The queue and upload interface do not accept that output.

## Debian CuraEngine

Debian Trixie provides CuraEngine 5.0 for ARM64 and installs the machine, extruder and inherited definition resources through the `cura` package. The experimental workspace searches those resources and lets a maintainer check the engine version. The installation script verifies that the package resources are present. The ARM64 smoke test uses Debian's Ultimaker 2 definitions solely as an engine and resource compatibility fixture. The distribution file list has no original Polar3D definition. Project code does not redistribute Cura resources.

- [Debian ARM64 CuraEngine package](https://packages.debian.org/trixie/arm64/cura-engine)
- [Debian Cura resource file list](https://packages.debian.org/trixie/all/cura/filelist)

## Evidence needed for local Polar3D slicing

1. With authorized station access, use the existing read-only inspection command on one controller per firmware. Use an empty, private output directory on the Pi. Keep raw responses and controller config files in station storage.

   ```sh
   /data/Applications/PolarPrintStation/.venv/bin/python -m polarprintstation.inspect_printer \
     192.168.10.101 --printer-network 192.168.10.0/24 --seconds 12 \
     --configs /data/Printing/PolarPrintStation/slicing-capture-modern
   /data/Applications/PolarPrintStation/.venv/bin/python -m polarprintstation.inspect_printer \
     192.168.10.104 --printer-network 192.168.10.0/24 --seconds 12 \
     --configs /data/Printing/PolarPrintStation/slicing-capture-legacy
   ```

2. Compare every returned configuration within and across firmware generations. Record exact differences in placement, volume, material and extrusion settings. Record which features each firmware exposes through its native interface.
3. Acquire known-good G-code and its source STL from previous native slices, if available through authorized, read-only access. Use centered and off-center samples. Determine whether the controller or slicer applies the cartesian-to-polar transform. Compare homing, start/end sequences, axes and coordinates, travel, extrusion modes, temperature parameters and machine-specific command support.
4. Build and verify separate local machine/extruder definitions only after those comparisons. Any new device-side compatibility test requires explicit approval. No physical print has been initiated as part of this work.
