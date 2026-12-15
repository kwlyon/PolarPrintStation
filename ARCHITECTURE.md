# Architecture

| Module | Responsibility |
| --- | --- |
| protocol, commissioning | Parse reported identity/files/telemetry, serialize source-derived commands, and load capabilities tied to exact serial and firmware |
| transport, printers | One worker per printer; legacy Socket.IO polling, streamed multipart over local HTTP, bounded reconnect and last-moment command gating |
| simulator, cameras | In-process printer state machines and separate reconnecting MJPEG workers |
| mesh, slicing | Bounded STL and OBJ import, transforms, geometry validation, CuraEngine invocation and offline path preview |
| storage, jobs | SQLite registry, job history, transactional per-printer reservation, file-list verification and telemetry-driven transitions |
| app, widgets, preparation | PyQt5 views. Qt signals transfer worker output to the UI thread. Model work runs on a separate executor |

Demo and live profiles use separate data directories and process locks. The GUI thread owns the SQLite connection. Native HTTP sessions use only explicitly configured addresses in a private subnet, with direct requests and no proxy or redirects. Device-supplied filenames are validated as names and firmware paths are ignored. The uploader requires an idle controller and a fresh file list before modifying stored files.

A dispatch stores its reservation before upload or start. Upload verification is a fresh file list containing the previously absent, unique name. The store records Starting before sending any start event. Only matching file telemetry confirms activity. A start with uncertain delivery becomes Needs review. Startup recovery converts interrupted uploads to failures and uncertain device operations to Needs review. No recovery action resends a print. Each dispatch starts with affirmative operator confirmation of physical plate clearance. Simulator and hardware call the same dispatch logic.

Commissioning has separate flags for observed controls and approved onboard profiles. Controller Ready requires an exact measured status code and progress string, no active file, a matching identity and fresh telemetry. Physical G-code jobs cannot enter the printer path. The maintenance console permits diagnostic G-code and uses named commissioned events for motion. Additional raw motion needs verified coordinates, limits and semantics.
