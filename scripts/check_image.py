"""Inspect every layer of the CI fixture image, including removed files."""
import json
import sys
import tarfile

with tarfile.open(sys.argv[1]) as image:
    layers = json.load(image.extractfile("manifest.json"))[0]["Layers"]
    assert layers
    for name in layers:
        with tarfile.open(fileobj=image.extractfile(name), mode="r|*") as layer:
            for member in layer:
                if not member.isfile():
                    continue
                if member.name.endswith("/.env"):
                    raise SystemExit("Unexpected environment file in image")
                stream = layer.extractfile(member)
                tail = b""
                while chunk := stream.read(1024 * 1024):
                    if b"PROCURA_BUILD_SENTINEL=TEST_ONLY" in tail + chunk:
                        raise SystemExit("Configuration entered an image layer")
                    tail = chunk[-64:]
print("Verified", len(layers), "layers")
