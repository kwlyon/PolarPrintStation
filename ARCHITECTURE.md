# Architecture

| Module | Responsibility |
| --- | --- |
| protocol, firmware, commissioning | Normalize identity and telemetry, choose source-derived protocol behavior by firmware, and load capabilities tied to exact serial and firmware |
| transport, printers | One worker per printer; legacy Socket.IO polling, streamed multipart over local HTTP, bounded reconnect and last-moment command gating |
| simulator, cameras | In-process printer state machines and separate reconnecting MJPEG workers |
| mesh, slicing | Bounded STL and OBJ import, transforms, geometry validation, CuraEngine invocation and offline path preview |
| storage, jobs | SQLite registry, job history, transactional per-printer reservation, file-list verification and telemetry-driven transitions |
| app, widgets, preparation | PyQt5 views. Qt signals transfer worker output to the UI thread. Model work runs on a separate executor |
| commission_dialog | Maintenance review of current-session telemetry, native profile content, and explicit operator approvals |
| station_lock, maintenance_check, migrations | Debian maintenance locking, read-only activity checks and transactional schema upgrades |
| updates, update_helper | Read-only upstream comparison and detached Qt handoff to the existing Debian updater |
| scripts/debian_maintenance.py | Disk checks, versioned release staging, SQLite snapshots, cutover journal and rollback |

Demo and live profiles use separate data directories and process locks. The GUI thread owns the SQLite connection. Native HTTP sessions use only explicitly configured addresses in a private subnet, with direct requests and no proxy or redirects. Device-supplied filenames are validated as names and firmware paths are ignored. The uploader requires an idle controller and a fresh file list before modifying stored files.

A dispatch stores its reservation before upload or start. Upload verification is a fresh file list containing the previously absent, unique name. The store records Starting before sending any start event. Only matching file telemetry confirms activity. A start with uncertain delivery becomes Needs review. Startup recovery converts interrupted uploads to failures and uncertain device operations to Needs review. No recovery action resends a print. Each dispatch starts with affirmative operator confirmation of physical plate clearance. Simulator and hardware call the same dispatch logic.

Maintenance queue deletion removes the confirmed IDs in one immediate SQLite transaction. A missing record rolls back the batch. Clear Finished Jobs also verifies each row has a finished state. This path has no printer command or filesystem deletion.

Commissioning has separate flags for observed print controls and approved onboard profiles. Ready requires a measured status code and progress string, no active file, a matching identity and fresh telemetry. The two status-0 idle variants match the same commissioning entry. Reported blank progress requires native print enable. A fresh status-6 frame can also permit dispatch with an explicit empty active model and native print enable since the last print activity on the current socket. A job tracked through that state or a return to commissioned idle releases its reservation, with **Ended** used when success is unverified. The queue uses dispatch checks to explain blockers when operators click Start. A Maintenance override is bound to the observed status-0 label and printer session. The worker rechecks that approval, telemetry and native permission before upload and start. Physical G-code jobs cannot enter the printer path. The station links to the manufacturer's web interface for manual printer adjustments.

Firmware-specific translations live in adapters. Job-status and temperature samples retain independent arrival timestamps. For legacy status refresh, the operator confirms physical idle and the worker opens a fresh session. New readiness depends on new controller events. Previously saved legacy approvals for changed wire commands require re-verification. Unsupported firmware has diagnostic access.

The commissioning dialog fetches only the known onboard profile URLs on the registered printer. Discovery runs separately from its telemetry worker. Approval validates an idle observation from the same session and rejects an occupied printer. One record is merged atomically into the profile's JSON store. The saved serial/firmware authorization is published to the GUI and picked up by the printer worker before command validation. Legacy authorization groups map to the equivalent individual controls.

On Debian the updater locks the data root and holds both legacy Qt profile locks during maintenance. Candidate releases install and test in their final release directory before the stable venv path is switched. SQLite migrations commit by schema transition and are rehearsed against a snapshot. A durable cutover record blocks GUI startup during an interrupted operation. The previous environment and compatible database snapshots remain available independently of the Git checkout.

The in-app update check fetches the configured upstream without switching the checkout. Approval pins the displayed commit. A detached helper waits for the station process to exit before invoking the same Debian script. Structured prompts retain the operator's printer-idle confirmation. The helper reopens the stable launcher only after the script exits and the cutover journal is clear.
