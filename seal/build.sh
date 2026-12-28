#!/bin/sh
# Builds the library for this computer, and the one for the checker and browsers. The second one is
# the same file, byte for byte, wherever it is built.
set -e
cd "$(dirname "$0")"
cargo build --release --locked
CARGO_ENCODED_RUSTFLAGS="$(printf -- '--remap-path-prefix=%s=/cargo\037--remap-path-prefix=%s=/ebb' \
  "${CARGO_HOME:-$HOME/.cargo}" "$PWD")" \
  cargo build --release --locked --target wasm32-unknown-unknown
cp "${CARGO_TARGET_DIR:-target}/wasm32-unknown-unknown/release/ebb_seal.wasm" ../checker/seal.wasm
