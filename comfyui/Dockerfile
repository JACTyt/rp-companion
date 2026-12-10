# ComfyUI with IP-Adapter Plus nodes. Weights live in the comfy-models volume (see scripts/download-models.sh).
FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ARG COMFYUI_REF=master
ARG IPADAPTER_REF=main
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu124

ENV DEBIAN_FRONTEND=noninteractive PIP_NO_CACHE_DIR=1 PYTHONUNBUFFERED=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-pip git libgl1 libglib2.0-0 \
 && apt-get clean && rm -rf /var/lib/apt/lists

RUN git clone https://github.com/comfyanonymous/ComfyUI /opt/ComfyUI \
 && git -C /opt/ComfyUI checkout "$COMFYUI_REF" \
 && git clone https://github.com/cubiq/ComfyUI_IPAdapter_plus /opt/ComfyUI/custom_nodes/ComfyUI_IPAdapter_plus \
 && git -C /opt/ComfyUI/custom_nodes/ComfyUI_IPAdapter_plus checkout "$IPADAPTER_REF"

RUN pip3 install torch torchvision torchaudio --index-url "$TORCH_INDEX" \
 && pip3 install -r /opt/ComfyUI/requirements.txt

WORKDIR /opt/ComfyUI
EXPOSE 8188
CMD ["python3", "main.py", "--listen", "0.0.0.0", "--port", "8188"]
