"""Persistent history and statistics for completed games."""
import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path


STATS_FILE = Path(__file__).resolve().parent.parent / "data" / "player_stats.json"
_LOCK = threading.RLock()


def _load_games():
    if not STATS_FILE.exists():
        return []
    try:
        data = json.loads(STATS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read player statistics: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("games"), list):
        raise RuntimeError("Player statistics have an invalid structure.")
    return data["games"]


def _save_games(games):
    STATS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=STATS_FILE.parent,
            prefix="player_stats_",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            temp_path = Path(temp_file.name)
            json.dump({"games": games}, temp_file, indent=2, ensure_ascii=False)
            temp_file.write("\n")
        os.replace(temp_path, STATS_FILE)
    except OSError as exc:
        if temp_path and temp_path.exists():
            temp_path.unlink()
        raise RuntimeError(f"Could not save player statistics: {exc}") from exc


def record_game(game):
    """Save a completed match once, even if its results page is refreshed."""
    game_id = game.get("id")
    if not game_id:
        raise ValueError("A completed game must have an ID.")

    participants = [
        {
            "id": game.get("player1_id"),
            "name": game["player1"],
            "score": game["scores"].get(game["player1"], 0),
        },
        {
            "id": game.get("player2_id"),
            "name": game["player2"],
            "score": game["scores"].get(game["player2"], 0),
        },
    ]
    record = {
        "id": game_id,
        "played_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rounds": game["rounds"],
        "difficulty": game["difficulty"],
        "participants": participants,
    }

    with _LOCK:
        games = _load_games()
        if any(saved.get("id") == game_id for saved in games):
            return
        games.append(record)
        _save_games(games)


def get_player_stats(player_id):
    """Return totals and newest-first match history for a registered player."""
    with _LOCK:
        games = _load_games()

    history = []
    for game in reversed(games):
        participants = game.get("participants", [])
        own = next((p for p in participants if p.get("id") == player_id), None)
        if not own:
            continue
        opponent = next((p for p in participants if p is not own), {})
        if own.get("score", 0) > opponent.get("score", 0):
            outcome = "win"
        elif own.get("score", 0) < opponent.get("score", 0):
            outcome = "loss"
        else:
            outcome = "draw"
        history.append({
            "opponent": opponent.get("name", "Unknown player"),
            "score": own.get("score", 0),
            "opponent_score": opponent.get("score", 0),
            "outcome": outcome,
            "played_at": game.get("played_at", ""),
            "rounds": game.get("rounds", 0),
            "difficulty": game.get("difficulty", ""),
        })

    return {
        "games_played": len(history),
        "wins": sum(game["outcome"] == "win" for game in history),
        "losses": sum(game["outcome"] == "loss" for game in history),
        "draws": sum(game["outcome"] == "draw" for game in history),
        "history": history,
    }
