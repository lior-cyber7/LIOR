"""Desktop application entry point bridging PySide6 and asyncio via qasync."""

from __future__ import annotations

import asyncio
import sys

import qasync
from PySide6.QtWidgets import QApplication

from lior.app.bootstrap import build_application_context
from lior.ui.main_window import MainWindow
from lior.ui.theme import STYLESHEET


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("LIOR")
    app.setOrganizationName("LIOR")
    app.setStyleSheet(STYLESHEET)

    ctx = build_application_context()
    window = MainWindow(ctx)
    window.show()

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    with loop:
        rc = int(loop.run_forever())
        loop.run_until_complete(ctx.shutdown())
        return rc


if __name__ == "__main__":
    raise SystemExit(main())
