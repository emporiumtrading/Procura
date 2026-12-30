"""CI-only stand-in for a dated definition feed. All scan verdicts come from clamd."""
import socket
import socketserver
import struct
import threading
import time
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


def exercise_reload(work):
    """Load a second inert definition on the disposable loopback daemon only."""
    marker = b"Procura inert refresh control"

    def request(command):
        with socket.create_connection(("127.0.0.1", 3310), timeout=5) as daemon:
            daemon.sendall(command)
            return read_record(daemon, 5)

    frame = b"zINSTREAM\0" + struct.pack("!I", len(marker)) + marker + struct.pack("!I", 0)
    assert request(frame) == b"stream: OK"
    with (work / "definitions" / "refresh.ndb").open("x") as out:
        out.write(f"Procura.Refresh:0:*:{marker.hex()}\n")
    assert request(b"zRELOAD\0") == b"RELOADING"
    for _ in range(50):
        response = request(frame)
        if b"Procura.Refresh" in response and response.endswith(b" FOUND"):
            return marker
        time.sleep(0.2)
    raise RuntimeError("Scanner did not activate the local test definition")
