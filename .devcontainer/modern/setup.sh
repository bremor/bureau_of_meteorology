#!/usr/bin/env bash

set -euo pipefail

if ! command -v uv >/dev/null 2>&1; then
    python3 -m pip install --user uv
    export PATH="$HOME/.local/bin:$PATH"
fi

venv="$HOME/.venv-bom-2026"
uv venv --no-project --python 3.14 --seed --allow-existing "$venv"
uv pip install --python "$venv/bin/python" \
    "homeassistant==2026.12.4" \
    "iso8601>=2.1.0" \
    "python-dateutil>=2.9.0,<3.0.0" \
    "mutagen>=1.47.0" \
    "numpy>=1.26.0" \
    "pytest>=9.2.0" \
    "pytest-asyncio>=1.5.0" \
    "pytest-cov>=7.1.0" \
    "ruff>=0.17.8" \
    "pyright>=1.1.414"
