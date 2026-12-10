from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Config(BaseSettings):
    """Static configuration from environment (prefix RPC_). Runtime-editable options live in the settings table."""

    model_config = SettingsConfigDict(env_prefix="RPC_", env_file=".env", extra="ignore")

    data_dir: Path = REPO_ROOT / "data"
    scenarios_dir: Path = REPO_ROOT / "scenarios"
    # Personal cards that must not be published (e.g. fan fiction with canon characters). Git-ignored.
    local_scenarios_dir: Path = REPO_ROOT / "scenarios-local"
    # Optional user music: music/<mood>/*.mp3|ogg|... replaces the built-in generated track for that mood.
    music_dir: Path = REPO_ROOT / "music"
    workflows_dir: Path = REPO_ROOT / "workflows"

    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "mistral-nemo"
    # Native Ollama URL, used only to unload the model from VRAM before image generation. Empty = disabled.
    ollama_url: str = "http://localhost:11434"
    context_tokens: int = 8192
    max_reply_tokens: int = 400
    # Sent as `reasoning_effort` to switch off hidden thinking. Set empty for servers that reject the field.
    llm_reasoning_effort: str = "none"

    comfyui_url: str = "http://localhost:8188"
    checkpoint_realistic: str = "RealVisXL_V4.0.safetensors"
    checkpoint_anime: str = "Illustrious-XL-v0.1.safetensors"
    image_timeout_s: int = 600
    # Blur NSFW images when NSFW mode is off. Needs `pip install -r requirements-nsfw.txt` (transformers + torch).
    nsfw_classifier: bool = False
    nsfw_classifier_model: str = "Falconsai/nsfw_image_detection"

    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    @property
    def db_path(self) -> Path:
        return self.data_dir / "rp_companion.db"

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"


config = Config()
