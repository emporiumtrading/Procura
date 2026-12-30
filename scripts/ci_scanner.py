"""CI-only stand-in for a dated definition feed. All scan verdicts come from clamd."""
import socket
import socketserver
import struct
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from backend.scanner import read_record


class DefinitionFixture(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(5)
        command = self.rfile.read(9)
        if command == b"zVERSION\0":
            stamp = datetime.now(timezone.utc) - timedelta(hours=self.server.age)
            self.wfile.write(stamp.strftime("ClamAV fixture/1/%a %b %d %H:%M:%S %Y").encode() + b"\0")
            return
        if command != b"zINSTREAM" or self.rfile.read(1) != b"\0":
            return
        with socket.create_connection(("127.0.0.1", 3310), timeout=5) as daemon:
            daemon.sendall(command + b"\0")
            self.server.scans += 1
            while True:
                frame = self.rfile.read(4)
                size, = struct.unpack("!I", frame)
                if size > 65536:
                    raise ValueError("Unexpected fixture size")
                daemon.sendall(frame + self.rfile.read(size))
                if not size:
                    break
            self.wfile.write(read_record(daemon, 5) + b"\0")


@contextmanager
def version_fixture():
    with socketserver.ThreadingTCPServer(("127.0.0.1", 13310), DefinitionFixture) as server:
        server.age = 49
        server.scans = 0
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
