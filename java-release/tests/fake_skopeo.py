"""Nachbau von skopeo für Tests (inspect --raw, list-tags, copy) über eine Zustandsdatei.

Antwortet wie skopeo: Exit 2 mit "manifest unknown" für einen fehlenden Tag, Exit 1 mit "denied" bzw.
"500 Internal Server Error" für verweigerte bzw. kaputte Images.
"""

import hashlib
import json
import os
import sys
import tarfile

FLAGS_WITH_VALUE = {"--authfile", "--override-os", "--override-arch", "--retry-times"}


def main() -> int:
    state_path = os.environ["FAKE_SKOPEO_STATE"]
    with open(os.environ["FAKE_SKOPEO_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps(sys.argv[1:]) + "\n")
    state = json.load(open(state_path, encoding="utf-8"))
    args = sys.argv[1:]
    command, rest = args[0], args[1:]
    refs, index = [], 0
    while index < len(rest):
        arg = rest[index]
        if arg in FLAGS_WITH_VALUE:
            index += 2
            continue
        if not arg.startswith("--"):
            refs.append(arg)
        index += 1

    def split(ref: str) -> tuple[str, str, str]:
        body = ref.removeprefix("docker://")
        if "@" in body:
            image, digest = body.split("@", 1)
            return image, "@", digest
        image, tag = body.rsplit(":", 1)
        return image, ":", tag

    def find(image: str, sep: str, ref: str) -> str | None:
        if sep == ":":
            return state["tags"].get(f"{image}:{ref}")
        for key, raw in state["tags"].items():
            if key.rsplit(":", 1)[0] == image and "sha256:" + hashlib.sha256(raw.encode()).hexdigest() == ref:
                return raw
        return None

    def problems(image: str) -> int | None:
        if image in state["broken"]:
            print(f"time=x level=fatal msg=\"Error parsing image name: reading manifest of {image}: received unexpected HTTP status: 500 Internal Server Error\"", file=sys.stderr)
            return 1
        if image in state["denied"]:
            print(f"time=x level=fatal msg=\"Error parsing image name: reading manifest of {image}: denied: requested access to the resource is denied\"", file=sys.stderr)
            return 1
        return None

    if command == "inspect":
        image, sep, ref = split(refs[0])
        code = problems(image)
        if code is not None:
            return code
        raw = find(image, sep, ref)
        if raw is None:
            print(f"time=x level=fatal msg=\"Error parsing image name: reading manifest {ref} in {image}: manifest unknown\"", file=sys.stderr)
            return 1 if image in state.get("notfound_rc1", []) else 2
        sys.stdout.write(raw)
        return 0
    if command == "list-tags":
        image = refs[0].removeprefix("docker://")
        code = problems(image)
        if code is not None:
            return code
        tags = sorted(key.rsplit(":", 1)[1] for key in state["tags"] if key.rsplit(":", 1)[0] == image)
        if not tags:
            print(f"time=x level=fatal msg=\"Error listing repository tags: fetching tags list: repository name not known to registry; name unknown\"", file=sys.stderr)
            return 2
        print(json.dumps({"Repository": image, "Tags": tags}))
        return 0
    if command == "copy":
        source, target = refs
        if source.startswith("oci-archive:"):
            path = source.removeprefix("oci-archive:").rsplit(":", 1)[0]
            with tarfile.open(path) as tar:
                layout = json.load(tar.extractfile("index.json"))
                digest = layout["manifests"][0]["digest"]
                raw = tar.extractfile(f"blobs/sha256/{digest.split(':')[1]}").read().decode()
        else:
            image, sep, ref = split(source)
            raw = find(image, sep, ref)
            if raw is None:
                print("manifest unknown", file=sys.stderr)
                return 2
        image, sep, tag = split(target)
        code = problems(image)
        if code is not None:
            return code
        state["tags"][f"{image}:{tag}"] = raw
        json.dump(state, open(state_path, "w", encoding="utf-8"))
        return 0
    print(f"fake skopeo: unbekannter Befehl {command}", file=sys.stderr)
    return 125


if __name__ == "__main__":
    sys.exit(main())
