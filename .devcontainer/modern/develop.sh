#!/usr/bin/env bash

set -euo pipefail

cd "$(dirname "$0")/../.."

venv="$HOME/.venv-bom-2026"
config="$PWD/.config-ha-2026"
if [[ ! -x "$venv/bin/hass" ]]; then
    echo "Missing Home Assistant environment; run bash .devcontainer/modern/setup.sh first." >&2
    exit 1
fi

mkdir -p "$config"
if [[ ! -e "$config/configuration.yaml" ]]; then
    cp -n config/configuration.yaml "$config/configuration.yaml"
fi

export PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}$PWD"
exec "$venv/bin/hass" --config "$config" --debug
