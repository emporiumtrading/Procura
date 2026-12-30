"""Observe the Compose scanner's vendor updater without sending application data."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess

from backend.scanner import definition_state

IMAGE = "clamav/clamav:stable"


def main():
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Use only on the ephemeral GitHub runner")
    if f"    image: {IMAGE}" not in Path("docker-compose.yml").read_text().splitlines():
        raise SystemExit("Review the changed scanner image before qualification")
    evidence = Path(os.environ["RUNNER_TEMP"]) / "procura_ci" / "evidence"
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    name = "procura-update-" + os.environ["GITHUB_RUN_ID"]
    report = {"revision": revision, "image": IMAGE, "result": "unverified", "stage": "pull"}
    # The sandbox gets no environment file, user credentials, mounts, or inbound ports.
    # Do not pass through upstream output, which may contain network identifiers.
    try:
        subprocess.run(["docker", "pull", IMAGE], check=True, timeout=100,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        image = subprocess.check_output(["docker", "image", "inspect", "--format",
                                         "{{index .RepoDigests 0}}", IMAGE], text=True).strip()
        if not re.fullmatch("clamav/clamav@sha256:[0-9a-f]{64}", image):
            raise ValueError("Unexpected scanner image identity")
        report.update(image=image, stage="freshclam")
        check = subprocess.run(
            ["docker", "run", "--name", name, "--env", "TZ=UTC", "--security-opt=no-new-privileges",
             "--entrypoint", "/bin/sh", image, "-ec",
             'freshclam --stdout >/dev/null || exit 11; clamscan --version; '
             'printf "%s" "Procura synthetic staging control" | clamscan --no-summary - >/dev/null || exit 12'],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=150)
        if check.returncode == 12:
            report["stage"] = "scan"
        elif check.returncode == 0:
            report["stage"] = "definition_age"
            state = definition_state(check.stdout.strip(), datetime.now(timezone.utc), 48)
            report.update(result=state, synthetic_scan=True)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        report["result"] = "unavailable"
    finally:
        subprocess.run(["docker", "rm", "-fv", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    (evidence / "scanner-update.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Scanner channel evidence", json.dumps(report))
    if report["result"] != "current":
        print("::warning::P-20 remains open. Vendor update and scan not verified on this runner.")


if __name__ == "__main__":
    main()
