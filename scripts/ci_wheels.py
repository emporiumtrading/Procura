"""Compare the declared dependency graphs with Linux CPython 3.11 wheel locks."""
import argparse
import hashlib
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
RUNTIME = BACKEND / "runtime-linux-py311.lock"
TEST = BACKEND / "test-linux-py311.lock"
INCLUDE = "-r " + RUNTIME.name


def parse_lock(text, *, tests=False, propose=False):
    lines = text.splitlines()
    if tests and (not lines or lines.pop(0) != INCLUDE):
        raise ValueError("Test lock must include the runtime lock first")
    pins = {}
    for line in lines:
        match = re.fullmatch(r"([a-z0-9]+(?:-[a-z0-9]+)*)==([0-9][a-z0-9.+]*)(?: --hash=sha256:([0-9a-f]{64}))?", line)
        if not match:
            raise ValueError("Invalid wheel lock entry")
        name, version, digest = match.groups()
        if name in pins or (not digest and not propose):
            raise ValueError(f"Duplicate or unhashed wheel: {name}")
        pins[name] = (version, digest)
    if not pins:
        raise ValueError("Empty wheel lock")
    return pins


def compare(expected, actual):
    differences = sorted(k for k in set(expected) | set(actual) if expected.get(k) != actual.get(k))
    if differences:
        raise ValueError("Wheel inventory mismatch: " + ", ".join(differences))


def resolve(directory, requirements, pins):
    directory = directory / Path(requirements).stem
    directory.mkdir()
    constraints = directory / "pins.txt"
    constraints.write_text("".join(f"{k}=={v}\n" for k, (v, _) in pins.items()))
    # Separate directories prevent the runtime pass from hiding a missing test
    # dependency. Constraints pin versions without forcing unused packages in.
    subprocess.run([sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
                    "--quiet", "--only-binary=:all:", "-d", str(directory), "-c", str(constraints),
                    "-r", str(BACKEND / requirements)], check=True)
    actual = {}
    for wheel in directory.glob("*.whl"):
        name, version, _ = wheel.name.split("-", 2)
        name = re.sub(r"[-_.]+", "-", name.lower())
        if name in actual:
            raise ValueError(f"Multiple candidates for {name}")
        with wheel.open("rb") as fp:
            actual[name] = (version, hashlib.file_digest(fp, "sha256").hexdigest())
    return actual


def verify_inventory(runtime, text):
    packages = {}
    for line in text.splitlines():
        raw, version = line.strip().split("==")
        name = re.sub(r"[-_.]+", "-", raw.lower())
        if name in packages:
            raise ValueError("Duplicate installed package")
        packages[name] = version
    # The upstream interpreter supplies the packaging tools. They are outside
    # the application graph unless the resolver reports them as dependencies.
    for tool in ("pip", "wheel", "setuptools"):
        if tool not in runtime:
            packages.pop(tool, None)
    compare({name: pin[0] for name, pin in runtime.items()}, packages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--propose", action="store_true", help="Print candidate hashes without modifying the locks")
    parser.add_argument("--inventory", type=Path, help="Check installed image packages offline")
    args = parser.parse_args()
    if args.inventory:
        verify_inventory(parse_lock(RUNTIME.read_text()), args.inventory.read_text())
        print("PASS installed image inventory matches runtime lock")
        return
    if sys.version_info[:2] != (3, 11) or sys.platform != "linux" or platform.machine() != "x86_64":
        raise SystemExit("Resolve wheels on Linux x86_64 with Python 3.11")
    runtime = parse_lock(RUNTIME.read_text(), propose=args.propose)
    tests = parse_lock(TEST.read_text(), tests=True, propose=args.propose)
    if runtime.keys() & tests.keys():
        raise ValueError("Runtime and test-only pins overlap")
    with tempfile.TemporaryDirectory() as directory:
        for requirements, pins in [("requirements.txt", runtime), ("requirements-test.txt", runtime | tests)]:
            actual = resolve(Path(directory), requirements, pins)
            if args.propose:
                compare({k: v for k, (v, _) in pins.items()}, {k: v for k, (v, _) in actual.items()})
                for name, (version, digest) in sorted(actual.items()):
                    if requirements == "requirements.txt" or name in tests:
                        print(f"WHEEL {name}=={version} --hash=sha256:{digest}")
            else:
                compare(pins, actual)
            print(f"PASS {requirements} resolved {len(actual)} wheels")


if __name__ == "__main__":
    main()
