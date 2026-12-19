import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["GADAY_NO_BLUR"] = "1"

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui import theme  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setFont(theme.ui_font(10))
    from app.ui import gc_guard
    gc_guard.install(app)                               # as in the app: collect on the GUI thread only
    yield app
    gc_guard.uninstall()
    from app.ui import backdrop
    backdrop.uninstall_popup_glass(app)
    from PySide6.QtCore import QEvent
    for w in QApplication.topLevelWidgets():
        w.close()
        w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    QApplication.processEvents()
