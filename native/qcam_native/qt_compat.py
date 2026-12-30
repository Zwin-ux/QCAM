"""The desktop application uses Qt 6 Essentials only."""
from PySide6 import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt
Signal = QtCore.Signal
QShortcut = QtGui.QShortcut


def event_loop(app):
    return app.exec()
