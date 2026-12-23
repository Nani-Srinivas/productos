#!/usr/bin/env bash
# Local helper: migrate the schema (as the owner role) and print the next steps.
set -euo pipefail
cd "$(dirname "$0")/.."
alembic upgrade head
echo "Schema is at head. Start the API with: uvicorn app.main:app --reload"
