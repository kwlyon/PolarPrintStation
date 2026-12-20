"""Queue dispatch, telemetry confirmation and crash reconciliation."""

from pathlib import Path
from time import monotonic

from .printers import validate_action
from .protocol import ACTIVE, stl_name
from .storage import OCCUPIED, TERMINAL

START_CONFIRMATION_SECONDS = 22


class Dispatch:
    def __init__(self, store, snapshots, issue, notify, changed):
        self.store = store
        self.snapshots = snapshots
        self.issue = issue
        self.notify = notify
        self.changed = changed
        self.waiting = {}
        self.pending_starts = {}
        self.print_sessions = {}

    def candidates(self, job):
        return [key for key, reasons in self.start_options(job).items() if not reasons]

    def start_options(self, job):
        return {key: self.start_blockers(job, key) for key in self.snapshots
                if not job.target or job.target == key}

    def override_options(self, job):
        return {key: override for key, view in self.snapshots.items()
                if (override := view.start_override) is not None
                and not self.start_blockers(job, key, override=override)}

    def start_blockers(self, job, key, *, override=None):
        view = self.snapshots.get(key)
        if not view:
            return ["Assigned printer is unavailable"]
        reasons = view.start_blockers(job.filename, job.profile, uploading=bool(job.local_path), override=override)
        if job.state != "Queued":
            reasons.append(f"Job is {job.state.lower()}")
        if job.target and job.target != key:
            reasons.append("Job is assigned to another printer")
        occupied = self.store.occupied(key)
        if occupied:
            reasons.append(f"Printer is reserved by {occupied.filename!r} ({occupied.state})")
        elif key in self.pending_starts:
            reasons.append("Waiting for printer status after an earlier start request")
        if job.local_path:
            profile = view.commissioning
            if profile and not (profile.diameter and profile.height):
                reasons.append("Measured build diameter and height are required for local STL jobs")
            if Path(job.local_path).name != job.filename:
                reasons.append("Saved STL name does not match the queued filename")
            prepared = self.store.prepared_model(job.id)
            if prepared is not None and not prepared.allows(view):
                reasons.append("Printer configuration differs from the approved prepared model")
        return reasons

    def begin(self, job, key, *, override=None, maintenance=False, snapshot_dir=None):
        if override is not None and not maintenance:
            raise RuntimeError("Print Anyway requires Maintenance mode")
        reasons = self.start_blockers(job, key, override=override)
        if reasons:
            raise RuntimeError(". ".join(reasons))
        snapshot = self.snapshots[key]
        if job.local_path:
            if self.store.prepared_model(job.id) is not None and snapshot_dir is None:
                raise ValueError("The prepared model must pass the upload integrity check")
            path = Path(snapshot_dir.name) / job.filename if snapshot_dir is not None else Path(job.local_path)
            if stl_name(path.name) != job.filename:
                raise ValueError("The saved STL no longer matches the queued filename")
            # Geometry was checked before queueing. Recheck against this particular bed in
            # the preparation worker before this method is invoked.
        else:
            validate_action(snapshot, "start", (job.filename, job.profile), maintenance, override=override)
        job = self.store.reserve(job.id, key)
        self.changed()
        if job.local_path:
            revision = snapshot.files_revision
            def uploaded(error):
                try:
                    if snapshot_dir is not None:
                        snapshot_dir.cleanup()
                finally:
                    self._upload_finished(job, revision, override, error)
            self._issue_dispatch(key, "upload", (path, lambda percent: None), override,
                                 uploaded)
        else:
            self._start(job, override)

    def _issue_dispatch(self, key, action, payload, override, done):
        if override is None:
            self.issue(key, action, payload, False, done)
        else:
            self.issue(key, "force_" + action, (payload, override), True, done)

    def _upload_finished(self, job, revision, override, error):
        current = self.store.job(job.id)
        if not current or current.state != "Uploading":
            return
        if error:
            self._finish(job.id, "Uploading", "Failed", f"Upload could not be verified. {error}")
            return
        self.waiting[job.id] = (monotonic() + 15, revision, override)

    def _start(self, job, override):
        self.waiting[job.id] = (monotonic() + START_CONFIRMATION_SECONDS, None, None)
        self.pending_starts[job.assigned] = job.id, float("inf")
        self._issue_dispatch(job.assigned, "start", (job.filename, job.profile), override,
                             lambda error: self._start_finished(job, error))
        self.notify(f"Start requested for {job.filename}. Waiting for printer telemetry.")

    def _start_finished(self, job, error):
        key, job_id = job.assigned, job.id
        pending = self.pending_starts.get(key)
        if pending and pending[0] == job_id:
            self.pending_starts[key] = job_id, monotonic() + START_CONFIRMATION_SECONDS
        if error:
            job = self.store.job(job_id)
            if job and job.state in {"Starting", "Printing"}:
                self._finish(job_id, job.state, "Needs review", f"Start delivery uncertain. {error}")

    def stop(self, key):
        job = self.store.occupied(key)
        view = self.snapshots[key]
        validate_action(view, "stop")
        if job and job.state in {"Starting", "Printing", "Needs review"}:
            if not self.store.transition(job.id, job.state, "Stop requested", "Operator requested stop"):
                raise RuntimeError("Job state changed before the stop request")
            self.waiting[job.id] = (monotonic() + 22, None, None)
            self.changed()
        self.issue(key, "stop", None, False,
                   lambda error: self._stop_finished(job, error))

    def _stop_finished(self, job, error):
        if job and error:
            self._finish(job.id, "Stop requested", "Needs review", f"Stop delivery uncertain. {error}")
        if error:
            self.notify(str(error))

    def _finish(self, job_id, before, after, message, *, completion_printer=None):
        if self.store.transition(job_id, before, after, message, completion_printer=completion_printer):
            self.waiting.pop(job_id, None)
            self.print_sessions.pop(job_id, None)
            self.notify(message)
            self.changed()
            return True
        return False

    def delete(self, job_ids, *, maintenance=False, finished_only=False):
        job_ids = tuple(job_ids)
        count = self.store.delete_jobs(job_ids, maintenance=maintenance, finished_only=finished_only)
        for job_id in job_ids:
            self.waiting.pop(job_id, None)
            self.print_sessions.pop(job_id, None)
        return count

    def observe(self, view):
        key = view.printer.id
        now = monotonic()
        fresh = view.fresh() and bool(view.serial) and not view.identity_conflict
        pending = self.pending_starts.get(key)
        # A history edit must not let an unconfirmed start race a second print.
        if pending and fresh and view.status_at > pending[1] - START_CONFIRMATION_SECONDS and now >= pending[1]:
            self.pending_starts.pop(key)
        job = self.store.occupied(key)
        if not job or job.state == "Needs review":
            return
        deadline, revision, override = self.waiting.get(job.id, (float("inf"), None, None))
        state = view.state
        if job.state == "Uploading":
            if revision is not None and view.files_revision > revision and job.filename in view.files:
                try:
                    prepared = self.store.prepared_model(job.id)
                    if prepared is not None and not prepared.allows(view):
                        raise ValueError("Printer configuration changed during upload")
                    validate_action(view, "start", (job.filename, job.profile),
                                    maintenance=override is not None, override=override)
                except (ValueError, RuntimeError) as error:
                    self._finish(job.id, "Uploading", "Failed", str(error))
                    return
                if self.store.transition(job.id, "Uploading", "Starting", "STL upload verified"):
                    self.changed()
                    self._start(self.store.job(job.id), override)
            elif now >= deadline:
                self._finish(job.id, "Uploading", "Failed", "The uploaded STL did not appear in the printer file list")
            return
        telemetry = view.telemetry
        same_file = telemetry and telemetry.file == job.filename
        estimate_known = view.simulated or (view.commissioning and "estimate_seconds" in view.commissioning.settings)
        estimate = telemetry.estimate if telemetry and estimate_known else None
        if fresh and same_file and state in ACTIVE:
            if job.state == "Starting":
                if self._finish(job.id, "Starting", "Printing", f"Printer reported {state.lower()} for {job.filename}"):
                    self.pending_starts.pop(key, None)
                self.store.estimates(job.id, estimate or None, telemetry.filament or None)
                self.changed()
            elif job.state == "Printing" and (estimate or telemetry.filament):
                if (estimate and estimate != job.estimate
                        or telemetry.filament and telemetry.filament != job.filament):
                    self.store.estimates(job.id, estimate or None, telemetry.filament or None)
                    self.changed()
            if view.session is not None:
                self.print_sessions[job.id] = view.session
            if job.state != "Stop requested":
                return
        tracked = view.session is not None and self.print_sessions.get(job.id) is view.session
        terminal_state = state in {"Completed", "Print ended"}
        confirmed_completion = state == "Completed" and (same_file or tracked and view.start_ready)
        if fresh and confirmed_completion and job.state in {"Starting", "Printing"}:
            if self._finish(job.id, job.state, "Completed", "Printer reported completion. Clear the plate before the next job.",
                            completion_printer=view.printer.name):
                self.pending_starts.pop(key, None)
        elif fresh and view.start_ready and job.state == "Stop requested":
            self._finish(job.id, job.state, "Canceled", "Printer reported ready after the operator requested stop")
        elif fresh and tracked and view.start_ready and job.state == "Printing":
            self._finish(job.id, "Printing", "Ended",
                         "The printer cleared the job. Inspect the part to verify the print outcome.")
        elif (not fresh or state in {"Fault", "Controller not ready"}
                or state in ACTIVE and telemetry and telemetry.file and not same_file
                or terminal_state and not same_file and not (tracked and telemetry.active_file_clear)
                or job.state == "Printing" and state == "Ready"
                or now >= deadline):
            self._finish(job.id, job.state, "Needs review", "Inspect the printer and reconcile the job before starting again")

    def matches_active_print(self, job):
        view = self.snapshots.get(job.assigned)
        return bool(view and view.fresh() and view.serial and not view.identity_conflict
                    and view.state in ACTIVE and view.telemetry.file == job.filename)

    def reconcile(self, job, result, *, maintenance=False):
        if maintenance and result in TERMINAL:
            if not self._finish(job.id, job.state, result, f"Operator marked this job {result.lower()} in Maintenance"):
                raise RuntimeError("The job changed. Select it again before reconciling.")
            return
        if job.state != "Needs review" and not (maintenance and job.state in OCCUPIED and result == "Printing"):
            raise RuntimeError("Select a job that needs review, or enter Maintenance mode to mark a queue outcome.")
        view = self.snapshots.get(job.assigned)
        if not view or not view.fresh() or not view.serial or view.identity_conflict:
            raise RuntimeError("Wait for current telemetry and verified identity from the assigned printer")
        if result == "Printing":
            if not self.matches_active_print(job):
                raise RuntimeError("The current active print must match the job's file")
        elif (result not in {"Completed", "Canceled", "Failed"} or view.state not in {"Ready", "Completed"}
              or view.telemetry.file is None):
            raise RuntimeError("Wait until the printer reports ready or completed with an explicit active-file field")
        if not self._finish(job.id, job.state, result, f"Operator reconciled this job as {result.lower()}"):
            raise RuntimeError("The job changed. Select it again before reconciling.")
        if result == "Printing":
            self.pending_starts.pop(job.assigned, None)
