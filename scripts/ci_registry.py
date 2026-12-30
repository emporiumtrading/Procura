"""Verify both clean builds in a disposable loopback registry on a hosted CI runner."""
import hashlib
import http.client
import json
import os
import re
import subprocess
import time

ACCEPT = ", ".join((
    "application/vnd.oci.image.index.v1+json", "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=180).strip()


def verify(component, port):
    name = "procura-" + component
    target = f"127.0.0.1:{port}/{name}"
    tag = target + ":fixture"
    current = docker("image", "inspect", "--format", "{{.Id}}", name)
    docker("tag", name, tag)
    pushed = docker("push", tag)
    digest, = re.findall(r"digest: (sha256:[0-9a-f]{64})", pushed)

    def read(kind, ref, size=None, stream=False):
        # Fixed address and no redirect following, even for blob reads.
        if ref != "fixture" and not re.fullmatch(r"sha256:[0-9a-f]{64}", ref):
            raise ValueError("Invalid digest")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=45)
        try:
            conn.request("GET", f"/v2/{name}/{kind}/{ref}", headers={"Accept": ACCEPT})
            res = conn.getresponse()
            if res.status != 200:
                raise ValueError(f"Registry response {res.status}")
            checksum = hashlib.sha256()
            raw = bytearray()
            length = 0
            while block := res.read(1024 * 1024):
                length += len(block)
                checksum.update(block)
                if not stream:
                    if length > 8 * 1024 * 1024:
                        raise ValueError("Unexpected manifest size")
                    raw.extend(block)
            actual = "sha256:" + checksum.hexdigest()
            if actual != (digest if ref == "fixture" else ref) or (size is not None and length != size):
                raise ValueError("Registry content mismatch")
            if kind == "manifests" and res.getheader("Docker-Content-Digest") != actual:
                raise ValueError("Registry manifest header mismatch")
            if not stream:
                return json.loads(raw)
        finally:
            conn.close()

    manifest = read("manifests", "fixture")
    selected = digest
    if "manifests" in manifest:
        image, = [item for item in manifest["manifests"]
                  if item.get("platform", {}).get("os") == "linux"
                  and item["platform"].get("architecture") == "amd64"]
        selected = image["digest"]
        manifest = read("manifests", selected, image["size"])
    config = manifest["config"]
    if current not in {digest, selected, config["digest"]}:
        raise ValueError("Unexpected local image")
    conf = read("blobs", config["digest"], config["size"])
    if (conf["os"], conf["architecture"]) != ("linux", "amd64"):
        raise ValueError("Unexpected platform")
    if len(conf["rootfs"]["diff_ids"]) != len(manifest["layers"]) or not manifest["layers"]:
        raise ValueError("Unexpected layer count")
    for layer in manifest["layers"]:
        read("blobs", layer["digest"], layer["size"], stream=True)
    pinned = target + "@" + digest
    docker("pull", pinned)
    retrieved = docker("image", "inspect", "--format", "{{.Id}}", pinned)
    if retrieved != current:
        raise ValueError("Registry round trip changed image identity")
    print(f"PASS loopback registry {component} local_id={current} manifest={digest} "
          f"platform={selected} config={config['digest']} layers={len(manifest['layers'])}", flush=True)


if __name__ == "__main__":
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or os.getenv("GITHUB_ACTIONS") != "true":
        raise SystemExit("Disposable hosted runner required")
    container = docker("run", "-d", "--rm", "-p", "127.0.0.1::5000", "registry:2.8.3")
    try:
        host, number = docker("port", container, "5000/tcp").split(":")
        if host != "127.0.0.1":
            raise ValueError("Expected loopback registry")
        for _ in range(30):
            probe = http.client.HTTPConnection(host, int(number), timeout=2)
            try:
                probe.request("GET", "/v2/")
                if probe.getresponse().status == 200:
                    break
            except OSError:
                pass
            finally:
                probe.close()
            time.sleep(1)
        else:
            raise RuntimeError("Registry failed to start")
        for component in ("backend", "frontend"):
            verify(component, int(number))
    finally:
        docker("rm", "-fv", container)
