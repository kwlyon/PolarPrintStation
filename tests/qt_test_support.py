"""Keep native Qt ownership deterministic during offscreen unittest runs."""

import faulthandler
import os
from pathlib import Path

_application = None


def gui_application():
    from PyQt5.QtGui import QFont, QFontDatabase
    from PyQt5.QtWidgets import QApplication

    global _application
    if _application is None:
        faulthandler.enable()
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        # Keep the Python wrapper alive across modules. Production uses Fusion as well.
        _application = QApplication.instance() or QApplication(["polarprintstation-tests", "-style", "Fusion"])
        if os.name == "nt" and not QFontDatabase().families():
            fonts = Path(os.environ["WINDIR"]) / "Fonts"
            for filename in ("segoeui.ttf", "segoeuib.ttf"):
                QFontDatabase.addApplicationFont(str(fonts / filename))
            _application.setFont(QFont("Segoe UI"))
    return _application


def styled_application(test):
    from polarprintstation.widgets import STYLE

    application = gui_application()
    test.addCleanup(application.setStyleSheet, application.styleSheet())
    application.setStyleSheet(STYLE)
    return application


def dispose_widget(widget):
    from PyQt5 import sip
    from PyQt5.QtCore import QCoreApplication, QEvent

    if not sip.isdeleted(widget):
        if not widget.close():
            raise AssertionError("Qt test widget refused to close")
        widget.deleteLater()
        # processEvents() alone need not handle DeferredDelete outside an active event loop.
        QCoreApplication.sendPostedEvents(widget, QEvent.DeferredDelete)
        if not sip.isdeleted(widget):
            raise AssertionError("Qt test widget survived deferred deletion")
