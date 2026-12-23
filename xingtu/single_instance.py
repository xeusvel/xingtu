"""Keep one 星图 main window per signed-in user.

Launching the app again (from the desktop, Start menu, taskbar, or by opening
an image while 星图 is already running) sends the new arguments to the existing
window over a local socket instead of opening another main window.  The
existing window is brought to the front and, when a file/folder was passed,
opens it.
"""

from __future__ import annotations

import getpass
import json
import os
from typing import Iterable

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


def server_name() -> str:
    """Stable per-user local-socket name (safe for Windows named pipes)."""

    user = os.environ.get("USERNAME") or ""
    if not user:
        try:
            user = getpass.getuser()
        except Exception:  # noqa: BLE001
            user = "user"
    safe = "".join(ch if (ch.isalnum() or ch in "-_.") else "_" for ch in user)
    return f"XingTu.MainWindow.v1.{safe or 'user'}"


class SingleInstance(QObject):
    """Tiny QLocalSocket guard for the main GUI process."""

    message_received = Signal(list)

    def __init__(self, name: str | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self._name = name or server_name()
        self._server: QLocalServer | None = None
        self._sockets: list[QLocalSocket] = []
        self._buffers: dict[int, bytearray] = {}

    @property
    def name(self) -> str:
        return self._name

    # -- second instance ----------------------------------------------------
    def notify_existing(self, args: Iterable[str], timeout_ms: int = 500) -> bool:
        """Send this launch's arguments to an existing instance.

        Returns True when an existing server accepted the message.  Returns
        False when no other instance is listening (we are the first one).
        """

        socket = QLocalSocket(self)
        socket.connectToServer(self._name)
        if not socket.waitForConnected(timeout_ms):
            socket.abort()
            socket.deleteLater()
            return False
        payload = json.dumps(
            {"args": [str(a) for a in args]}, ensure_ascii=False
        ).encode("utf-8") + b"\n"
        accepted = socket.write(payload)
        socket.flush()
        # On Windows a small pipe write is often flushed synchronously, in
        # which case waitForBytesWritten() returns False even though the
        # bytes were accepted.  Check bytesToWrite() instead.
        ok = accepted == len(payload)
        if socket.bytesToWrite() > 0:
            ok = socket.waitForBytesWritten(timeout_ms) and socket.bytesToWrite() == 0
        try:
            socket.flush()
            socket.disconnectFromServer()
            if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                socket.waitForDisconnected(timeout_ms)
        except Exception:  # noqa: BLE001
            pass
        socket.deleteLater()
        return bool(ok)

    # -- first instance -----------------------------------------------------
    def listen(self) -> bool:
        """Become the server for future launches."""

        if self._server is not None:
            return True
        server = QLocalServer(self)
        try:
            server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        except Exception:  # noqa: BLE001 - older Qt; default is still fine
            pass
        if not server.listen(self._name):
            # Drop a stale named pipe left by a crashed previous process.
            QLocalServer.removeServer(self._name)
            if not server.listen(self._name):
                server.deleteLater()
                return False
        server.newConnection.connect(self._on_new_connection)
        self._server = server
        return True

    def close(self) -> None:
        for socket in list(self._sockets):
            try:
                socket.disconnectFromServer()
                socket.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        self._sockets.clear()
        self._buffers.clear()
        if self._server is not None:
            try:
                self._server.close()
            except Exception:  # noqa: BLE001
                pass
            self._server.deleteLater()
            self._server = None
        try:
            QLocalServer.removeServer(self._name)
        except Exception:  # noqa: BLE001
            pass

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is None:
                break
            self._sockets.append(socket)
            self._buffers[id(socket)] = bytearray()
            socket.readyRead.connect(lambda s=socket: self._read_socket(s))
            socket.disconnected.connect(lambda s=socket: self._drop_socket(s))
            if socket.bytesAvailable() > 0:
                self._read_socket(socket)

    def _read_socket(self, socket: QLocalSocket) -> None:
        buffer = self._buffers.get(id(socket))
        if buffer is None:
            return
        buffer.extend(bytes(socket.readAll()))
        while b"\n" in buffer:
            line, _, rest = bytes(buffer).partition(b"\n")
            buffer[:] = rest
            try:
                payload = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            args = payload.get("args") if isinstance(payload, dict) else None
            if isinstance(args, list):
                self.message_received.emit([str(item) for item in args])
            try:
                socket.disconnectFromServer()
            except Exception:  # noqa: BLE001
                pass
            break

    def _drop_socket(self, socket: QLocalSocket) -> None:
        self._buffers.pop(id(socket), None)
        if socket in self._sockets:
            self._sockets.remove(socket)
        socket.deleteLater()
