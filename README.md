# AI RP Companion

Local, open-source roleplay with an AI character. Pick a story, play the second character, and the AI plays its hero, describes actions, and sends generated scene photos with a consistent face at key moments. No accounts, no subscriptions, nothing leaves your machine.

- 14 bundled anime-style stories (isekai, cyberpunk, dark fantasy, xianxia, office romcom, horror…) and ready-made portraits, in **English, Ukrainian and Russian**
- A character library with genre filters, a chat list like a messenger, and a full-screen gallery per character
- Free play: a card only sets up the background, the opening situation and the character; the AI improvises the rest
- Edit any story from its page, or rewrite the setup of a single chat without touching the card
- One app language (Settings): bundled texts are translated, new dialogue is written in it, past chats stay as they were
- Streaming chat: `*actions*` in italics, speech as plain text; regenerate, edit, delete-from-here; scrolling up is never interrupted
- Scene photos via ComfyUI + IP-Adapter (same face every time), in different shots and sizes; the AI decides when to send one
- Picture editor: the full prompt, the negative prompt and the image model can be changed before regenerating
- "Improve with AI" polishes your message before you send it
- Music that follows the mood of the scene: generated in the browser, or your own files in [`music/`](music/README.md)
- Transparent memory: an editable story summary and key facts
- Import of **Character Card V2** (`.json` or `.png` from SillyTavern, Chub…)
- Several saves per story, mobile-friendly UI

## Quick start

### Windows, one click (no Docker)

