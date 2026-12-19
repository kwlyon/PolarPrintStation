# Raspberry Pi Qt update investigation

## Incident and baseline

- Branch `pi-arm64`. The physical Raspberry Pi 4 rejected `0.4.5+pi.1` at `aea450f0cd95b502a4b940ff5a420f0025c4cb84` after a SIGSEGV in `test_gui.GuiTest.test_dashboard_detail_and_queue_in_demo`. Dependency validation and the email tests passed. The previous installation reopened.
- ARM64 Debian Trixie CI passed the original candidate. That container is separate from the physical Raspberry Pi OS desktop and its installed Qt platform plugins and themes.
- Windows offscreen baseline with `-X faulthandler`: the exact demo test passed alone, the email module followed by the GUI module passed in six fresh processes, and full discovery passed twice (90 tests, three Windows skips per run). This did not reproduce the Pi signal 11.
- The demo path creates simulation and model-preparation workers and never starts an email delivery worker. The app uses Python threads for printers, cameras, preparation and mail. There is no application `QThread` worker implementation. The updater progress dialog owns a `QProcess`.
- Closing a QWidget without explicit disposal leaves the C++ widget alive. A desktop probe observed no window destruction after close and `processEvents()`. A separate probe against the failed commit captured a preparation completion signal emitted by a worker after window close. Individual tests also created short-lived QApplication wrappers, and the email settings dialog refresh timer remained armed until Qt processed deferred deletion.

## Fix and verification

Qt lifetimes across tests and late worker emissions are concrete defects. They are plausible contributors to the order-dependent crash. The reported signal and test name do not identify the native stack, so the exact device fault is still unconfirmed.

- One main-thread QApplication lives across all GUI test modules. It starts with Fusion, the same widget style selected by the station. Tests explicitly flush deferred window deletion on the GUI thread and assert that it completed. The Windows offscreen font stays registered for that application's lifetime. The installed desktop environment and platform-theme configuration remain independent of the test harness.
- Station shutdown closes the worker signal bridge before stopping GUI timers or closing SQLite. Queued slots guard against shutdown. Late Python worker completions cannot emit into a deleted Qt bridge. The app requests Qt-owned window destruction when the station exits. The email console stops its own refresh timer when it finishes. The persistent email delivery worker and outbox rules are unchanged.
- The isolated demo and shutdown regressions passed on Windows, followed by the full email-to-GUI sequence (22 tests) and three full discovery runs (91 tests with three Windows-dependent skips each time). A new shutdown regression checks delayed and already-queued signals, GUI-thread destruction, and retirement of simulated printer threads.
- The updater still gates activation on full discovery and now invokes Python with faulthandler. The native Debian ARM64 workflow prints the runtime and runs the reported test alone, the email-to-GUI ordering, and full discovery in the installation, standalone test, and transactional update paths.

### If the physical Pi fails again

Keep the updater's complete failure output. The corrected tests enable faulthandler even when launched by the older updater. The native stack can be collected separately without changing the active installation. From the Pi desktop account, with `gdb` available, export the suspect revision into a temporary directory and use the active environment's unchanged PyQt5 dependencies:

```sh
station=/data/Applications/PolarPrintStation
git -C "$station" fetch origin pi-arm64
scratch=$(mktemp -d)
git -C "$station" archive origin/pi-arm64 | tar -x -C "$scratch"
cd "$scratch"
export QT_QPA_PLATFORM=offscreen
export PYTHONPATH="$scratch/src:$scratch/tests"
python="$station/.venv/bin/python"
"$python" -X faulthandler -m unittest -v test_gui.GuiTest.test_dashboard_detail_and_queue_in_demo
"$python" -X faulthandler -m unittest -v test_email_notifications test_gui
gdb -batch -ex run -ex 'thread apply all bt' --args \
    "$python" -X faulthandler -m unittest discover -s tests -v
```

Use `QT_DEBUG_PLUGINS=1` on an isolated rerun to record the actual Qt plugins if a native stack points into platform styling. The full suite uses temporary databases and simulated printers or loopback fixtures.
