#!/bin/sh
# Start the local engine for a Freefall client configured for external Gemini Live.
set -eu
cd "$(dirname "$0")/../.."
if [ ! -x .venv/bin/freefall ]; then
  echo 'Build Freefall in this checkout first with make app.' >&2
  exit 1
fi
if [ -z "${GEMINI_API_KEY:-}" ]; then
  GEMINI_API_KEY=$(/usr/bin/security find-generic-password -s ai.freefall.app -a GEMINI_API_KEY -w) || {
    echo 'Save a Gemini key in Freefall Settings and try again.' >&2
    exit 1
  }
  export GEMINI_API_KEY
fi
exec .venv/bin/freefall serve --config docs/profiles/gemini-live.toml --host 127.0.0.1 --port 8796 --only-named-hosted
