# Model preparation overhaul

## Checkpoint

- Branch: `pi-arm64`. Rollback release: `pi-arm64-v0.4.5-r2` (`209136c`). The release passed native Debian ARM64 CI. Installation of that release on the physical Pi remains a separate check.
- Current phase: solid software preview and compact transforms implemented. Next, add evidence-backed printer resolution, gate experimental slicing and protect staged jobs. OpenGL acceleration is still under evaluation.
- Production `main`, firmware, printer network and physical prints are outside the development work.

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

Inspect `git status -sb` and `git log -5 --oneline` in this repository. Read this file and `AGENTS.md`. Continue with native profile resolution and a maintenance-only Cura workspace, then queue provenance and native ARM64 checks. Run the simulator and offscreen tests without contacting live printers. Update this file after each independently tested commit.

## Rendering and transforms checkpoint

- `model_scene.py` builds shaded surfaces with generated normals, a circular grid and coordinate axes, and a software depth buffer. The fallback clusters connected geometry independently per component and leaves the full mesh intact. `viewport.py` adds orbit, pan, zoom, standard views and fit. `preparation.py` debounces transform changes, rejects obsolete import and geometry results, and displays failed volume validation. `mesh.py` separates XY centering, Z placement and axis scaling.
- NumPy supplies vectorized geometry and depth operations. The fresh Pi installer explicitly installs Debian's system package, and the candidate declares its Python dependency.
- Desktop measurement only: on Windows, an artificial 9,800-face tiled surface prepared to 1,152 display faces in 61 ms. Median software raster times over ten views were 29.4 ms at 340 × 250 and 33.6 ms at 560 × 400. This does not establish Pi performance or performance for a detailed mechanical mesh.
- Windows offscreen discovery ran 95 tests with 92 passes and three platform-dependent skips. New cases cover occlusion in both draw orders, preserving detached components, camera isolation, and the placement transform. The compact screen test caught a scroll regression from the transform grid. Constraining its axis columns fixed it.
