#!/bin/sh
# Init container: installs the worker's pinned, checksum-verified tools into
# the persistent volume (/work/tools), so restarts don't re-download them, and
# prepares a writable opencode config dir. Runs from the same golang image as
# the worker. To bump a tool: change its version AND sha256 below (verify the
# new tarball against the project's published checksums first).
set -eu

TOOLS=/work/tools
mkdir -p "$TOOLS/bin" /work/home /work/cache /work/xdg/config/opencode /work/xdg/data /work/xdg/state

install_tool() { # name version url sha256 path-inside-tarball
  name=$1 version=$2 url=$3 sha=$4 inner=$5
  dest="$TOOLS/$name-$version"
  if [ ! -x "$dest/$name" ]; then
    echo "installing $name $version"
    tmp=$(mktemp -d)
    curl -sSfL --retry 5 --retry-all-errors --retry-delay 10 -o "$tmp/t.tgz" "$url"
    echo "$sha  $tmp/t.tgz" | sha256sum -c -
    tar -xzf "$tmp/t.tgz" -C "$tmp" "$inner"
    mkdir -p "$dest"
    mv "$tmp/$inner" "$dest/$name"
    chmod 0755 "$dest/$name"
    rm -rf "$tmp"
  fi
  ln -sfn "$dest/$name" "$TOOLS/bin/$name"
}

install_tool opencode 1.18.21 \
  https://github.com/sst/opencode/releases/download/v1.18.21/opencode-linux-x64.tar.gz \
  d910c3ed7613bb5791a328904615d41cc25b7d3a6b470e3199ab0426a995b38a \
  opencode
install_tool gh 2.103.3 \
  https://github.com/cli/cli/releases/download/v2.103.3/gh_2.103.3_linux_amd64.tar.gz \
  4c806978ffce1cec70853302a56d70ac6da4f19bae7adca4e1a8ab00633dd91d \
  gh_2.103.3_linux_amd64/bin/gh
install_tool task 3.54.0 \
  https://github.com/go-task/task/releases/download/v3.54.0/task_linux_amd64.tar.gz \
  680859dbb4d881a9c72d4d9a8f510825450849af8567deacd7302c01124416fb \
  task
install_tool golangci-lint 2.15.0 \
  https://github.com/golangci/golangci-lint/releases/download/v2.15.0/golangci-lint-2.15.0-linux-amd64.tar.gz \
  9b7fe6a6bf6334b98decf8d86b11415ea7889afdabdd1959fdce23af2a9ebcea \
  golangci-lint-2.15.0-linux-amd64/golangci-lint

# The worker (worker.py) needs Python, which the golang image lacks: a
# standalone CPython build (astral-sh/python-build-standalone, the builds uv
# uses), verified against that release's SHA256SUMS when pinned.
PY_VERSION=3.13.17+20261021
PY_DIR="$TOOLS/python-$PY_VERSION"
if [ ! -x "$PY_DIR/bin/python3" ]; then
  echo "installing python $PY_VERSION"
  tmp=$(mktemp -d)
  curl -sSfL --retry 5 --retry-all-errors --retry-delay 10 -o "$tmp/py.tgz" \
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261021/cpython-3.13.17+20261021-x86_64-unknown-linux-gnu-install_only.tar.gz"
  echo "cbda6f7767884fc456860b11fd184391a9320cae00a86c0f49a1c7ac6e236f7a  $tmp/py.tgz" | sha256sum -c -
  tar -xzf "$tmp/py.tgz" -C "$tmp"
  rm -rf "$PY_DIR"
  mv "$tmp/python" "$PY_DIR"
  rm -rf "$tmp"
fi
ln -sfn "$PY_DIR/bin/python3" "$TOOLS/bin/python3"

# opencode installs its provider package (@ai-sdk/openai-compatible) into its
# config dir at runtime, so the dir must be writable: copy the ConfigMap in.
cp /config/opencode.json /work/xdg/config/opencode/opencode.json
rm -rf /work/xdg/config/opencode/prompts
cp -r /config/prompts /work/xdg/config/opencode/prompts

for t in opencode gh task golangci-lint python3; do "$TOOLS/bin/$t" --version 2>/dev/null | head -1 | sed "s/^/$t: /"; done
echo "bootstrap done"
