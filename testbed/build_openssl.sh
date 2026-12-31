#!/usr/bin/env bash
# Build OpenSSL into its own folder, so that the system library stays untouched.
# Usage: sudo testbed/build_openssl.sh [version] [prefix]
set -euo pipefail
version="${1:-3.5.10}"
prefix="${2:-/opt/openssl-${version%.*}}"
base="https://github.com/openssl/openssl/releases/download/openssl-${version}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -fsSLO "${base}/openssl-${version}.tar.gz"
curl -fsSLO "${base}/openssl-${version}.tar.gz.sha256"
# The checksum file holds either "hash" or "hash  name"; only the hash is used.
echo "$(awk '{print $1}' "openssl-${version}.tar.gz.sha256")  openssl-${version}.tar.gz" | sha256sum -c -
tar xzf "openssl-${version}.tar.gz"
cd "openssl-${version}"
./Configure --prefix="$prefix" --openssldir="$prefix/ssl" shared no-tests
make -j"$(nproc)"
make install_sw
lib="$prefix/lib64"; [ -d "$lib" ] || lib="$prefix/lib"
LD_LIBRARY_PATH="$lib" "$prefix/bin/openssl" list -kem-algorithms | grep -i X25519MLKEM768
echo "Done. Before starting an agent: export LIBCRYPTO=$lib/libcrypto.so.3"
