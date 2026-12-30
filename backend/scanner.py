"""ClamAV definition checks. Run the scanner and API in UTC."""
from datetime import datetime, timezone
import socket
import time


def read_record(connection, timeout):
    deadline = time.monotonic() + timeout
    response = bytearray()
    with connection.makefile("rb") as stream:
        while len(response) <= 1024:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            connection.settimeout(remaining)
            part = stream.read(1)
            if part == b"\0":
                return bytes(response)
            if not part:
                break
            response.extend(part)
    raise OSError("Missing or oversized scanner response")


def definition_state(response, now, max_hours):
    try:
        engine, revision, timestamp = response.decode("ascii").split("/")
        if not engine.startswith("ClamAV ") or not revision.isdecimal() or int(revision) < 1:
            return "unverified"
        issued = datetime.strptime(timestamp, "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
        age = (now - issued).total_seconds()
    except (ValueError, OverflowError):
        return "unverified"
    if age < 0:
        return "unverified"
    return "current" if age <= 3600 * max_hours else "stale"


def scanner_state(settings):
    if not settings.CLAMD_HOST:
        return "disabled"
    try:
        with socket.create_connection((settings.CLAMD_HOST, settings.CLAMD_PORT), timeout=1) as conn:
            conn.sendall(b"zVERSION\0")
            reply = read_record(conn, 1)
    except OSError:
        return "unavailable"
    return definition_state(reply, datetime.now(timezone.utc), settings.CLAMD_MAX_AGE_HOURS)
