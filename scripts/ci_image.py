"""Read the config digest from Docker's saved image, including multi-manifest builds."""
import hashlib
import json
import sys
import tarfile


def config_digest(filename, metadata):
    with tarfile.open(filename) as archive:
        entry, = json.load(archive.extractfile("manifest.json"))
        data = archive.extractfile(entry["Config"]).read()
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        if digest[7:] not in entry["Config"]:
            raise ValueError("Saved image config digest mismatch")
        if len(json.loads(data)["rootfs"]["diff_ids"]) != len(entry["Layers"]):
            raise ValueError("Unexpected layer count")
        if metadata.get("containerimage.config.digest", digest) != digest:
            raise ValueError("Build and archive config disagree")
        return digest


if __name__ == "__main__":
    with open(sys.argv[2]) as source:
        print(config_digest(sys.argv[1], json.load(source)))
