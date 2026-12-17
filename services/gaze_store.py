"""Saves gaze data for the heatmap and the experiments.

  * data/gaze_calibration.json  - each player's calibration (eye ratios -> screen)
  * data/gaze.db (SQLite)       - every gaze sample: who, which page, where, which zone
                                 + the layout of each page (zone rectangles) for the heatmap
"""
import json
import sqlite3
import threading
import time
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
CALIBRATION_FILE = DATA / "gaze_calibration.json"
DB_FILE = DATA / "gaze.db"
_lock = threading.Lock()

# Used until a player calibrates. Rough guesses for a laptop webcam;
# calibration replaces them with the player's own range.
DEFAULT_MAPPING = {"h_left": 0.62, "h_right": 0.38, "v_top": 0.42, "v_bottom": 0.62}
TARGET_MARGIN = 0.1   # calibration dots sit 10% in from each screen edge


# ---------------- calibration ----------------
def load_calibrations():
    if CALIBRATION_FILE.exists():
        return json.loads(CALIBRATION_FILE.read_text(encoding="utf-8"))
    return {}


def get_mapping(player):
    """(mapping, calibrated?) for a player."""
    cal = load_calibrations().get(player or "")
    return (cal["mapping"], True) if cal else (DEFAULT_MAPPING, False)


def save_calibration(player, points):
    """points = {"center": [h, v], "tl": [...], "tr": [...], "br": [...], "bl": [...]}"""
    def avg(*keys, i):
        vals = [points[k][i] for k in keys if points.get(k)]
        return sum(vals) / len(vals)

    mapping = {
        "h_left": avg("tl", "bl", i=0),
        "h_right": avg("tr", "br", i=0),
        "v_top": avg("tl", "tr", i=1),
        "v_bottom": avg("bl", "br", i=1),
    }
    # The eyes must actually have moved between the dots, otherwise the mapping is useless.
    if abs(mapping["h_left"] - mapping["h_right"]) < 0.02 or abs(mapping["v_top"] - mapping["v_bottom"]) < 0.01:
        raise ValueError("Your eyes barely moved between the dots. Try again, following each dot with your eyes.")

    with _lock:
        data = load_calibrations()
        data[player] = {"mapping": mapping, "points": points, "saved": time.time()}
        DATA.mkdir(exist_ok=True)
        CALIBRATION_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return mapping


# ---------------- samples (SQLite) ----------------
def _db():
    DATA.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_FILE)
    con.execute("""CREATE TABLE IF NOT EXISTS gaze_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        visit TEXT, player TEXT, page TEXT, condition TEXT,
        x REAL, y REAL, zone TEXT, t REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS gaze_layouts (
        page TEXT PRIMARY KEY, layout TEXT, width INTEGER, height INTEGER, updated REAL)""")
    return con


def add_samples(visit, player, page, condition, samples, layout=None, size=None):
    """samples = [[x, y, zone, t], ...]   x, y are 0-1 fractions of the window."""
    rows = [(visit, player, page, condition, float(x), float(y), str(zone or ""), float(t))
            for x, y, zone, t in samples]
    with _lock:
        con = _db()
        with con:
            con.executemany(
                "INSERT INTO gaze_samples (visit, player, page, condition, x, y, zone, t) VALUES (?,?,?,?,?,?,?,?)",
                rows)
            if layout is not None:
                w, h = size or (0, 0)
                con.execute("INSERT OR REPLACE INTO gaze_layouts VALUES (?,?,?,?,?)",
                            (page, json.dumps(layout), int(w), int(h), time.time()))
        con.close()
    return len(rows)


SAMPLE_SECONDS = 0.1   # the browser records one sample every 100 ms


def heatmap(page, player=None):
    with _lock:
        con = _db()
        where, args = "page = ?", [page]
        if player:
            where += " AND player = ?"
            args.append(player)
        points = con.execute(f"SELECT x, y FROM gaze_samples WHERE {where}", args).fetchall()
        zones = con.execute(
            f"SELECT zone, COUNT(*) FROM gaze_samples WHERE {where} GROUP BY zone ORDER BY COUNT(*) DESC",
            args).fetchall()
        layout_row = con.execute("SELECT layout, width, height FROM gaze_layouts WHERE page = ?", [page]).fetchone()
        con.close()
    total = sum(n for _, n in zones) or 1
    return {
        "points": points,
        "zones": [{"zone": z or "outside", "seconds": round(n * SAMPLE_SECONDS, 1),
                   "percent": round(100 * n / total, 1)} for z, n in zones],
        "layout": json.loads(layout_row[0]) if layout_row else [],
        "size": [layout_row[1], layout_row[2]] if layout_row else [1440, 900],
    }


def filters():
    with _lock:
        con = _db()
        pages = [r[0] for r in con.execute("SELECT DISTINCT page FROM gaze_samples ORDER BY page")]
        people = [r[0] for r in con.execute("SELECT DISTINCT player FROM gaze_samples ORDER BY player")]
        con.close()
    return pages, people


def export_rows():
    """One row per visit and zone: seconds spent looking at it (for the experiments / ANOVA)."""
    with _lock:
        con = _db()
        rows = con.execute("""
            SELECT visit, player, page, condition, zone, COUNT(*) * ?, MIN(t), MAX(t)
            FROM gaze_samples GROUP BY visit, player, page, condition, zone
            ORDER BY MIN(t)""", [SAMPLE_SECONDS]).fetchall()
        con.close()
    return rows


def clear():
    with _lock:
        con = _db()
        with con:
            con.execute("DELETE FROM gaze_samples")
            con.execute("DELETE FROM gaze_layouts")
        con.close()
