# Model preparation overhaul

## Three onboard support modes and Pi launcher cutover

- Baseline is Pi prerelease `634db96`. The operator verified all 12 Polar1 presets byte-for-byte over HTTP after reboot. The first supervised support print remains pending. No printer operations were performed during implementation.
- No support patch was found in the workspace. Implemented all three modes with separate selectors. Build Plate Only retains its old job identifiers and approval field. Everywhere uses a separate approval field so the prior release can read commissioning records after rollback. Both modes retain the printer-specific content check just before dispatch.
- The deployed updater loads its code before it swaps the runtime. The new application therefore migrates desktop, menu, and autostart entries on the first successful live start from the active managed runtime. It changes the launcher command and preserves the user's other entry fields. Both migrated and pending entries remain usable at rollback, and the temporary wrapper is retained. After a terminal installation, the standard command is `/data/Applications/PolarPrintStation/.venv/bin/polarprintstation --data-dir /data/Printing/PolarPrintStation`.
- Windows offscreen discovery ran 113 tests with 110 passes and three Linux-only skips. The ARM64 fixture now exercises live startup with all three temporary launcher entries after the transactional update, then rolls back. Native ARM64 results require the GitHub workflow run after the Pi branch is pushed.
- Resume by checking branch and tag, then verifying and publishing `pi-arm64-v0.4.6-r3` after the operator pushes. Continue with the native ARM64 result, verify launcher behavior on the station, and record any supervised print separately.

## Deferred Cura G-code hardware test

Resume when the operator asks to revisit printing Cura output. Use Polar1 on 17.10.11 first. Slice the same small fixture through its onboard slicer and modern Cura, then compare coordinate modes, motion, extrusion, and the exact native startup and shutdown sequences against the saved P3D02412 image and a known-good native output. If those checks pass, add an explicit Maintenance-only test action for Polar1. Use output built for that verification, require an operator to confirm and supervise the first print, and keep the student queue on native STL. Evaluate Polar4 separately. No implementation or hardware test was started for this checkpoint.

## Onboard supports and automatic Cura definitions

- Work starts from Pi prerelease `05f0276` on `pi-arm64`. Keep changes local until the operator pushes, then publish the new Pi prerelease.
- The read-only P3D02412 SD-card image confirmed firmware 17.10.11, four shipped profiles with `supportAngle = -1`, and a working config with an appended 60° support setting. Controller source confirms local STL jobs use only the filename to copy a config from the printer's existing config directory, then invoke the bundled legacy CuraEngine. The HTTP routes provide STL upload and read access to configs. No config upload is available.
- Plan: provide a local helper to generate separate support variants from the actual stock files. Require retrieval and explicit approval per unit, then check the selected variant again just before dispatch. Enable only on the evidenced firmware. Create Cura definitions automatically from commissioned dimensions and stock slicer settings for experimental export. Leave physical G-code dispatch outside this work.
- Resume with `git status -sb`, `git log -5 --oneline` and this section. Private image reads and extracted evidence live under the ignored `research/` directory. The SD-card image is `C:\Users\kwlyon\Box\eShop\3DPolarPrnterImages\P3D02412`. Use simulator and loopback tests, then prepare a separate Pi version and tag.
- Implementation and verification: the image confirms the layer heights, 50 mm Radius placement setting and Polar-specific `G15`/`G16` sequences. `native_supports.py` generated all four build-plate-only variants from the real P3D02412 input files. Tests exercise discovery, commissioning compatibility, exact-file verification before native starts and automatic Cura generation from modern and legacy stock settings. Windows full discovery passed 105 tests with three Linux-only skips. Real CuraEngine execution of the generated preview definitions is covered by the native ARM64 CI smoke fixture and remains pending until the new branch is pushed.
- Device work still pending: install support siblings through authorized access on a 17.10.11 printer, approve them individually and supervise the first print. Polar4 does not offer native support variants. Its experimental Cura setup fetches the actual chosen stock preset. See [POLAR_SLICING_COMPATIBILITY.md](POLAR_SLICING_COMPATIBILITY.md) for both flows.
- Publication checkpoint: version `0.4.6+pi.2`, tag `pi-arm64-v0.4.6-r2`. After the operator pushes branch and tag, verify their commit matches, then publish a GitHub prerelease from the tag. The in-app updater follows the Pi branch and retains its full transactional test gate. The prepared-model manifest remains readable by the prior release after rollback. The older release cannot dispatch the new support preset names.

## Checkpoint

