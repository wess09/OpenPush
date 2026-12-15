#!/usr/bin/env python3
"""Validate the exact signed JVM release bundle before passing it to Central.

Usage: python3 java/tools/verify-central-bundle.py path/to/central-bundle.zip 0.1.0
Use a GNUPGHOME containing the release *public* key and set MAVEN_GPG_KEY_FINGERPRINT.
This command does not download keys, use a private key, or contact Central.
"""

import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
from xml.etree import ElementTree
from zipfile import ZipFile

POM_NS = {"m": "http://maven.apache.org/POM/4.0.0"}
REQUIRED_POM = (
    "groupId", "artifactId", "version", "name", "description", "url",
    "licenses/license/name", "licenses/license/url",
    "developers/developer/id", "developers/developer/name",
    "scm/url", "scm/connection", "scm/developerConnection",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(bundle, version, fingerprint):
    stem = f"openpush-{version}"
    prefix = f"io/github/wess09/openpush/{version}/"
    filenames = (f"{stem}.pom", f"{stem}.jar", f"{stem}-sources.jar", f"{stem}-javadoc.jar")
    checksums = ("md5", "sha1", "sha256", "sha512")
    required = {
        prefix + filename + suffix
        for filename in filenames
        for suffix in ("", ".asc", *(f".{kind}" for kind in checksums))
    }
    # Central does not require checksums of signatures; allow them only if valid.
    optional = {prefix + name + ".asc." + kind for name in filenames for kind in checksums}

    with ZipFile(bundle) as archive, tempfile.TemporaryDirectory(prefix="openpush-verify-") as tmp:
        infos = [i for i in archive.infolist() if not i.is_dir()]
        names = {i.filename for i in infos}
        require(len(infos) == len(names) and required <= names <= required | optional,
                "Unexpected, duplicate or missing Maven bundle entries")
        require(sum(i.file_size for i in infos) <= 64 * 1024 * 1024, "Unexpected bundle size")
        for filename in filenames:
            path = Path(tmp) / filename
            data = archive.read(prefix + filename)
            signature = archive.read(prefix + filename + ".asc")
            for kind in checksums:
                digest = archive.read(prefix + filename + "." + kind).decode("ascii").strip()
                require(hashlib.new(kind, data, usedforsecurity=False).hexdigest() == digest.lower(),
                        f"Checksum mismatch: {filename}.{kind}")
                signature_digest = prefix + filename + ".asc." + kind
                if signature_digest in names:
                    expected = archive.read(signature_digest).decode("ascii").strip()
                    require(hashlib.new(kind, signature, usedforsecurity=False).hexdigest() == expected.lower(),
                            f"Signature checksum mismatch: {filename}.{kind}")
            path.write_bytes(data)
            sig = path.with_name(filename + ".asc")
            sig.write_bytes(signature)
            result = subprocess.run([
                "gpg", "--no-options", "--batch", "--no-autostart", "--no-auto-key-retrieve",
                "--trust-model", "always", "--status-fd=1",
                "--verify", str(sig), str(path),
            ], text=True, capture_output=True, check=False, timeout=15)
            signatures = [
                line.split()[2].upper() for line in result.stdout.splitlines()
                if line.startswith("[GNUPG:] VALIDSIG ")
            ]
            require(result.returncode == 0 and signatures == [fingerprint],
                    f"Bad signature or wrong signing fingerprint: {filename}")
            if filename.endswith(".pom"):
                pom = ElementTree.fromstring(data)
                for field in REQUIRED_POM:
                    require(bool(pom.findtext("m:" + "/m:".join(field.split("/")), namespaces=POM_NS)),
                            f"Missing POM metadata: {field}")
                for field, expected in (("groupId", "io.github.wess09"),
                                        ("artifactId", "openpush"), ("version", version)):
                    require(pom.findtext(f"m:{field}", namespaces=POM_NS) == expected,
                            f"Unexpected POM {field}")
            else:
                with ZipFile(path) as jar:
                    entries = set(jar.namelist())
                    marker = "dev/openpush/OpenPush.class"
                    if filename.endswith("-sources.jar"):
                        marker = "dev/openpush/OpenPush.kt"
                    elif filename.endswith("-javadoc.jar"):
                        marker = "dev/openpush/OpenPush.html"
                    require(marker in entries, f"Missing {marker}: {filename}")
                    require(not any(x.startswith("jni/") or x.endswith(".aar") for x in entries),
                            "Central bundle is JVM-only")
    with bundle.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    print(f"Verified io.github.wess09:openpush:{version} (4 artifacts, 4 signatures, checksums)")
    print(f"SHA-256: {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("version")
    args = parser.parse_args()
    fingerprint = os.getenv("MAVEN_GPG_KEY_FINGERPRINT", "").upper()
    require(re.fullmatch(r"[0-9A-F]{40}|[0-9A-F]{64}", fingerprint) is not None,
            "Set MAVEN_GPG_KEY_FINGERPRINT to the full public key fingerprint")
    require(re.fullmatch(r"[0-9]+[.][0-9]+[.][0-9]+", args.version) is not None,
            "Only stable three-part versions can be verified")
    verify(args.bundle, args.version, fingerprint)
