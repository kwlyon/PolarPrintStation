# Model preparation overhaul

## Checkpoint

- Branch: `pi-arm64`. Rollback release: `pi-arm64-v0.4.5-r2` (`209136c`). The release passed native Debian ARM64 CI. Installation of that release on the physical Pi remains a separate check.
- Current phase: investigation completed for the current preview and native queue API. Rendering implementation next.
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

Inspect `git status -sb` and `git log -5 --oneline` in this repository. Read this file and `AGENTS.md`. Continue at phase 2 with `src/polarprintstation/preparation.py`, `mesh.py`, and their tests. Run the simulator and offscreen tests without contacting live printers. Update this file after each independently tested commit.
