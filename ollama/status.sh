#!/usr/bin/env bash
# Show whether Ollama is currently running (it normally isn't) and the socket state.
# Note: `ollama list` and the curl below connect to :11434, which starts Ollama if it's stopped.
systemctl --user --no-pager status ollama-proxy.socket ollama-proxy.service ollama.service 2>&1 | grep -E '^(●|○)|Active:'
echo; ollama list
echo; curl -s localhost:11434/api/embed -d '{"model":"qwen3-embedding:0.6b","input":"hello"}' | head -c 80; echo " ..."
