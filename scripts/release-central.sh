#!/usr/bin/env bash
# Central Portal upload is USER_MANAGED; the separate protected publish job promotes it.
set -euo pipefail
op="$1"
shift
root=$(git rev-parse --show-toplevel)
case "$op" in
  stage)
    version="$1" sha="$2" npm_name="$3" tested=$(realpath "$4")
    test -n "${MAVEN_GPG_KEY:-}" && test -n "${MAVEN_GPG_KEY_FINGERPRINT:-}"
    dirname=$(mktemp -d)
    timestamp=$(date -u -d "$(git show -s --format=%cI "$sha")" +%FT%TZ)
    git archive "$sha" | tar -x -C "$dirname"
    python "$root/scripts/release.py" stage --version "$version" --directory "$dirname" --npm-package "$npm_name" --publish
    # Package the Central form locally; never let the Maven deploy goal upload automatically.
    mvn -B -ntp -f "$dirname/java/pom.xml" -Pcentral -Dcentral.skipUpload=true \
      "-Dproject.build.outputTimestamp=$timestamp" deploy
    bundle="$dirname/java/target/central-publishing/central-bundle.zip"
    python - "$bundle" "$tested" "$version" <<'PY'
import pathlib,sys,zipfile
bundle,tested,v=pathlib.Path(sys.argv[1]),pathlib.Path(sys.argv[2]),sys.argv[3]
with zipfile.ZipFile(bundle) as z:
    p=f"io/github/wess09/openpush/{v}/openpush-{v}"
    for suffix in ("jar","pom"):
        expected=(tested/f"openpush-{v}.{suffix}").read_bytes()
        if z.read(p+"."+suffix)!=expected:
            raise SystemExit(f"Central {suffix} differs from tested artifact; refusing to upload")
    for suffix in (".jar.asc",".pom.asc","-sources.jar.asc","-javadoc.jar.asc"):
        if p+suffix not in z.namelist(): raise SystemExit("Missing Central signature: "+suffix)
PY
    python "$root/scripts/central-portal.py" stage "$bundle"
    ;;
  publish)
    python "$root/scripts/central-portal.py" publish "$1"
    ;;
  *) exit 2 ;;
esac
