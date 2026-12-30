"""Keep uploads in memory until an isolated scanner approves the bytes."""
import socket
import struct
import uuid
from hashlib import sha256
from fastapi import HTTPException

from backend.config import settings
from backend.database import get_supabase_client


def scan(payload):
    if not settings.CLAMD_HOST:
        raise HTTPException(503, "File scanning unavailable. Upload suspended.")
    try:
        with socket.create_connection((settings.CLAMD_HOST, settings.CLAMD_PORT), timeout=10) as sock:
            sock.sendall(b"zINSTREAM\0")
            for i in range(0, len(payload), 65536):
                part = payload[i:i+65536]
                sock.sendall(struct.pack("!I", len(part)) + part)
            sock.sendall(struct.pack("!I", 0))
            with sock.makefile("rb") as stream:
                response = bytearray()
                while len(response) < 1024:
                    part = stream.read(1)
                    if not part or part == b"\0":
                        break
                    response.extend(part)
                if part != b"\0":
                    raise HTTPException(503, "File scan incomplete")
    except OSError:
        raise HTTPException(503, "File scanner unavailable") from None
    if response.endswith(b" FOUND"):
        raise HTTPException(422, "File rejected by scanner")
    if response != b"stream: OK":
        raise HTTPException(503, "File scan incomplete")


def store_private(bucket, prefix, payload, file_type):
    scan(payload)
    key = f"{prefix}/{uuid.uuid4().hex}"
    try:
        storage = get_supabase_client().storage
        if storage.get_bucket(bucket).public is not False:
            raise ValueError("Private bucket required")
        storage.from_(bucket).upload(path=key, file=payload, file_options={"content-type": file_type})
    except Exception:
        raise HTTPException(503, "Private storage unavailable") from None
    return {"storage_path": f"{bucket}/{key}", "content_sha256": sha256(payload).hexdigest(),
            "scan_status": "clean"}
