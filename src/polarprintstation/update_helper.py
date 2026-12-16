"""Detached GUI handoff. The established Debian updater performs the update."""

import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic

from PyQt5.QtCore import QProcess, QProcessEnvironment, QTimer, Qt
from PyQt5.QtWidgets import QApplication, QDialog, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout

from .updates import GUI_PROMPT, UpdateContext
from .widgets import STYLE, label


class UpdateWindow(QDialog):
    def __init__(self, context, commit, parent_pid):
        super().__init__()
        self.context = context
        self.commit = commit
        self.parent_pid = parent_pid
        self.deadline = monotonic() + 30
        self.busy = True
        self.buffer = b""
        self.log = None
        self.setWindowTitle("Update PolarPrintStation")
        self.resize(690, 440)
        layout = QVBoxLayout(self)
        self.status = label("Waiting for PolarPrintStation to close.", "heading")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(1000)
        layout.addWidget(self.output)
        self.close_button = QPushButton("Close")
        self.close_button.setEnabled(False)
        self.close_button.clicked.connect(self.close)
        layout.addWidget(self.close_button)
        self.log_path = context.data / "update.log"
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        environment = QProcessEnvironment.systemEnvironment()
        for key in ("PYTHONUNBUFFERED", "GIT_TERMINAL_PROMPT", "PIP_NO_INPUT"):
            environment.insert(key, "1" if key != "GIT_TERMINAL_PROMPT" else "0")
        self.process.setProcessEnvironment(environment)
        self.process.setWorkingDirectory(str(context.project))
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._process_error)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._wait_for_exit)
        self.timer.start(200)

    def _wait_for_exit(self):
        parent = Path(f"/proc/{self.parent_pid}/cmdline")
        try:
            old_process_running = bool(parent.read_bytes())
        except FileNotFoundError:
            old_process_running = False
        except OSError as error:
            self.timer.stop()
            self._stopped(f"Could not verify that PolarPrintStation closed. {error}")
            return
        if old_process_running:
            if monotonic() >= self.deadline:
                self.timer.stop()
                self._stopped("PolarPrintStation is still running. Close it and check for updates again.")
            return
        self.timer.stop()
        try:
            self.log = self.log_path.open("w", encoding="utf-8")
        except OSError as error:
            self._append(f"Could not save the update log to {self.log_path}. {error}")
        self.status.setText("Checking printers and staging the update.")
        program, *arguments = self.context.install_command(self.commit)
        self.process.start(program, arguments)

    def _append(self, text):
        self.output.appendPlainText(text)
        if self.log:
            try:
                self.log.write(text + "\n")
                self.log.flush()
            except OSError:
                with suppress(OSError):
                    self.log.close()
                self.log = None

    def _read(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        lines = self.buffer.split(b"\n")
        self.buffer = lines.pop()
        for line in lines:
            self._handle_line(line.decode("utf-8", errors="replace").rstrip("\r"))

    def _handle_line(self, text):
        if not text.startswith(GUI_PROMPT):
            self._append(text)
            return
        try:
            message = json.loads(text[len(GUI_PROMPT):])
            token = message["token"]
            prompt = message["prompt"]
        except (ValueError, KeyError, TypeError):
            self._append("The updater returned an invalid confirmation request.")
            self.process.write(b"\n")
            return
        if token == "UPDATE":
            # The operator approved this exact commit before closing the station.
            self._append(str(prompt))
            self.process.write(b"UPDATE\n")
        elif token == "PRINTERS IDLE":
            dialog = QMessageBox(QMessageBox.Warning, "Verify printer status", str(prompt),
                                 QMessageBox.Yes | QMessageBox.Cancel, self)
            dialog.setTextFormat(Qt.PlainText)
            dialog.setDefaultButton(QMessageBox.Cancel)
            dialog.button(QMessageBox.Yes).setText("I checked the printers")
            accepted = dialog.exec_() == QMessageBox.Yes
            self.process.write(b"PRINTERS IDLE\n" if accepted else b"\n")
        else:
            self._append("The updater requested an unsupported confirmation.")
            self.process.write(b"\n")

    def _process_error(self, error):
        if error == QProcess.FailedToStart:
            self._append(self.process.errorString())
            self._restart(False)

    def _finished(self, code, status):
        self._read()
        if self.buffer:
            self._append(self.buffer.decode("utf-8", errors="replace"))
            self.buffer = b""
        self._restart(code == 0 and status == QProcess.NormalExit)

    def _restart(self, success):
        try:
            subprocess.Popen(self.context.restart_command(), cwd=self.context.project, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env={key: value for key, value in os.environ.items() if key != "PYTHONPATH"})
        except (RuntimeError, OSError) as error:
            self._append(str(error))
            self._stopped("PolarPrintStation could not restart. Review the update log.")
            return
        self._stopped("Update installed. PolarPrintStation reopened." if success else
                      "Update stopped. PolarPrintStation reopened. Review the log below.")
        if success:
            self.close()

    def _stopped(self, message):
        self.status.setText(message)
        self._append(message)
        if self.log:
            with suppress(OSError):
                self.log.close()
            self.log = None
        self.busy = False
        self.close_button.setEnabled(True)

    def reject(self):
        if not self.busy:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--printer-network", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--parent-pid", type=int, required=True)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    application = QApplication([sys.argv[0]])
    application.setStyle("Fusion")
    application.setStyleSheet(STYLE)
    context = UpdateContext(args.project, Path(sys.executable), args.data_dir, args.printer_network, args.demo)
    window = UpdateWindow(context, args.commit, args.parent_pid)
    window.show()
    return application.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
