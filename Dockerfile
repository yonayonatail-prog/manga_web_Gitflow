# CPU llama.cpp planning avoids retaining a 27B planner on the diffusion GPU.
# Override LLAMA_REF with a tested commit when publishing your own image.
FROM ubuntu:22.04 AS llama
ARG LLAMA_REF=master
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends git cmake build-essential ca-certificates && rm -rf /var/lib/apt/lists/*
RUN git clone https://github.com/ggml-org/llama.cpp.git /opt/llama.cpp && cd /opt/llama.cpp && git checkout "$LLAMA_REF"
RUN cmake -S /opt/llama.cpp -B /opt/llama.cpp/build -DGGML_CUDA=OFF -DGGML_NATIVE=OFF -DBUILD_SHARED_LIBS=OFF -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_SERVER=ON && cmake --build /opt/llama.cpp/build --target llama-server -j 4

FROM pytorch/pytorch:2.7.1-cuda12.8-cudnn9-runtime
ARG COMFY_REF=v0.30.1
ARG NODE_VERSION=24.15.0
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=4173 PYTHON=/opt/conda/bin/python
RUN apt-get update && apt-get install -y --no-install-recommends git curl ca-certificates libgl1 libglib2.0-0 libgomp1 xz-utils && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" -o /tmp/node.tar.xz && tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 && rm /tmp/node.tar.xz
RUN git clone --branch "$COMFY_REF" --depth 1 https://github.com/Comfy-Org/ComfyUI.git /opt/ComfyUI && python -m pip install --no-cache-dir -r /opt/ComfyUI/requirements.txt
# AnyLine includes MangaLine/ControlAux; model weights are loaded on first use.
RUN git clone --depth 1 https://github.com/Fannovel16/comfyui_controlnet_aux.git /opt/ComfyUI/custom_nodes/comfyui_controlnet_aux && python -m pip install --no-cache-dir -r /opt/ComfyUI/custom_nodes/comfyui_controlnet_aux/requirements.txt
COPY --from=llama /opt/llama.cpp/build/bin/llama-server /usr/local/bin/llama-server
WORKDIR /opt/manga
COPY . /opt/manga
RUN python -m pip install --no-cache-dir -r requirements.txt && cp -r comfy_nodes/manga_pack /opt/ComfyUI/custom_nodes/manga_pack && chmod +x docker/start.sh
EXPOSE 4173 8188 8080
VOLUME ["/workspace"]
HEALTHCHECK --interval=30s --start-period=120s --timeout=5s CMD curl -fsS http://127.0.0.1:4173/api/state >/dev/null || exit 1
ENTRYPOINT ["/opt/manga/docker/start.sh"]
