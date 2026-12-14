#!/bin/sh
set -eu
if [ -z "${MTPREV_OPENAI_KEY:-}" ]; then export MTPREV_USE_MODEL=false; fi
if ! node /bootstrap/bootstrap.mjs; then
  echo 'MTPREV.AI: importação pendente. Abra o n8n, conclua o cadastro do proprietário se solicitado e reinicie o serviço para repetir a importação.' >&2
  export MTPREV_USE_MODEL=false
fi
exec n8n start
