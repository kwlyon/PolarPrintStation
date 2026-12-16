"""Queue dispatch, telemetry confirmation and crash reconciliation."""

from pathlib import Path
from time import monotonic

from .printers import validate_action
from .protocol import ACTIVE, stl_name


class Dispatch:
    def __init__(self, store, snapshots, issue, notify, changed):
        self.store = store
        self.snapshots = snapshots
        self.issue = issue
        self.notify = notify
        self.changed = changed
        self.waiting = {}

    def candidates(self, job):
        return [key for key, reasons in self.start_options(job).items() if not reasons]

    def start_options(self, job):
        return {key: self.start_blockers(job, key) for key in self.snapshots
                if not job.target or job.target == key}

    def start_blockers(self, job, key):
        view = self.snapshots.get(key)
        if not view:
            return ["Assigned printer is unavailable"]
        reasons = view.start_blockers(job.filename, job.profile, uploading=bool(job.local_path))
        if job.state != "Queued":
            reasons.append(f"Job is {job.state.lower()}")
        if job.target and job.target != key:
            reasons.append("Job is assigned to another printer")
        occupied = self.store.occupied(key)
        if occupied:
            reasons.append(f"Printer is reserved by {occupied.filename!r} ({occupied.state})")
        if job.local_path:
            profile = view.commissioning
            if profile and not (profile.diameter and profile.height):
                reasons.append("Measured build diameter and height are required for local STL jobs")
            if Path(job.local_path).name != job.filename:
                reasons.append("Saved STL name does not match the queued filename")
        return reasons

    def begin(self, job, key):
        reasons = self.start_blockers(job, key)
        if reasons:
            raise RuntimeError(". ".join(reasons))
        snapshot = self.snapshots[key]
        if job.local_path:
            path = Path(job.local_path)
            if stl_name(path.name) != job.filename:
                raise ValueError("The saved STL no longer matches the queued filename")
            # Geometry was checked before queueing. Recheck against this particular bed in
            # the preparation worker before this method is invoked.
        else:
            validate_action(snapshot, "start", (job.filename, job.profile))
        job = self.store.reserve(job.id, key)
        self.changed()
        if job.local_path:
            revision = snapshot.files_revision
            self.issue(key, "upload", (path, lambda percent: None), False,
                       lambda error: self._upload_finished(job, revision, error))
        else:
            self._start(job)

    def _upload_finished(self, job, revision, error):
        if error:
            self._finish(job.id, "Uploading", "Failed", f"Upload could not be verified. {error}")
            return
        self.waiting[job.id] = (monotonic() + 15, revision)

    def _start(self, job):
        self.waiting[job.id] = (monotonic() + 22, None)
        self.issue(job.assigned, "start", (job.filename, job.profile), False,
                   lambda error: self._start_finished(job.id, error))
        self.notify(f"Start requested for {job.filename}. Waiting for printer telemetry.")

    def _start_finished(self, job_id, error):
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
            self.waiting[job.id] = (monotonic() + 22, None)
            self.changed()
        self.issue(key, "stop", None, False,
                   lambda error: self._stop_finished(job, error))

    def _stop_finished(self, job, error):
        if job and error:
            self._finish(job.id, "Stop requested", "Needs review", f"Stop delivery uncertain. {error}")
        if error:
            self.notify(str(error))

    def _finish(self, job_id, before, after, message):
        self.waiting.pop(job_id, None)
        if self.store.transition(job_id, before, after, message):
            self.notify(message)
            self.changed()

    def observe(self, view):
        job = self.store.occupied(view.printer.id)
        if not job or job.state == "Needs review":
            return
        now = monotonic()
        deadline, revision = self.waiting.get(job.id, (float("inf"), None))
        state = view.state
        if job.state == "Uploading":
            if revision is not None and view.files_revision > revision and job.filename in view.files:
                try:
                    validate_action(view, "start", (job.filename, job.profile))
                except (ValueError, RuntimeError) as error:
                    self._finish(job.id, "Uploading", "Failed", str(error))
                    return
                if self.store.transition(job.id, "Uploading", "Starting", "STL upload verified"):
                    self.changed()
                    self._start(self.store.job(job.id))
            elif now >= deadline:
                self._finish(job.id, "Uploading", "Failed", "The uploaded STL did not appear in the printer file list")
            return
        telemetry = view.telemetry
        same_file = telemetry and telemetry.file == job.filename
        fresh = view.fresh() and bool(view.serial) and not view.identity_conflict
        estimate_known = view.simulated or (view.commissioning and "estimate_seconds" in view.commissioning.settings)
        estimate = telemetry.estimate if telemetry and estimate_known else None
        if fresh and same_file and state in ACTIVE:
            if job.state == "Starting":
                self._finish(job.id, "Starting", "Printing", f"Printer reported {state.lower()} for {job.filename}")
                self.store.estimates(job.id, estimate or None, telemetry.filament or None)
                self.changed()
            elif job.state == "Printing" and (estimate or telemetry.filament):
                if (estimate and estimate != job.estimate
                        or telemetry.filament and telemetry.filament != job.filament):
                    self.store.estimates(job.id, estimate or None, telemetry.filament or None)
                    self.changed()
            if job.state != "Stop requested":
                return
        if fresh and state == "Completed" and same_file and job.state in {"Starting", "Printing"}:
            self._finish(job.id, job.state, "Completed", "Printer reported completion. Clear the plate before the next job.")
        elif fresh and state == "Ready" and job.state == "Stop requested":
            self._finish(job.id, job.state, "Canceled", "Printer reported ready after the operator requested stop")
        elif (not fresh or state in {"Fault", "Controller not ready"}
                or state in ACTIVE and telemetry and telemetry.file and not same_file
                or state == "Completed" and not same_file
                or job.state == "Printing" and state == "Ready"
                or now >= deadline):
            self._finish(job.id, job.state, "Needs review", "Inspect the printer and reconcile the job before starting again")

    def reconcile(self, job, result):
        view = self.snapshots.get(job.assigned)
        if not view or not view.fresh() or not view.serial or view.identity_conflict:
            raise RuntimeError("Wait for current telemetry and verified identity from the assigned printer")
        if result == "Printing":
            if view.state not in ACTIVE or view.telemetry.file != job.filename:
                raise RuntimeError("The current active print must match the job's file")
        elif (result not in {"Completed", "Canceled", "Failed"} or view.state not in {"Ready", "Completed"}
              or view.telemetry.file is None):
            raise RuntimeError("Wait until the printer reports ready or completed with an explicit active-file field")
        self._finish(job.id, "Needs review", result, f"Operator reconciled this job as {result.lower()}")
