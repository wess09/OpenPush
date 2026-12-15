"""Prepare and inspect OpenPush SDKs without performing registry writes."""
from __future__ import annotations

import argparse
from email.parser import BytesParser
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

VERSION = r"(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}"
GO_MODULE = "github.com/wess09/OpenPush/go"
REPOSITORY = "https://github.com/wess09/OpenPush"
SCOPE = r"@[a-z0-9][a-z0-9_-]{0,38}/openpush"
JVM = "io.github.wess09"
XML = "{http://maven.apache.org/POM/4.0.0}"


def require(condition, reason):
    if not condition:
        raise SystemExit(reason)


def args():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=("stage", "go-proxy", "seal", "verify", "gate"))
    p.add_argument("--version", required=True)
    p.add_argument("--directory", type=lambda p: Path(p).resolve())
    p.add_argument("--kind", choices=("python", "npm", "go", "jvm"))
    p.add_argument("--npm-package", default="@openpush-preview/openpush")
    p.add_argument("--main-sha", default="")
    p.add_argument("--timestamp", default="")
    p.add_argument("--publish", action="store_true")
    p.add_argument("--skip-npm", action="store_true", help="Skip npm only in the coordinated release gate.")
    inputs = p.parse_args()
    require(re.fullmatch(VERSION, inputs.version), "Expected stable version MAJOR.MINOR.PATCH.")
    require(inputs.version.split(".")[0] in {"0", "1"}, "Go module path must change before releasing v2 or later.")
    require(re.fullmatch(SCOPE, inputs.npm_package), "Expected an explicitly scoped npm package ending /openpush.")
    if inputs.command != "gate":
        require(inputs.directory is not None, "Supply an explicit artifact/source directory.")
    if inputs.command != "stage":
        require(re.fullmatch("[0-9a-f]{40}", inputs.main_sha), "Expected the tested Git commit.")
    return inputs


def read(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def replace(text, exp, value, expected=1):
    output, count = re.subn(exp, lambda m: value, text)
    require(count == expected, f"Source metadata changed unexpectedly: {exp}")
    return output


def stage(a):
    source = a.directory
    runtime = source / "pyproject.toml"
    text = runtime.read_text()
    old_version = tomllib.loads(text)["project"]["version"]
    runtime.write_text(replace(text, rf'(?m)^version = "{re.escape(old_version)}"$',
                               f'version = "{a.version}"'))
    # Preserve the locked dependency graph. The local package's version is recorded in uv.lock too.
    lock = source / "uv.lock"
    text = lock.read_text()
    exp = rf'(?m)^name = "openpush"\nversion = "{re.escape(old_version)}"$'
    lock.write_text(replace(text, exp, f'name = "openpush"\nversion = "{a.version}"'))
    p = source / "js/package.json"
    manifest = read(p)
    manifest.update(name=a.npm_package, version=a.version, private=not a.publish)
    manifest["repository"] = {"type": "git", "url": "git+" + REPOSITORY + ".git", "directory": "js"}
    if a.publish:
        manifest["publishConfig"] = {"access": "public", "registry": "https://registry.npmjs.org"}
    else:
        manifest.pop("publishConfig", None)
    write(p, manifest)
    lock = source / "js/package-lock.json"
    npm_lock = read(lock)
    for entry in (npm_lock, npm_lock["packages"][""]):
        entry.update(name=a.npm_package, version=a.version)
    write(lock, npm_lock)
    for doc in (source / "js/README.md", source / "js/README.zh-CN.md"):
        text = doc.read_text().replace("npm install openpush", "npm install " + a.npm_package)
        text = text.replace("'openpush'", "'" + a.npm_package + "'").replace('"openpush"', '"' + a.npm_package + '"')
        doc.write_text(text)
    for path in (source / "java/pom.xml", source / "java/tests/pom.xml"):
        text = path.read_text()
        versions = re.findall(r'(<artifactId>openpush(?:-consumer-test)?</artifactId>\s*<version>)([^<]+)(</version>)', text)
        require(len(versions) in (1, 2), "Could not find immutable Maven release coordinates.")
        path.write_text(re.sub(r'(<artifactId>openpush(?:-consumer-test)?</artifactId>\s*<version>)([^<]+)(</version>)',
                               lambda m: m[1] + a.version + m[3], text))


def go_proxy(a):
    # The source root is already a checkout of the exact commit; do not package generated files.
    tracked = subprocess.check_output(
        ["git", "ls-tree", "-r", "-z", "--name-only", a.main_sha, "go/"]
    ).decode().strip("\0").split("\0")
    require(tracked and tracked[0].startswith("go/"), "No tracked module files")
    require(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", a.timestamp), "Expected UTC Git timestamp")
    v = "v" + a.version
    output = a.directory
    output.mkdir(parents=True, exist_ok=True)
    target = output / "github.com/wess09/!open!push/go/@v"
    target.mkdir(parents=True)
    shutil.copyfile("go/go.mod", target / (v + ".mod"))
    write(target / (v + ".info"), {"Version": v, "Time": a.timestamp})
    (target / "list").write_text(v + "\n")
    with zipfile.ZipFile(target / (v + ".zip"), "w", compression=zipfile.ZIP_DEFLATED) as z:
        for file in tracked:
            p = Path(file)
            require(p.is_file() and not p.is_symlink(), "Tracked Go entry is not a regular file")
            z.write(p, GO_MODULE + "@" + v + "/" + p.relative_to("go").as_posix())
    # The private/offline proxy format also includes the sole runtime dependency.
    d = read(output.parent / "websocket-download.json")
    dep = output / "github.com/gorilla/websocket/@v"
    dep.mkdir(parents=True)
    for field, suffix in (("Info", ".info"), ("GoMod", ".mod"), ("Zip", ".zip")):
        shutil.copyfile(d[field], dep / (d["Version"] + suffix))
    (dep / "list").write_text(d["Version"] + "\n")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def artifact_paths(a):
    d = a.directory
    v = a.version
    if a.kind == "python":
        wheel, sdist = d / f"openpush-{v}-py3-none-any.whl", d / f"openpush-{v}.tar.gz"
        with zipfile.ZipFile(wheel) as archive:
            metadata = BytesParser().parsebytes(archive.read(f"openpush-{v}.dist-info/METADATA"))
        with tarfile.open(sdist, "r:gz") as archive:
            source_meta = BytesParser().parse(archive.extractfile(f"openpush-{v}/PKG-INFO"))
        require(all(m["Name"] == "openpush" and m["Version"] == v for m in (metadata, source_meta)),
                "Wrong Python release metadata.")
        return [wheel, sdist]
    if a.kind == "npm":
        files = sorted(d.glob("*.tgz"))
        require(len(files) == 1, "Expected exactly one npm tarball.")
        with tarfile.open(files[0], "r:gz") as bundle:
            manifest = json.load(bundle.extractfile("package/package.json"))
            require(manifest["name"] == a.npm_package and manifest["version"] == v
                    and manifest["private"] is not a.publish, "Wrong npm release metadata.")
            require(manifest["repository"]["url"] == "git+" + REPOSITORY + ".git", "Wrong npm source repository.")
        return files
    if a.kind == "jvm":
        files = [d / f"openpush-{v}.jar", d / f"openpush-{v}.pom"]
        root = ET.parse(files[1]).getroot()
        require([root.findtext(XML + key) for key in ("groupId", "artifactId", "version")]
                == [JVM, "openpush", v], "Wrong Maven release coordinates.")
        aar = d / f"openpush-android-{v}.aar"
        if aar.is_file():
            files.append(aar)
        return files
    if a.kind == "go":
        module = d / "github.com/wess09/!open!push/go/@v"
        ver = "v" + v
        require(read(module / (ver + ".info"))["Version"] == ver, "Wrong Go proxy release version.")
        with zipfile.ZipFile(module / (ver + ".zip")) as archive:
            require(all(n.startswith(f"{GO_MODULE}@{ver}/") for n in archive.namelist()),
                    "Wrong Go module archive root.")
            require(archive.read(f"{GO_MODULE}@{ver}/go.mod") == (module / (ver + ".mod")).read_bytes(),
                    "Go proxy module metadata does not match.")
        return sorted(p for p in d.rglob("*") if p.is_file() and p.name != "SHA256.json")
    raise SystemExit("--kind is required")


def seal(a):
    files = artifact_paths(a)
    require(files, "No artifacts.")
    data = {"version": a.version, "commit": a.main_sha, "artifacts": {
        p.relative_to(a.directory).as_posix(): digest(p) for p in files
    }}
    target = a.directory / "SHA256.json"
    if a.command == "verify":
        require(read(target) == data, "Ref/version or artifact integrity mismatch.")
    else:
        write(target, data)


def get_json(url, allow404=False):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "OpenPush-release-preflight"})
    try:
        with urllib.request.urlopen(req, timeout=12) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        if e.code == 404 and allow404:
            return None
        raise SystemExit(f"Registry preflight failed ({e.code}): {url}")


