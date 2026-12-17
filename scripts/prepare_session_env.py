"""Stage only missing signing keys on the deployment host, never logging their values."""
import os
from pathlib import Path
import re
import secrets
import sys

KEYS = ("POMICH_ADMIN_SESSION_SECRET", "POMICH_PROVIDER_SESSION_SECRET")


def stage(source: Path, candidate: Path) -> None:
    data = source.read_bytes()
    for key in KEYS:
        pattern = rb"(?m)^[ \t]*(?:export[ \t]+)?" + key.encode() + rb"[ \t]*="
        if not re.search(pattern, data):
            data += f"\n{key}={secrets.token_hex(32)}\n".encode()
    with candidate.open("wb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


if __name__ == "__main__":
    stage(Path(sys.argv[1]), Path(sys.argv[2]))