- Branch: `pi-arm64`. Rollback release: `pi-arm64-v0.4.5-r2` (`209136c`). The release passed native Debian ARM64 CI. Installation of that release on the physical Pi remains a separate check.
- Current phase: software preview, the native preparation workflow, prepared job integrity and experimental offline slicing have passed desktop tests. The remaining release gates are native ARM64 deployment, physical Pi GUI and timing checks, and firmware evidence for any move beyond native STL dispatch.
- Production `main`, firmware, printer network and physical prints are outside the development work.
- The operator authorized advancing the Pi channel for hands-on validation. Version `0.4.6+pi.1` is the hardware-test candidate and retains the transactional test gate. Keep `0.4.5+pi.2` available for rollback.

## Findings

- `preparation.py` takes every Nth triangle to cap the preview near 2,000 faces. It also draws wireframe outlines with no depth or surface lighting. These are two separate sources of the scattered-triangle symptom. Full-resolution STL staging already uses `Mesh.transformed`, not the sampled preview.
- Existing `Mesh.validate` checks every transformed vertex against the measured cylinder. Because the cylinder is convex, checking vertices is sufficient for a triangulated surface. Preserve this check in both preparation and dispatch.
- Both captured browser clients send an STL URL and a loopback `/files/config/…` URL to `printFile`. The four observed names map to distinct files. Approval is tied to a particular firmware and serial. Legacy 1.4.01 and modern 17.10.11 also differ in service, telemetry and file-list handling. The captured clients do not establish a safe external G-code route, a slicer coordinate transform, extrusion mode, or equivalent definitions.
- Trixie already installs `cura-engine` and `cura` through the Pi installer. Existing native ARM64 CI verifies an export with the distro's Ultimaker fixture. It is an engine smoke test, not a verified Polar3D machine profile.

## Phases

1. Record the baseline and test expectations here. Preserve the previous Pi release.
2. Replace sampled outlines with a depth-tested shaded viewport. Cache geometry, use a disconnected-component-aware preview representation and keep source geometry for verification, slicing and staging. Add orbit, pan, zoom, reset, standard views and benchmark the desktop fallback. Evaluate GL separately on the Pi before claiming acceleration or frame rate.
3. Share the full transform pipeline across preview, volume validation and submission. Compact the controls at the 1024 × 768 target and keep camera navigation independent of the model transform.
4. Centralize evidence-backed resolution of native profiles by firmware, identity and commissioning. Keep local G-code in a maintenance-only workflow until the Polar kinematics and slicer definitions have been verified. Validate installed Cura resources without silently selecting a generic printer.
5. Add cancellable local preview, delineate extrusion and travel, invalidate outdated results, and protect the prepared job against incompatible delivery or file replacement.
6. Run full and native ARM64 deployment tests. Benchmark the actual desktop Pi and compare known-good G-code and configuration samples before changing physical dispatch. Publish only against completed release criteria.

## Resume

Inspect `git status -sb` and `git log -5 --oneline` in this repository. Read this file and `AGENTS.md`. Rerun `QT_QPA_PLATFORM=offscreen python -X faulthandler -m unittest discover -s tests -v` in an installed candidate or a source checkout with `PYTHONPATH=src`. For the native gate on an ARM64 runner, use the existing Debian Trixie container workflow and `scripts/verify-raspberry-pi.sh`. It builds, installs, runs full discovery repeatedly, checks the distro slicer with a fixture, updates, and rolls back against a disposable Git origin. Populate the actual Pi checks below before advancing the upstream Pi branch. The installed updater follows that branch's HEAD.

## Rendering and transforms checkpoint

- `model_scene.py` builds shaded surfaces with generated normals, a circular grid and coordinate axes, and a software depth buffer. The fallback clusters connected geometry independently per component and leaves the full mesh intact. `viewport.py` adds orbit, pan, zoom, standard views and fit. `preparation.py` debounces transform changes, rejects obsolete import and geometry results, and displays failed volume validation. `mesh.py` separates XY centering, Z placement and axis scaling.
- NumPy supplies vectorized geometry and depth operations. The fresh Pi installer explicitly installs Debian's system package, and the candidate declares its Python dependency.
- Desktop measurement only: on Windows, an artificial 9,800-face tiled surface prepared to 1,152 display faces in 61 ms. Median software raster times over ten views were 29.4 ms at 340 × 250 and 33.6 ms at 560 × 400. This does not establish Pi performance or performance for a detailed mechanical mesh.
- Windows offscreen discovery ran 95 tests with 92 passes and three platform-dependent skips. New cases cover occlusion in both draw orders, preserving detached components, camera isolation, and the placement transform. The compact screen test caught a scroll regression from the transform grid. Constraining its axis columns fixed it.

## Profiles, offline slicing and queue checkpoint