def gate(a):
    # Administrative attestations are not a substitute for verification below. No registry writes here.
    require(os.environ.get("PUBLIC_REPO") == "true", "Repository is not public; public Go release is blocked.")
    require(os.environ.get("RELEASE_READY") == "true", "Maintainer has not enabled coordinated releases.")
    require(os.environ.get("RELEASE_CONFIRM") == f"release {a.version}", "Missing exact release confirmation.")
    if not a.skip_npm:
        require(os.environ.get("NPM_APPROVED_NAME") == a.npm_package, "npm namespace has not been approved.")
        npm_name = urllib.parse.quote(a.npm_package, safe="@")
        doc = get_json(f"https://registry.npmjs.org/{npm_name}", allow404=True)
        auth = os.environ.get("NPM_PUBLISH_AUTH")
        if doc is None:
            require(auth == "bootstrap", "npm project absent: configure an owner-approved first-release credential.")
        else:
            require(auth == "oidc", "Existing packages must use the configured trusted publisher.")
            require(a.version not in doc.get("versions", {}), "npm version already exists.")
            current = doc.get("versions", {}).get(doc.get("dist-tags", {}).get("latest"), {})
            repository = current.get("repository") or {}
            url = repository if isinstance(repository, str) else repository.get("url", "")
            require(url.removeprefix("git+").removesuffix(".git") == REPOSITORY,
                    "Existing npm package belongs to a different repository.")
    py = get_json(f"https://pypi.org/pypi/openpush/{a.version}/json", allow404=True)
    require(py is None, "PyPI version already exists.")
    # The branch, Maven Portal and tag guards are enforced by the trusted workflow itself.
    print("Preflight passed; registry authentication and acceptance still happen in protected jobs.")


if __name__ == "__main__":
    a = args()
    {"stage": stage, "go-proxy": go_proxy, "seal": seal, "verify": seal, "gate": gate}[a.command](a)
