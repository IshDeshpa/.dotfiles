#!/usr/bin/env bash
# Pull an embedding model. Connecting to :11434 starts Ollama on demand. Default: qwen3-embedding:0.6b.
set -euo pipefail
ollama pull "${1:-qwen3-embedding:0.6b}"
