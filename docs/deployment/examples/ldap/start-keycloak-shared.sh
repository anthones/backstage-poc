#!/usr/bin/env bash
# Source the edited POC profile first. Values cross sudo through poc_sudo.
set -euo pipefail
: "${POC_TOOLS_DIR:?Source the edited PoC profile first}"
source "$POC_TOOLS_DIR/poc-common.sh"
poc_sudo python3 "$POC_TOOLS_DIR/configure-poc-runtime.py" render
poc_identity config --quiet
poc_identity build "$POC_LDAP_RELAY_SERVICE"
poc_identity pull "$POC_KEYCLOAK_SERVICE"
poc_identity up -d
