"""Sonatype Portal client for the protected release jobs only."""
import base64
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
from uuid import UUID, uuid4


API = "https://central.sonatype.com/api/v1/publisher/"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_k):
        return None  # Never forward an Authorization header after a redirect.


def post(path, payload=b"", content_type=None):
    user = os.environ["CENTRAL_USERNAME"]
    token = os.environ["CENTRAL_TOKEN"]
    if not user or not token:
        raise SystemExit("The protected Central environment is missing credentials.")
    bearer = base64.b64encode(f"{user}:{token}".encode()).decode()
    headers = {"Authorization": f"Bearer {bearer}", "User-Agent": "OpenPush Gradle/Maven release"}
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(API + path, data=payload, method="POST", headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=60) as response:
            body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise SystemExit("Unexpected Central Portal response size.")
            return body
    except urllib.error.HTTPError as error:
        raise SystemExit(f"Central Portal request failed with HTTP {error.code}; no retry.")


def state(deployment):
    return json.loads(post(f"status?id={deployment}"))["deploymentState"]


def wait(deployment, target, minutes):
    until = time.monotonic() + minutes * 60
    while time.monotonic() < until:
        current = state(deployment)
        print(f"Central {deployment}: {current}", flush=True)
        if current == target:
            return
        if current in ("FAILED", "PUBLISHED") or (current == "PUBLISHING" and target == "VALIDATED"):
            raise SystemExit("Unexpected status. Inspect Central Portal before retrying.")
        time.sleep(12)
    raise SystemExit("Central remains pending; inspect the deployment. Do not upload again blindly.")


def run(action, arg):
    if action == "stage":
        file = Path(arg)
        if file.stat().st_size > 20 * 1024 * 1024:
            raise SystemExit("Central bundle exceeds the release's size limit.")
        boundary = uuid4().hex
        payload = (f'--{boundary}\r\nContent-Disposition: form-data; name="bundle"; filename="central-bundle.zip"'
                   f'\r\nContent-Type: application/octet-stream\r\n\r\n').encode()
        payload += file.read_bytes() + f'\r\n--{boundary}--\r\n'.encode()
        deployment = UUID(post("upload?publishingType=USER_MANAGED", payload,
                               f"multipart/form-data; boundary={boundary}").decode().strip())
        print(f"Central staging deployment: {deployment}", flush=True)
        wait(deployment, "VALIDATED", 8)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"deployment={deployment}\n")
    elif action == "publish":
        deployment = UUID(arg)
        current = state(deployment)
        if current == "VALIDATED":
            post(f"deployment/{deployment}")  # Never retry this mutation on network error.
        elif current not in ("PUBLISHING", "PUBLISHED"):
            raise SystemExit("Refusing to publish a deployment that is not validated.")
        wait(deployment, "PUBLISHED", 12)
    else:
        raise SystemExit("Expected stage or publish")


if __name__ == "__main__":
    run(*sys.argv[1:])
