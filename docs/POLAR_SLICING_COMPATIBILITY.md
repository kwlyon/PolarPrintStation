# Original Polar3D slicing compatibility

## Evidence from the controller

The saved 17.10.11 and 1.4.01 browser clients both request `printFile` with an STL URL and a controller-local configuration URL. The four configuration resources are distinct.

| Onboard profile | Controller file |
| --- | --- |
| 200 Center | `200center.cfg` |
| 320 Center | `320center.cfg` |
| 200 Radius | `200radius.cfg` |
| 320 Radius | `320radius.cfg` |

The P3D02412 image confirms that the 200 and 320 presets select 0.20 and 0.32 mm layers. Its Radius presets add 50 mm to the legacy X placement setting, and its Center presets use zero. These values are scoped to 17.10.11. Polar4 on 1.4.01 uses the existing legacy adapter and keeps its manual status refresh and telemetry safety requirements. Each station profile requires the actual reported serial and firmware, a matching commissioning record, an approved resource and positive measured dimensions.

The station sends the full, transformed STL only. The controller still performs native slicing. Experimental Cura output can be inspected or exported in Maintenance. The queue and upload interface do not accept that output.

## Provisioning onboard supports on 17.10.11

The four stock presets set `supportAngle = -1`. The controller reads presets from its runtime directory `/usr/share/polar3d/server/public/files/config/`. On firmware 17.10.11, each stock preset can have a separately approved Build Plate Only variant (`*-pps-support.cfg`, angle 60, placement 0) and an Everywhere variant (`*-pps-everywhere.cfg`, angle 60, placement 1). The printer's STL upload route cannot install config files.

The operator provisioned all 12 presets on Polar1 (P3D02412), rebooted it, and confirmed all 12 HTTP responses matched the expected bytes. The first supervised support print remains a separate hardware check.

1. Use the read-only inspection command below to capture all four stock configs from the idle printer. Generate the variants from that capture on the station. The output must be a fresh local directory.

   ```sh
   /data/Applications/PolarPrintStation/.venv/bin/python -m polarprintstation.native_supports \
     /path/to/captured-stock-configs /path/to/new-support-configs
   ```

2. For offline provisioning, power down the printer, remove its SD card and identify it on a Linux system by its device and partition layout. Make a verified full-card backup before any writes. On Polar1, mount partition 3 read-only first and check for the actual stock files under `<mountpoint>/upper/usr/share/polar3d/server/public/files/config/`. Confirm that this is the printer card and that the stock files used in generation match. Then mount that partition read-write for provisioning and copy the eight generated sibling files into that overlay directory with the same read permissions as the stock files. Preserve the existing stock files. If a sibling already exists, compare it and stop on unexpected differences. Unmount the card cleanly, return it to the powered-off printer, boot it, and compare the HTTP contents of all 12 files with the stock and generated files.
3. In **Maintenance → Commission Printer**, retrieve the presets, review and approve each desired variant alongside its stock counterpart, and complete the support verification checklist. In **Model Preparation**, select the base preset under **Onboard Profile** and the approved mode under **Supports**. The station checks the approved content again before issuing a start request. Supervise each first test print with a small centered overhang fixture.

Polar4 requires its own controller and slicer evidence before enabling native support variants. Ordinary stock printing remains available on both firmware versions.

## Debian CuraEngine

Debian Trixie provides CuraEngine 5.0 for ARM64 and installs its base definitions through the `cura` package. In Maintenance, select a specific commissioned printer and an onboard preset. The experimental workspace generates the machine and extruder definitions using the measured circular envelope. The 17.10.11 definition uses the image's 1.75 mm filament and 0.40 mm line width. For 1.4.01, PolarPrintStation reads the actual selected stock config over HTTP to obtain filament, width, first-layer height and placement. The preview assumes the original printer's 0.40 mm nozzle. Missing or unsupported legacy values stop automatic slicing. The advanced **Use custom Cura definitions** option remains available.

Generated profiles are for preview and export. The native G-code in the 17.10.11 image contains `G15` and `G16` around firmware-specific start and end routines. The experimental definitions omit those routines and mark the file as preview-only. The ARM64 smoke test covers the distribution fixture and both generated profile paths. Project code does not redistribute vendor config files, G-code, or Cura resources.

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
4. Verify local machine/extruder definitions for execution only after those comparisons. Any new device-side compatibility test requires explicit approval. No physical print has been initiated as part of this work.
