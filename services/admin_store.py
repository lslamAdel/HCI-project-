"""Local persistence for the admin-managed game configuration."""
import json
import os
import tempfile
import threading
from copy import deepcopy
from pathlib import Path

CONFIG_FILE = Path(__file__).resolve().parent.parent / "data" / "admin_config.json"
_LOCK = threading.RLock()

DEFAULT_CONFIG = {
    "players": [
        {"id": "farah", "name": "Farah", "bt_address": "00:00:00:00:00:01", "tone": "yellow"},
        {"id": "omar", "name": "Omar", "bt_address": "00:00:00:00:00:02", "tone": "blue"},
        {"id": "mostafa", "name": "Mostafa", "bt_address": "00:00:00:00:00:03", "tone": "green"},
        {"id": "raneen", "name": "Raneen", "bt_address": "00:00:00:00:00:04", "tone": "pink"},
        {"id": "shahd", "name": "Shahd", "bt_address": "00:00:00:00:00:05", "tone": "purple"},
        {"id": "islam", "name": "Islam", "bt_address": "00:00:00:00:00:06", "tone": "coral"},
    ],
    "words": {
        "casual": [
            "Apple", "Sun", "House", "Fish", "Tree", "Car", "Star", "Flower",
            "Moon", "Boat", "Cloud", "Heart", "Ice Cream", "Balloon", "Umbrella", "Cat",
        ],
        "professional": [
            "Lighthouse", "Telescope", "Helicopter", "Snowman", "Rainbow", "Submarine",
            "Binoculars", "Piano", "Maze", "Rocket", "Cactus", "Anchor",
            "Castle", "Volcano", "Camera", "Bicycle",
        ],
    },
    "game": {
        "difficulties": {
            "casual": {
                "name": "Casual",
                "seconds": 60,
                "description": "Simple words and familiar objects.",
            },
            "professional": {
                "name": "Professional",
                "seconds": 45,
                "description": "More detailed words and drawing options.",
            },
        },
        "round_options": [4, 6, 8, 10],
    },
}


def load_config():
    with _LOCK:
        if not CONFIG_FILE.exists():
            return deepcopy(DEFAULT_CONFIG)
        try:
            config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Could not read admin configuration: {exc}") from exc
        if (
            not isinstance(config, dict)
            or not isinstance(config.get("players"), list)
            or not isinstance(config.get("words"), dict)
            or not isinstance(config.get("game"), dict)
        ):
            raise RuntimeError("Admin configuration has an invalid structure.")
        return config


def save_config(config):
    with _LOCK:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=CONFIG_FILE.parent,
                prefix="admin_config_",
                suffix=".tmp",
                delete=False,
            ) as temp_file:
                temp_path = Path(temp_file.name)
                json.dump(config, temp_file, indent=2, ensure_ascii=False)
                temp_file.write("\n")
            os.replace(temp_path, CONFIG_FILE)
        except OSError as exc:
            if temp_path and temp_path.exists():
                temp_path.unlink()
            raise RuntimeError(f"Could not save admin configuration: {exc}") from exc


def get_players():
    return load_config()["players"]


def get_words():
    return load_config()["words"]


def get_game_settings():
    return load_config()["game"]
