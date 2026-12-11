#!/bin/sh
set -eu
if [ -z "${MTPREV_OPENAI_KEY:-}" ]; then export MTPREV_USE_MODEL=false; fi
node /bootstrap/bootstrap.mjs
exec n8n start
