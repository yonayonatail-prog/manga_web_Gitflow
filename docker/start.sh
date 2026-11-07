#!/usr/bin/env bash
set -euo pipefail
mkdir -p /workspace/manga/{master,build,.manga,config,logs} /workspace/models/comfy /workspace/models/planner
cd /opt/manga
# Persist source, revisions, caches and outputs on the RunPod volume. Container
# recreation keeps the project; ordinary starts never replace an existing pack.
if [[ ! -f /workspace/manga/master/script.json ]]; then
  cp examples/master.json /workspace/manga/master/script.json
fi
if [[ ! -f /workspace/manga/config/builder.json ]]; then
  cp config/klein4.json /workspace/manga/config/builder.json
fi
python docker/configure.py
for directory in master build .manga; do
  if [[ ! -L /opt/manga/$directory ]]; then
    if [[ -e /opt/manga/$directory ]]; then mv "/opt/manga/$directory" "/opt/manga/${directory}.image"; fi
    ln -s "/workspace/manga/$directory" "/opt/manga/$directory"
  fi
done
# Link the editable settings file without replacing workflow definitions.
if [[ ! -L /opt/manga/config/builder.json ]]; then
  mv /opt/manga/config/builder.json /opt/manga/config/builder.image.json
  ln -s /workspace/manga/config/builder.json /opt/manga/config/builder.json
fi
pids=()
stop_all() { for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done; wait || true; }
trap stop_all EXIT INT TERM
if [[ ${PLANNER_ENGINE:-external} == llama ]]; then
  : "${LLM_MODEL:?Set LLM_MODEL to a GGUF file on /workspace}"
  llama-server -m "$LLM_MODEL" --host 127.0.0.1 --port 8080 --ctx-size "${LLM_CONTEXT:-8192}" --threads "${LLM_THREADS:-8}" -ngl 0 > /workspace/manga/logs/planner.log 2>&1 &
  pids+=("$!")
fi
python /opt/ComfyUI/main.py --listen 0.0.0.0 --port 8188 --extra-model-paths-config /opt/manga/docker/extra_model_paths.yaml --input-directory /workspace/manga/comfy-input --output-directory /workspace/manga/comfy-output > /workspace/manga/logs/comfy.log 2>&1 &
pids+=("$!")
# Server health before exposing a usable build button.
python - <<'PY'
import time, urllib.request
for _ in range(180):
    try:
        urllib.request.urlopen('http://127.0.0.1:8188/system_stats', timeout=3)
        break
    except Exception:
        time.sleep(2)
else:
    raise SystemExit('ComfyUI did not start. See /workspace/manga/logs/comfy.log')
PY
node server/index.mjs > /workspace/manga/logs/studio.log 2>&1 &
pids+=("$!")
wait -n "${pids[@]}"
