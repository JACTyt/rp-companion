#!/bin/sh
# One-shot model setup, run by the `models` service in docker-compose.
# Weights are never stored in the repo: check each model's license before use.
set -eu

OLLAMA_URL="${OLLAMA_URL:-http://ollama:11434}"
LLM_MODEL="${LLM_MODEL:-mistral-nemo}"
MODELS_DIR="${MODELS_DIR:-/models}"
IMAGE_STYLES="${IMAGE_STYLES:-anime realistic}"

CKPT_ANIME_URL="${CKPT_ANIME_URL:-https://huggingface.co/OnomaAIResearch/Illustrious-xl-early-release-v0/resolve/main/Illustrious-XL-v0.1.safetensors}"
CKPT_ANIME_FILE="${CKPT_ANIME_FILE:-Illustrious-XL-v0.1.safetensors}"
CKPT_REALISTIC_URL="${CKPT_REALISTIC_URL:-https://huggingface.co/SG161222/RealVisXL_V4.0/resolve/main/RealVisXL_V4.0.safetensors}"
CKPT_REALISTIC_FILE="${CKPT_REALISTIC_FILE:-RealVisXL_V4.0.safetensors}"
IPADAPTER_URL="https://huggingface.co/h94/IP-Adapter/resolve/main/sdxl_models/ip-adapter-plus-face_sdxl_vit-h.safetensors"
CLIP_VISION_URL="https://huggingface.co/h94/IP-Adapter/resolve/main/models/image_encoder/model.safetensors"

fetch() { # url dest
  if [ -s "$2" ]; then echo "ok: $(basename "$2") already present"; return; fi
  mkdir -p "$(dirname "$2")"
  echo "downloading $(basename "$2")"
  curl -fL --retry 5 --retry-delay 5 -C - -o "$2.part" "$1"
  mv "$2.part" "$2"
}

if [ -n "$LLM_MODEL" ] && [ "${SKIP_LLM_PULL:-false}" != "true" ]; then
  echo "Waiting for Ollama at $OLLAMA_URL"
  until curl -fs "$OLLAMA_URL/api/version" >/dev/null; do sleep 2; done
  echo "pulling LLM $LLM_MODEL (this can take a while)"
  curl -fs -X POST "$OLLAMA_URL/api/pull" -H 'Content-Type: application/json' \
    -d "{\"model\": \"$LLM_MODEL\", \"stream\": false}" --max-time 7200 >/dev/null
  echo "ok: LLM ready"
fi

for style in $IMAGE_STYLES; do
  case "$style" in
    anime) fetch "$CKPT_ANIME_URL" "$MODELS_DIR/checkpoints/$CKPT_ANIME_FILE" ;;
    realistic) fetch "$CKPT_REALISTIC_URL" "$MODELS_DIR/checkpoints/$CKPT_REALISTIC_FILE" ;;
    *) echo "unknown style: $style" ;;
  esac
done
fetch "$IPADAPTER_URL" "$MODELS_DIR/ipadapter/ip-adapter-plus-face_sdxl_vit-h.safetensors"
fetch "$CLIP_VISION_URL" "$MODELS_DIR/clip_vision/CLIP-ViT-H-14-laion2B-s32B-b79K.safetensors"
echo "All models ready."
