# Tasks

- [x] M0. Initialize local Git and preserve reference evidence and requirements.
- [x] M1. Implement legacy transport, bounded HTTP upload, per-printer workers and in-process simulator. Native dependency/loopback check pending.
- [x] M2. Implement registry, dashboard, individual printer views, camera and diagnostics. Qt smoke test and live camera pending.
- [x] M3. Implement file browsing, native job payload, upload verification and source-derived print controls. Physical commissioning pending.
- [x] M4. Implement STL/OBJ import, transform and preview, circular build validation and export-only CuraEngine adapter. Run the adapter against Debian's CuraEngine and machine definitions.
- [x] M5. Implement durable queue, explicit dispatch, job recovery and operator reconciliation. Verified in the simulator.
- [x] M6. Implement student workflow, separate maintenance controls and safety gating. Review both modes on XFCE.
- [x] M7. Provide Debian installer, desktop entry, example registry, commissioning capture and administration documentation. Execute installer on Debian.
- [ ] M8. Run offscreen GUI and legacy Socket.IO tests after dependency install. Exercise demo and command-line CuraEngine on Debian. Then commission P3D02412 under supervision. Record results in docs/HARDWARE_TESTING.md.
- [x] Implement Debian release staging, runtime and printer gates, WAL-aware backups, migrations, rollback, build identity and the updater launcher.
- [ ] On eShopStudentHost, verify the legacy-venv conversion, menu and autostart, then rehearse rollback and reinstall with idle printers. Validate Git fetch after the upstream is configured.
- [x] Support both observed firmware 17.10.11 idle signatures and expose queue dispatch blockers.
- [ ] Verify Polar1 and Polar2 queue starts end to end on Debian using the observed readiness signatures after installing the update.
- [x] Implement and simulate the maintenance commissioning workflow, including profile discovery, explicit approval, hot edits and reconnect.
- [ ] Run the offscreen commissioning GUI test on Debian and supervise commissioning of the next physical printer from Manage Printers.
- [x] Fix the preparation-profile timing regression and verify repeated offscreen queue workflows plus rejected-update retry.
- [ ] Run the 0.2.1 update on eShopStudentHost and confirm About reports the corrected commit.
