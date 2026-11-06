"""Explicit download command; never called by a user forecast request."""
from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

from ..providers.forecast.local import ARTIFACTS, ROOT, artifact_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=ROOT / "data/models")
    args = parser.parse_args()
    for name, (repo, revision) in ARTIFACTS.items():
        path = args.directory / name
        try:
            artifact_path(args.directory, name, verify=True)
            print(f"{name}: verified")
            continue
        except (OSError, ValueError, KeyError, TypeError):
            pass
        path.mkdir(parents=True, exist_ok=True)
        hashes = {}
        for file in ("config.json", "model.safetensors"):
            url = f"https://huggingface.co/{repo}/resolve/{revision}/{file}"
            temporary = path / (file + ".partial")
            digest = hashlib.sha256()
            # Public artifact request, no tokens or user data are transmitted.
            with urllib.request.urlopen(url, timeout=60) as response, temporary.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    digest.update(chunk)
                    output.write(chunk)
            temporary.replace(path / file)
            hashes[file] = digest.hexdigest()
        manifest = {"repository": repo, "revision": revision, "sha256": hashes}
        (path / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"{name}: downloaded revision {revision}")


if __name__ == "__main__":
    main()