- `model_profiles.py` resolves each approved onboard resource from the controller-reported serial and firmware and the commissioned dimensions. The unspecified-printer option checks all candidates and saves only those that fit. The corresponding signed-off configuration and transform persist with the job in the schema 3 `prepared_models` table. Upgrading keeps old jobs and email preferences. The stored digest is checked before confirmation and again while copying the exact approved bytes for asynchronous upload. Queue dispatch rechecks compatibility again before asking the printer to start. Retries preserve the prepared job's provenance.
- `preparation.py`, `viewport.py`, and `slicing.py` keep operator Cura controls in Maintenance. Cura exports atomically, supports cancellation, and discards stale preview results when the model, printer or settings change. Its layer slider distinguishes travel from extrusion and shows duration and filament estimates where the file provides them. The preview caps recorded moves and labels omitted layer previews on oversized toolpaths. No local G-code is routed to a printer.
- No verified original Polar3D Cura machine or extruder definition was found. The Pi installer checks Debian's common files, and the ARM64 test smoke slices with the Debian Ultimaker fixture. The student interface therefore offers native presets. Individual layer height, infill, perimeter, support, adhesion, speed and temperature settings are available only for experimental offline Cura slicing. See [POLAR_SLICING_COMPATIBILITY.md](POLAR_SLICING_COMPATIBILITY.md) for firmware evidence and remaining checks.
- New regression cases in `test_model_profiles.py` and `test_offline_slicing.py` use temporary data, injected firmware observations, a child process in place of Cura and Qt offscreen. The complete Windows AMD64 suite ran twice at 101 tests, with 98 passes and three Linux-only skips on each run. Expanded checks cover stale slice results, stopping a running child process, troubleshooting Cura failure, profile mismatch during upload, tampering, durable job provenance and maintenance access. The prior release's ARM64 results apply only to that release.
- The preparation screen allows only one full mesh preview calculation at a time and coalesces intermediate edits into the newest pending request. The added Qt regression passed along with the rest of the Windows discovery suite, for 99 passes and three Linux-only skips across 102 tests.
- A clean archive of `bceb79f` built a Python wheel on Windows AMD64. Running the 11 offline slicing, profile and responsive UI cases with imports from that wheel passed. The wheel keeps the development checkout's prior version string until release verification is complete.

## Raspberry Pi verification and rendering benchmarks

1. Run native Debian ARM64 build, install, repeated discovery, demo startup, Cura export and transactional rollback through the Pi workflow in a disposable environment. Confirm the schema 2 to 3 migration with a test copy of the database and verify that both a staged STL and an opted-in queue job survive rollback rehearsal.
2. On the physical Pi desktop, use a candidate checkout and separate demo data, with the station resolution at 1024 × 768. Import a small printable fixture and a large representative mechanical part. Exercise orbit, pan, zoom, fit, each standard view, transforms, preset selection and queue staging in demo mode. Check controls in the compact Maintenance panel. An authorized read-only controller check can proceed independently using the compatibility report.
3. From the candidate checkout, run the software benchmark on both models. Use the measured plate diameter. Run the OpenGL benchmark from the same graphical session with `python3-opengl` available in the test environment. It uses a separate Qt process with an interleaved VBO and multisampling request so driver problems cannot affect the station application. Use the hardware renderer name, p95 and median swap intervals to distinguish hardware acceleration from a software GL driver.

   ```sh
   .venv/bin/python scripts/benchmark-model-preview.py /path/to/model.stl --backend software --diameter 190
   .venv/bin/python scripts/benchmark-model-preview.py /path/to/model.stl --backend opengl --diameter 190
   ```

4. Software-only benchmark on Windows AMD64 used a 9,800-face synthetic tiled surface and 32 measured 340-pixel-wide interactive frames. It retained 1,152 preview faces, and the raster stage took 32.0 ms median and 47.0 ms at p95, excluding Qt paint and composition. That measures this desktop and fixture. The Pi remains unmeasured. If its software timings miss roughly 33 ms per interactive frame, evaluate the VBO prototype on the hardware and test context creation, repeated show/hide and close, both Qt platform plugins in use, and fallback after GL initialization failure before integrating it into the station.
5. Capture the profiling and deployment results here. The Windows sandbox has no ARM64 Linux runtime or Pi session. Treat the first publication as a hardware-test prerelease and record the station results before marking it production-ready.

## Candidate release notes

- Added a solid interactive mesh preview with shading, depth and a commissioned circular build plate. Added separate XYZ rotation, translation and scaling, automatic centering and plate placement.
- Added verified native profile selection and durable compatibility and integrity checks for prepared queue jobs.
- Added maintenance-only offline CuraEngine diagnostics, cancellation and layer-by-layer extrusion and travel previews.
- Native Cura definitions and local Polar3D G-code dispatch remain gated by firmware evidence. Pi desktop performance and on-device installation still require verification.
