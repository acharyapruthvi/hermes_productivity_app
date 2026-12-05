"""Shared test helper: really delete a window at the end of a test.

close() only hides a window. Hidden windows pile up across a full test run, and every new
window restyles all of them (theme.apply -> app.setStyleSheet), so the suite slows down
more and more until it looks hung. Deleting them keeps each test's cost flat.
"""
from PyQt6.QtCore import QCoreApplication, QEvent, QThread


def dispose(*widgets):
    # Let pending zero-delay timers (e.g. the calendar's scroll-to-now lambda) run while their
    # widgets still exist; firing them after deletion aborts the process.
    QCoreApplication.processEvents()
    for w in widgets:
        if w is None:
            continue
        w.close()
        # Deleting a window while one of its QThreads (e.g. the weather fetch) still runs aborts
        # the whole process, so wait for them and keep the window if one won't stop.
        threads = w.findChildren(QThread)
        for t in threads:
            t.wait(5000)
        if not any(t.isRunning() for t in threads):
            w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
