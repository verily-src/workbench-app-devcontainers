#!/usr/bin/env bash

# install.sh installs the workspace-executor feature: one start script in /opt/workspace-executor.
# The executor itself is not in the image; start-executor.sh fetches it at app start (README.md).

set -o errexit
set -o nounset
set -o pipefail
set -o xtrace

readonly INSTALL_DIR="/opt/workspace-executor"

FEATURE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly FEATURE_DIR

for tool in python3 curl sha256sum tar; do
  if ! command -v "${tool}" > /dev/null; then
    apt-get update -y
    DEBIAN_FRONTEND=noninteractive apt-get -y install --no-install-recommends \
      python3 python3-pip curl coreutils tar ca-certificates
    rm -rf /var/lib/apt/lists/*
    break
  fi
done

mkdir -p "${INSTALL_DIR}"
install -m 755 "${FEATURE_DIR}/start-executor.sh" "${INSTALL_DIR}/start-executor.sh"
install -m 755 "${FEATURE_DIR}/run-as-user.sh" "${INSTALL_DIR}/run-as-user.sh"
