#!/usr/bin/env bash
# Build and exercise SDK artifacts only. No credential access, tag operations or registry writes.
set -euo pipefail
kind="$1"
work="$2"
sha="$3"
version="$4"
npm_name="$5"
mode="$6"
root=$(git rev-parse --show-toplevel)
git -C "$root" rev-parse --verify "$sha^{commit}" >/dev/null
timestamp=$(date -u -d "$(git -C "$root" show -s --format=%cI "$sha")" +%FT%TZ)
export SOURCE_DATE_EPOCH
SOURCE_DATE_EPOCH=$(git -C "$root" show -s --format=%ct "$sha")
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
src="$work/src"
out="$work/dist"
mkdir -p "$src" "$out"
git -C "$root" archive "$sha" | tar -x -C "$src"
release=(python "$root/scripts/release.py")
opts=(--version "$version" --main-sha "$sha" --npm-package "$npm_name")
case "$mode" in
    dry-run) ;;
    publish) opts+=(--publish) ;;
    *) echo 'Invalid release mode.' >&2; exit 1 ;;
esac
# Node's self-import tests run under the maintained source name, before packing the scoped release.
if [[ "$kind" == 'npm' ]]; then
  (cd "$src/js"; npm ci --ignore-scripts --no-audit; npm test)
fi
"${release[@]}" stage --directory "$src" "${opts[@]}"
case "$kind" in
  python)
    cd "$src"
    uv sync --locked
    uv run --locked python -m unittest discover -s tests -v
    uv build --out-dir "$out"
    uv run --locked twine check --strict "$out"/*.whl "$out"/*.tar.gz
    uv venv "$work/consumer-python"
    uv pip install --python "$work/consumer-python/bin/python" "$out"/*.whl
    cd "$work"
    "$work/consumer-python/bin/python" -c 'import importlib.metadata as m,sys,openpush; assert m.version("openpush") == sys.argv[1] and len(openpush.providers()) == 19' "$version"
    ;;
  npm)
    cd "$src/js"
    npm pack --ignore-scripts --pack-destination "$out"
    mkdir "$work/consumer-npm"
    cd "$work/consumer-npm"
    npm init -y >/dev/null
    depfiles="$work/npm-deps"
    mkdir "$depfiles"
    npm pack --offline --ignore-scripts --pack-destination "$depfiles" https://registry.npmjs.org/nodemailer/-/nodemailer-10.6.7.tgz https://registry.npmjs.org/ws/-/ws-8.23.2.tgz
    npm_config_cache="$work/consumer-npm-cache" npm install --offline --ignore-scripts --no-audit "$out"/*.tgz "$depfiles"/*.tgz
    NPM_NAME="$npm_name" node --input-type=module -e 'const {providers}=await import(process.env.NPM_NAME); if(Object.keys(providers()).length!==19) process.exit(1)'
    ;;
  go)
    export GOWORK=off GOTOOLCHAIN=local CGO_ENABLED=0
    cd "$src/go"
    go test -mod=readonly -count=1 ./...
    go vet -mod=readonly ./...
    go mod download -json github.com/gorilla/websocket > "$work/websocket-download.json"
    cd "$root"
    "${release[@]}" go-proxy --directory "$out" --timestamp "$timestamp" "${opts[@]}"
    mkdir "$work/consumer-go"
    cd "$work/consumer-go"
    # The version does not exist in the public database yet. Bypass it only for this temp install.
    export GOPROXY="file://$out" GOSUMDB=off GOMODCACHE="$work/consumer-gomodcache"
    go mod init example.test/openpush-consumer
    go get "github.com/wess09/OpenPush/go@v$version"
    go mod verify
    cat > main.go <<'GO'
package main
import "github.com/wess09/OpenPush/go"
func main() { if len(openpush.Providers()) != 19 { panic("unexpected provider count") } }
GO
    go run -mod=readonly -buildvcs=false .
    ;;
  jvm)
    cd "$src"
    jvm_build=(-B -ntp "-Dproject.build.outputTimestamp=$timestamp")
    mvn "${jvm_build[@]}" -f java/pom.xml install
    mvn "${jvm_build[@]}" -f java/tests/pom.xml verify
    cp "java/target/openpush-$version.jar" "$out/"
    cp java/pom.xml "$out/openpush-$version.pom"
    if command -v gradle >/dev/null && test -n "${ANDROID_HOME:-}"; then
      gradle --no-daemon -p java/android assembleRelease
      cp java/android/build/outputs/aar/openpush-android-release.aar "$out/openpush-android-$version.aar"
    fi
    ;;
  *) echo 'Invalid SDK kind.' >&2; exit 1 ;;
esac
"${release[@]}" seal --kind "$kind" --directory "$out" "${opts[@]}"
"${release[@]}" verify --kind "$kind" --directory "$out" "${opts[@]}"
