# Changelog

## 0.4.6+pi.3 — Raspberry Pi hardware test

- Separate the onboard printer profile from the support mode. Commission and verify None, Build Plate Only, and Everywhere for each of the four 17.10.11 base profiles. Existing Build Plate Only jobs and approvals keep their meaning.
- Restore managed desktop, menu, and autostart launch commands on first live startup after the update. Preserve entry customizations and keep the temporary wrapper available through rollback.
- Document the offline overlay partition provisioning method and the operator's Polar1 retrieval results. Supervised printing remains a separate check.

## 0.4.6+pi.2 — Raspberry Pi hardware test

- Add opt-in onboard support presets for commissioned 17.10.11 printers. One-time provisioning on each printer preserves the stock presets. The station checks the approved preset again before print start.
- Generate the experimental Cura machine and extruder definitions automatically after selecting a commissioned printer and preset. Legacy preview setup reads the printer's actual stock configuration. Cura exports remain for offline inspection.
- See [the setup and compatibility guide](docs/POLAR_SLICING_COMPATIBILITY.md) for provisioning, firmware limits and the supervised support test.

## 0.4.6+pi.1 — Raspberry Pi hardware test

- Add a shaded interactive 3D preview, a commissioned circular build plate, and compact model transformations.
- Resolve onboard presets from verified printer identity and commissioning. Preserve prepared files and compatible printer configurations across restarts.
- Add cancellable maintenance-only Cura export with layer previews. Student jobs use the printers’ native STL workflow.
- The Windows suite passed with three Linux-only skips. ARM64 installation, rollback, and rendering performance on the physical Pi are part of this hardware test. The updater runs its full transactional test gate before activation.

## 0.4.5+pi.2

- Make offscreen Qt test shutdown deterministic and prevent retired workers from sending signals to closed windows.
- Enable faulthandler in the transactional test gate and exercise the reported test order on native ARM64.

## 0.4.5+pi.1

- Add opt-in pickup emails after verified print completion, with a persistent outbox and a private Maintenance console.
- Support unattended Microsoft Graph sending through a university-approved, mailbox-scoped application. Email starts disabled.

## 0.4.4+pi.4

- Reserve vertical space for Qt layout rounding and let camera previews shrink slightly further so four printer cards fit on the Raspberry Pi desktop.

## 0.4.4+pi.3

- On the Raspberry Pi channel, four printer cards fit in two rows at 1024 × 768. The dashboard adjusts while resizing, keeps camera images proportional, and scrolls when the available space cannot fit every card.
- Compact the sidebar and print queue controls and let the model preparation settings wrap within their panel.

## 0.4.4

- Accept both status-0 idle variants for a printer commissioned with either blank progress or `Idle`. This fixes Polar3's queue error without editing its commissioning record.
- Add **Print Anyway** in Maintenance for an unfamiliar idle label. The override applies to one job with fresh status, an explicitly empty active model, native permission and an operator's clear-plate confirmation.

## 0.4.3

- **Confirm plate & start** stays clickable and explains what needs attention when a job cannot start.
- Recognize post-print status 6 on supported firmware. A fresh packet with an explicitly clear active model and new native print permission can make the printer available again.
- Release the queue reservation when a tracked print ends and the same connection confirms the printer is ready. Jobs without a verified completion report appear as **Ended** until the operator records the outcome.

## 0.4.2

- Added first-use Maintenance password setup, password changes and a built-in master password accepted at the regular prompt.
- Removed the in-app Service tools dialog and the related commissioning options. Use native web controls for manual adjustments. **Change Filament** is now on the printer page.
- Maintenance can delete any selected queue record and manually reconcile an outcome while offline. Queue edits send no printer commands, preserve STL files and keep existing dispatch checks.

## 0.4.1

- Added **Open printer web controls** to the printer detail page in Maintenance mode. It opens the registered printer address in the default browser even when station telemetry is unavailable.

## 0.4.0

- Added separate adapters for Polar3D firmware 17.10.11 and 1.4.01. Unrecognized firmware allows diagnostics only.
- Added Polar4's individually commissioned legacy resume, heater, homing, Z and saved-settings controls, and HTTP camera stream with snapshot fallback.
- Added a maintenance status reconnect for stale legacy sessions. Readiness still requires a real status packet and fresh native authorization. Actual extruder temperature, controller target and last requested target are shown separately.
- Added **Delete Permanently** for selected eligible queue rows and **Clear Finished Jobs** in maintenance. Both validate the confirmed set transactionally and keep staged and printer-stored models.

## 0.3.1

- Recognize firmware 1.4.01's `stl` telemetry and structured MAC response, and match commissioning records even when the firmware string ends with a newline.
- Require an explicit clear model field for idle and keep unresolved jobs reserved when terminal telemetry cannot identify the print.
- Use the same bounded onboard-profile downloads for commissioning and read-only diagnostics. Profiles and optional controls still require supervised approval.

## 0.3.0

- Added a maintenance **Check for Updates** button for managed Debian installs. Review the available release, approve **Update & Restart**, and follow progress in a separate window.
- Reused the existing Debian updater's backup, printer, test and migration gates. Restart uses the previous release after a safe failure and preserves the station's launch settings.

## 0.2.1

- Populate onboard profiles as soon as Model Preparation opens so immediate queue requests can use the known printer profiles.

- Added **Commission Printer** to maintenance, with serial, firmware, MAC, telemetry and profile discovery, supervised verification, individual control approvals, and live application of saved settings.
- Added commissioning status in Manage Printers and a direct commissioning action from printing views that need it.
- Accept the commissioned Polar1 blank idle signature when the native firmware explicitly enables print start. Preserve signature matching for Polar2's `Idle` response.
- Show each printer's dispatch blockers below the queue controls when a selected job cannot start.

## 0.2.0

- Added a Debian updater with Git fast-forward support, printer activity checks, full data snapshots, tested release staging, rollback and interruption recovery.
- Added the XFCE **Update PolarPrintStation** entry and an About dialog with installed version and Git commit.
- Added transactional schema migration and compatibility checks for existing database and job history.

## 0.1.0

- Initialized a local project and documented the extracted Polar3D browser protocol.
- Added bounded legacy printer sessions, streamed STL upload, diagnostics and multi-printer simulation.
- Built the Qt dashboard, individual printer and camera views, registry, student tools and separate service tools.
- Added STL/OBJ model preparation, offline CuraEngine export with layer preview, and persistent operator-confirmed dispatch.
- Added Debian installation, a desktop shortcut, example configurations, backup guidance and a supervised commissioning procedure.
