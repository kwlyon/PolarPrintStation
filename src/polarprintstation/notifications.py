"""Transactional subscriptions, completion records and delivery state."""

from dataclasses import asdict, dataclass
import json
from time import time
from uuid import uuid4

from .mail_transport import MailSettings, validate_address

SETTINGS_KEY = "email_notifications"
LAST_ACCEPTED = "email_last_accepted"


@dataclass(frozen=True)
class Delivery:
    id: str
    recipient: str
    filename: str
    printer: str
    completed: int | None
    attempts: int
    test: bool
    job_id: str | None = None


class Outbox:
    def __init__(self, store):
        self.store = store
        self.db = store.connection

    def settings(self):
        value = self.store.get_flag(SETTINGS_KEY)
        return MailSettings(**json.loads(value)) if value else MailSettings()

    def configure(self, settings):
        self.store.set_flag(SETTINGS_KEY, json.dumps(asdict(settings)))

    def subscribe(self, job_id, recipient):
        # This write shares the job submission transaction.
        self.db.execute("INSERT INTO notifications (id,job_id,recipient,state,created) VALUES (?,?,?,'Waiting',?)",
                        (uuid4().hex, job_id, recipient, int(time())))

    def job_finished(self, job_id, printer):
        # Only a positively identified controller completion supplies a printer.
        if printer:
            now = int(time())
            self.db.execute("""
                UPDATE notifications SET state='Pending',completed=?,due=?,printer=?
                WHERE job_id=? AND state='Waiting'
                """, (now, now, printer, job_id))
        else:
            self.db.execute("""
                UPDATE notifications SET state='Dismissed',recipient=NULL,error=''
                WHERE job_id=? AND state IN ('Waiting','Pending','Sending','Failed','Uncertain')
                """, (job_id,))

    def recover(self):
        self.db.execute("""
            UPDATE notifications SET state='Dismissed',recipient=NULL WHERE state='Waiting'
            AND job_id IN (SELECT id FROM jobs WHERE state IN ('Failed','Needs review'))
            """)
        self.db.execute("""
            UPDATE notifications SET state='Uncertain',error='Station stopped during submission. Check Sent Items.'
            WHERE state='Sending'
            """)

    def queue_test(self, recipient):
        now = int(time())
        with self.store.write():
            self.db.execute("INSERT INTO notifications (id,recipient,state,created,due) VALUES (?,?,'Pending',?,?)",
                            (uuid4().hex, validate_address(recipient), now, now))

    def claim(self, settings, now):
        cutoff = now - settings.retention_days * 86400
        with self.store.write():
            self.db.execute("""
                UPDATE notifications SET state='Expired',recipient=NULL,error='' WHERE recipient IS NOT NULL
                AND state!='Sending' AND created<=?
                """, (cutoff,))
            row = self.db.execute("""
                SELECT n.*, j.filename FROM notifications n LEFT JOIN jobs j ON j.id=n.job_id
                WHERE n.state='Pending' AND n.due<=? AND n.recipient IS NOT NULL AND (? OR n.job_id IS NULL)
                ORDER BY n.due,n.created LIMIT 1
                """, (now, settings.enabled)).fetchone()
            if not row:
                return None
            self.db.execute("UPDATE notifications SET state='Sending',attempted=?,attempts=attempts+1 WHERE id=?",
                            (now, row["id"]))
            return Delivery(row["id"], row["recipient"], row["filename"] or "", row["printer"],
                            row["completed"], row["attempts"] + 1, row["job_id"] is None, row["job_id"])

    def finish(self, item, error, now):
        state = error.state if error else "Accepted"
        due = now
        if state == "Pending":
            if item.attempts >= 6:
                state = "Failed"
            else:
                due += max(error.delay, min(3600, 30 * 2 ** (item.attempts - 1)))
        with self.store.write():
            result = self.db.execute("""
                UPDATE notifications SET state=?, error=?, due=?, accepted=?,
                    recipient=CASE WHEN ? IN ('Accepted','Dismissed') THEN NULL ELSE recipient END
                WHERE id=? AND state='Sending'
                """, (state, str(error) if error else "", due, now if error is None else None, state, item.id))
            if result.rowcount == 1 and error is None:
                self.db.execute("INSERT OR REPLACE INTO flags VALUES (?,?)", (LAST_ACCEPTED, str(now)))

    def resolve(self, identifier, *, retry):
        with self.store.write():
            if retry:
                result = self.db.execute("""
                    UPDATE notifications SET state='Pending',attempts=0,due=?,error=''
                    WHERE id=? AND state IN ('Failed','Uncertain') AND recipient IS NOT NULL
                    """, (int(time()), identifier))
            else:
                result = self.db.execute("""
                    UPDATE notifications SET state='Dismissed',recipient=NULL,error=''
                    WHERE id=? AND state IN ('Pending','Failed','Uncertain')
                    """, (identifier,))
        return result.rowcount == 1

    def job_states(self):
        return dict(self.db.execute("SELECT job_id,state FROM notifications WHERE job_id IS NOT NULL"))

    def is_sending(self, identifier):
        return self.db.execute("SELECT 1 FROM notifications WHERE id=? AND state='Sending'", (identifier,)).fetchone()

    def history(self):
        return self.db.execute("""
            SELECT n.id, j.filename, n.state, n.attempts, n.error, n.accepted, n.attempted
            FROM notifications n LEFT JOIN jobs j ON j.id=n.job_id
            WHERE n.state<>'Waiting' ORDER BY COALESCE(n.attempted,n.completed,n.created) DESC LIMIT 40
            """).fetchall()

    def last_accepted(self):
        value = self.store.get_flag(LAST_ACCEPTED)
        return int(value) if value else None