Install [uv](https://docs.astral.sh/uv/), [Node.js](https://nodejs.org/), [Ollama](https://ollama.com/) (`ollama pull mistral-nemo`) and ComfyUI (see [Development](#development)), then double-click **`runner.bat`**. It:

1. on first run, creates the backend venv and installs the frontend packages;
2. starts Ollama and ComfyUI unless they are already running;
3. starts the backend (`:8000`) and the UI (`:5173`), each in its own window;
4. opens <http://127.0.0.1:5173> once the UI answers.

Close the service windows to stop. ComfyUI is looked for in `..\ComfyUI` next to this repo. To change that or other defaults, create a git-ignored `runner.local.bat`:

```bat
set COMFYUI_DIR=D:\AI\ComfyUI
set COMFYUI_ARGS=--lowvram
```

### Docker

Requirements: Docker with the NVIDIA Container Toolkit, and an NVIDIA GPU (around 12 GB VRAM recommended, not yet measured).

```bash
cp .env.example .env    # optional
docker compose up -d --build
```

Open <http://127.0.0.1:8080>. On first start, the `models` service pulls the LLM and downloads the SDXL and IP-Adapter weights (≈ 20 GB). Follow it with `docker compose logs -f models`. The UI shows a banner until the models are ready.

### Models

| Part | Default | Change via |
| --- | --- | --- |
| LLM | `mistral-nemo` (12B, multilingual) via Ollama | `LLM_MODEL` in `.env`, or Settings in the UI |
| Anime | Illustrious XL v0.1 | `IMAGE_STYLES`, `CKPT_ANIME_URL` |
| Realistic | RealVisXL V4.0 | `IMAGE_STYLES`, `CKPT_REALISTIC_URL` |
| Face consistency | IP-Adapter Plus Face SDXL | `workflows/scene_ipadapter.json` |

Weights are not part of the repo. Check each model's license before use. Any OpenAI-compatible server works for text (llama.cpp server, KoboldCpp, OpenRouter): set `LLM_BASE_URL` and `LLM_API_KEY`.

## How it works

```
browser ──► web (nginx) ──► backend (FastAPI + SQLite)
                                   ├─► ollama   (chat, scene and mood checks, memory summaries, image tags, text polishing)
                                   └─► comfyui  (SDXL + IP-Adapter, one job at a time)
```

On each turn the backend:

1. Builds the prompt from the rules, the card, story direction, memory, style examples and recent history (examples are dropped first when context is tight).
2. Streams the reply over SSE, using stop strings plus post-processing so the model never writes the player's lines.
3. Asks the LLM for a short JSON verdict: did the scene change (new place, time skip, turning point), and which music mood fits now. A new mood crossfades the music.
4. Gives the model a `show_picture` tool and lets it decide whether the latest moment deserves a picture (a selfie, a new place, a new outfit, a key emotional beat). It is asked at most every 2 turns, and a long scene still gets a picture after 8 turns. Models without tool support fall back to "a new scene after 3 turns".
5. Every ~20 messages, folds older messages into the summary and the fact list.

Every picture is storyboarded first: the model picks a camera shot for the moment and writes the tags for exactly that moment. Each shot has its own size, and a shot picked in the chat (or suggested by `show_picture`) is respected.

| Shot | Size | Face reference |
| --- | --- | --- |
| `selfie` | 832×1216 | yes |
| `closeup` | 896×1152 | yes |
| `medium` (in the room) | 1216×832 | yes |
| `full` (full body) | 832×1216 | yes |
| `wide` | 1344×768 | yes |
| `place` (no people) | 1344×768 | no |

Scene pictures always get single-frame negatives (no comic panels, collages or grids).

The first image for a character is a portrait generated in the app. That portrait becomes the IP-Adapter reference, so every later scene keeps the same face. A `lora` in the card's `appearance` gets wired in automatically. You can drop your own ComfyUI workflows (API format) into `workflows/`. Placeholders: `{{POSITIVE}} {{NEGATIVE}} {{SEED}} {{CHECKPOINT}} {{WIDTH}} {{HEIGHT}} {{STEPS}} {{CFG}} {{SAMPLER}} {{SCHEDULER}} {{REFERENCE}}`.

## Writing a scenario

A scenario is a Character Card V2. Our extra fields live in `data.extensions.rp_companion`, so cards stay compatible with other apps. See [`scenarios/mira.json`](scenarios/mira.json).

| Field | Purpose |
| --- | --- |
| `age` | **Required, ≥ 18** |
| `content_rating` | `sfw` / `nsfw` |
| `tagline` | One-line pitch shown in the library |
| `player_role` | `default_name`, `summary` |
| `appearance` | `style` (`anime`/`realistic`), `tags`, optional `lora` |
| `translations.{uk,ru}` | Translated card fields and `player_role` |

Imported cards without `age` or `content_rating` ask for them in the UI.

Put a portrait next to the card as `<id>.webp` (or `.png`/`.jpg`) and it becomes the character's picture and face reference on first start. Cards you don't want to publish, such as fan fiction with characters from existing anime, go in `scenarios-local/`: it loads the same way and is git-ignored.

## Safety

These rules are built into the code and can't be switched off:

- **Adults only.** `age ≥ 18` is required, card text is scanned for signs of minors (EN/UK/RU), and every image prompt gets the adults-only negative tags from [`backend/app/safety_negative.txt`](backend/app/safety_negative.txt) (one tag per line, add more freely). The rest of a picture's negative prompt can be edited in the app; these tags are shown there but can't be removed.
- **No real people.** Reference photos are only generated inside the app (no uploads), and image prompts are filtered against `backend/app/celebrities.txt`.
- **NSFW is off by default.** Turning it on requires 18+ confirmation. While it's off, the story prompt stays SFW, NSFW negative tags are added, and with `WITH_NSFW_CLASSIFIER=true` flagged images are blurred.
- **Local only.** No telemetry. The UI binds to `127.0.0.1`. Set `BIND_ADDRESS=0.0.0.0` for LAN access; note there is no login.

## Development

```bash
# backend
cd backend
uv venv && uv pip install -r requirements-dev.txt
.venv/Scripts/python -m pytest          # or .venv/bin/python on Linux/macOS
# full playthrough on the real Ollama + ComfyUI (several minutes; your saves are not touched)
RPC_LIVE=1 .venv/Scripts/python -m pytest tests/test_live.py -s
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000

# frontend (proxies /api to :8000)
cd frontend && npm install && npm run dev
```

ComfyUI without Docker (download the weights into `ComfyUI/models/{checkpoints,ipadapter,clip_vision}` with the same file names as `scripts/download-models.sh`):

```bash
git clone https://github.com/comfyanonymous/ComfyUI && cd ComfyUI
git clone https://github.com/cubiq/ComfyUI_IPAdapter_plus custom_nodes/ComfyUI_IPAdapter_plus
uv venv --python 3.12 && uv pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
uv pip install -r requirements.txt
.venv/Scripts/python main.py --port 8188 --lowvram   # --lowvram for 8 GB GPUs
```

The backend defaults to Ollama at `localhost:11434` and ComfyUI at `localhost:8188`. Override them with `RPC_*` env vars (see `backend/app/config.py`). Tests use a fake LLM and a fake ComfyUI, so no GPU is needed.

## License

MIT
