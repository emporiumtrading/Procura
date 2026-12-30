"""A small, encrypted CI fixture. Never publish the recovery file or its key."""
import base64
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet, InvalidToken


def seal(directory, archive, objects):
    # A one-use key remains in the calling process, away from the runner's files.
    key = Fernet.generate_key()
    def encoded(data):
        return base64.b64encode(data).decode("ascii")
    body = json.dumps({"schema": 1, "database": encoded(archive),
                       "objects": {path: encoded(data) for path, data in objects.items()}}).encode()
    output = Path(directory) / "snapshot.fernet"
    with os.fdopen(os.open(output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as fp:
        fp.write(Fernet(key).encrypt(body))
        fp.flush()
        os.fsync(fp.fileno())
    return output, key


def unseal(data, key):
    payload = json.loads(Fernet(key).decrypt(data))
    if payload["schema"] != 1:
        raise ValueError("Unsupported snapshot")
    return (base64.b64decode(payload["database"], validate=True),
            {name: base64.b64decode(value, validate=True) for name, value in payload["objects"].items()})


def check_copy(output, key):
    data = output.read_bytes()
    for candidate, test_key in ((data, Fernet.generate_key()), (data[:len(data)//2], key)):
        try:
            unseal(candidate, test_key)
        except InvalidToken:
            continue
        raise RuntimeError("Unexpected restore acceptance")
    print("PASS encrypted backup rejected a different key and truncated copy before database restore")
    return unseal(data, key)


if __name__ == "__main__":
    fixture = (b"synthetic", {"fixture": b"test object"})
    with TemporaryDirectory() as temp:
        path, key = seal(temp, *fixture)
        assert path.stat().st_mode & 0o077 == 0
        assert check_copy(path, key) == fixture
