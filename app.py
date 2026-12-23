"""Skribble - couch co-op drawing & guessing game (website stage).
Run:  python app.py (or .venv\Scripts\python.exe app.py on Windows)   ->  http://127.0.0.1:5000
"""
import base64
import json
import os
import re
import secrets
import time
import uuid
import webbrowser
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    stream_with_context,
    url_for,
)
from bluetooth_scanner import scanner
from game_words import pick_words, answer_options
from markupsafe import Markup
import word_icons
import players
from services import admin_store
from services import player_stats
from services.gesture_service import gesture_service
from services import gaze_store
from services.face_service import face_service
from services.tool_service import tool_service
import csv
import io

app = Flask(__name__)
# {{ word_icon("Piano") }} in a template draws that word's line icon
app.jinja_env.globals["word_icon"] = lambda word: Markup(word_icons.svg(word))

ADMIN_PLAYER_ID = "mostafa"
ADMIN_PLAYER_NAME = "Mostafa"
SECRET_FILE = Path(__file__).parent / "data" / "session_secret.key"
GAZE_REPORT_FILE = Path(__file__).parent / "data" / "gaze_heatmap_report.html"


def load_secret_key():
    configured = os.environ.get("FLASK_SECRET_KEY")
    if configured:
        return configured
    SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with SECRET_FILE.open("x", encoding="utf-8") as secret_file:
            key = secrets.token_urlsafe(48)
            secret_file.write(key)
            return key
    except FileExistsError:
        key = SECRET_FILE.read_text(encoding="utf-8").strip()
        if not key:
            raise RuntimeError(f"Session secret file is empty: {SECRET_FILE}")
        return key


app.secret_key = load_secret_key()


def is_admin_session():
    return (
        session.get("admin") is True
        and session.get("player_id") == ADMIN_PLAYER_ID
        and session.get("auth_method") == "face"
    )


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_admin_session():
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def csrf_token():
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def protect_sensitive_posts():
    protected_paths = {"/api/face/enroll", "/api/face/forget"}
    if request.method == "POST" and (
        request.path.startswith("/admin/") or request.path in protected_paths
    ):
        expected = session.get("_csrf_token")
        supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
        if not expected or not secrets.compare_digest(expected, supplied):
            abort(400, description="Invalid or missing request token.")


@app.route("/")
def home():
    # Logged-in users see "Welcome, <name>" instead of the Log In button.
    return render_template(
        "home.html",
        username=session.get("username"),
        is_admin=is_admin_session(),
    )


# ---- Professional theme --------------------------------------------------------
# Every in-game page (word choosing -> drawing -> guessing -> results) uses the dark
# "ink" look when the game is on Professional. Game Setup switches live in setup.js.
GAME_PAGES = {"game", "draw", "guess", "game_over"}

@app.context_processor
def theme():
    g = session.get("game") or {}
    return {"pro_theme": request.endpoint in GAME_PAGES and g.get("difficulty") == "professional"}


# ---- Placeholders: replaced page-by-page as designs arrive -----------------
def _soon(title):
    return render_template("coming_soon.html", title=title)

# ---- Bluetooth sign-in -----------------------------------------------------
# Players are hardcoded in players.py. A player signs in when their phone is nearby.
SHOW_BT_SIMULATOR = True   # "pretend a phone is nearby" panel on the login page (testing only)

def safe_next(url):
    """Only allow redirects to our own pages (e.g. ?next=/setup)."""
    return url if url.startswith("/") and not url.startswith("//") else ""

def nearby_players():
    nearby = scanner.nearby()
    return [p for p in players.all_players() if players.normalize(p["bt_address"]) in nearby]

@app.route("/login")
def login():
    next_url = safe_next(request.args.get("next", ""))
    if session.get("username"):
        return redirect(next_url or url_for("home"))
    scanner.start()
    return render_template(
        "login.html",
        next=next_url,
        players=players.all_players(),
        show_simulator=SHOW_BT_SIMULATOR and app.debug,
    )

@app.route("/login/bluetooth", methods=["POST"])
def login_bluetooth():
    next_url = safe_next(request.form.get("next", ""))
    player = players.by_id(request.form.get("player_id", ""))
    # Double-check on the server: the phone must really be nearby right now.
    if not player or player not in nearby_players():
        flash("We lost your phone's signal. Bring it closer and try again.")
        return redirect(url_for("login", next=next_url) if next_url else url_for("login"))
    session.clear()
    session["username"] = player["name"]
    session["player_id"] = player["id"]
    session["auth_method"] = "bluetooth"
    session["admin"] = False
    flash(f"Welcome back, {player['name']}! Signed in with your phone.")
    return redirect(next_url or url_for("home"))

# ---- Face ID (Lab 6) ---------------------------------------------------------
# The camera loop recognises faces in its own thread. The browser only ASKS to sign in;
# this server checks who the camera sees right now, so nobody can pretend to be someone else.
@app.route("/login/face", methods=["POST"])
def login_face():
    next_url = safe_next(request.form.get("next", ""))
    face_state = face_service.snapshot()
    name = face_state.get("identity")
    player = players.by_name(name) if name else None
    if not (
        face_state.get("available")
        and face_state.get("ready")
        and face_state.get("face")
        and player
    ):
        flash("We couldn't recognise your face. Look at the camera and try again.")
        return redirect(url_for("login", next=next_url) if next_url else url_for("login"))
    session.clear()
    session["username"] = player["name"]
    session["player_id"] = player["id"]
    session["auth_method"] = "face"
    session["admin"] = player["id"] == ADMIN_PLAYER_ID
    flash(f"Welcome back, {player['name']}! Signed in with your face.")
    return redirect(next_url or url_for("home"))


@app.route("/admin/login")
def admin_login():
    if is_admin_session():
        return redirect(url_for("admin_dashboard"))
    return render_template("admin/login.html")


@app.route("/admin/login/face", methods=["POST"])
def admin_login_face():
    state = face_service.snapshot()
    player = players.by_id(ADMIN_PLAYER_ID)
    if not (
        state.get("available")
        and state.get("ready")
        and state.get("face")
        and state.get("identity") == ADMIN_PLAYER_NAME
        and player
        and player["name"] == ADMIN_PLAYER_NAME
    ):
        flash("Face ID did not verify Mostafa. Sign in as Mostafa and enroll your face first.")
        return redirect(url_for("admin_login"))
    session.clear()
    session["username"] = player["name"]
    session["player_id"] = player["id"]
    session["auth_method"] = "face"
    session["admin"] = True
    flash("Face ID verified. Admin access granted.")
    return redirect(url_for("admin_dashboard"))


@app.context_processor
def admin_context():
    return {"is_admin": is_admin_session(), "username": session.get("username")}

@app.route("/face/enroll")
def face_enroll():
    """Page where a signed-in player saves their face (Face ID needs this once)."""
    if not session.get("username"):
        flash("Sign in first (phone), then save your face for next time.")
        return redirect(url_for("login", next=url_for("face_enroll")))
    return render_template("face_enroll.html", player=session["username"],
                           next=safe_next(request.args.get("next", "")) or url_for("home"))

@app.route("/api/face/enroll", methods=["POST"])
def face_enroll_start():
    player = session.get("username")      # you can only save YOUR OWN face
    if not player:
        return jsonify({"error": "Sign in first."}), 401
    if not face_service.start_enroll(player):
        return jsonify({"error": "Already saving a face. Wait a moment."}), 409
    return jsonify({"ok": True})

@app.route("/api/face/forget", methods=["POST"])
def face_forget():
    player = session.get("username")
    if not player:
        return jsonify({"error": "Sign in first."}), 401
    return jsonify({"removed": face_service.forget(player)})

@app.route("/api/bluetooth/nearby")
def api_nearby():
    """Polled by the login and setup pages every few seconds."""
    scanner.start()
    near = {p["id"] for p in nearby_players()}
    return jsonify({
        "status": scanner.status,
        "error": scanner.error,
        "players": [{"id": p["id"], "name": p["name"], "tone": p["tone"], "nearby": p["id"] in near}
                    for p in players.all_players()],
        "simulated": [p["id"] for p in players.all_players()
                      if players.normalize(p["bt_address"]) in scanner.simulated],
    })

@app.route("/dev/bluetooth/simulate", methods=["POST"])
def dev_simulate():
    """Testing without phones: toggle 'this phone is nearby'. Only works in debug mode."""
    if not (SHOW_BT_SIMULATOR and app.debug):
        abort(404)
    player = players.by_id((request.get_json(silent=True) or {}).get("player_id", ""))
    if not player:
        abort(400)
    scanner.toggle_simulated(player["bt_address"])
    return jsonify({"ok": True})

@app.route("/api/gestures/start", methods=["POST"])
def start_gesture_control():
    try:
        return jsonify(gesture_service.start())
    except (FileNotFoundError, ImportError, RuntimeError, ValueError) as exc:
        return jsonify({"running": False, "error": str(exc)}), 503

@app.route("/api/gestures/state")
def gesture_control_state():
    if request.args.get("tools"):      # the drawing page also wants pen/pencil/eraser detection
        tool_service.want()
    return jsonify(gesture_service.snapshot())

@app.route("/api/gestures/stop", methods=["POST"])
def stop_gesture_control():
    return jsonify(gesture_service.stop())

@app.route("/api/gestures/video")
def gesture_control_video():
    return Response(
        stream_with_context(gesture_service.video_stream()),
        mimetype="multipart/x-mixed-replace; boundary=frame",
    )

# ---- Gaze tracking (Phase IV) -----------------------------------------------
# The camera loop (gesture_service) also runs GazeTracking; the browser reads the
# eye position from /api/gestures/state. Here: calibration, recording, heatmap.
NO_GAZE_RECORDING = {"calibrate", "heatmap", "static", "face_enroll"}

def active_player():
    """Whose eyes are we tracking? The drawer while drawing, the guesser while guessing."""
    g = session.get("game") or {}
    if g and request.endpoint in ("game", "draw"):
        return roles(g)[0]
    if g and request.endpoint == "guess":
        return roles(g)[1]
    return session.get("username") or "guest"

@app.context_processor
def gaze_context():
    if request.endpoint is None:
        return {}
    player = active_player()
    mapping, calibrated = gaze_store.get_mapping(player)
    g = session.get("game") or {}
    return {"gaze_config": {
        "page": request.endpoint,
        "player": player,
        "condition": g.get("difficulty", ""),
        "mapping": mapping,
        "calibrated": calibrated,
        "record": request.endpoint not in NO_GAZE_RECORDING,
        "margin": gaze_store.TARGET_MARGIN,
        # areas this player stared at a lot last time(s) -> shown bigger / clearer now
        "hot_zones": gaze_store.hot_zones(player, request.endpoint),
        "debug": app.debug,
    }}

# {% if gaze_calibrated("Farah") %} in templates
app.jinja_env.globals["gaze_calibrated"] = lambda name: gaze_store.get_mapping(name)[1]

@app.route("/gaze/calibrate")
def calibrate():
    player = request.args.get("player") or session.get("username") or "guest"
    return render_template("calibrate.html", cal_player=player,
                           next=safe_next(request.args.get("next", "")) or url_for("home"))

@app.route("/api/gaze/calibration", methods=["POST"])
def save_gaze_calibration():
    data = request.get_json(silent=True) or {}
    player, points = data.get("player"), data.get("points") or {}
    if not player or not all(k in points for k in ("tl", "tr", "br", "bl")):
        return jsonify({"error": "Calibration needs all four corners."}), 400
    try:
        mapping = gaze_store.save_calibration(player, points)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "mapping": mapping})

@app.route("/api/gaze/samples", methods=["POST"])
def gaze_samples():
    data = request.get_json(silent=True, force=True) or {}
    samples = data.get("samples") or []
    if not samples:
        return jsonify({"saved": 0})
    saved = gaze_store.add_samples(
        visit=str(data.get("visit", ""))[:40], player=str(data.get("player", "guest"))[:40],
        page=str(data.get("page", ""))[:40], condition=str(data.get("condition", ""))[:20],
        samples=samples[:2000], layout=data.get("layout"), size=data.get("size"))
    return jsonify({"saved": saved})

@app.route("/heatmap")
def heatmap():
    pages, people = gaze_store.filters()
    return render_template("heatmap.html", pages=pages, people=people)


def write_offline_gaze_report():
    pages, people = gaze_store.filters()
    report_data = {}
    for page in pages:
        report_data[page] = {"": gaze_store.heatmap(page)}
        for person in people:
            if not person:
                continue
            data = gaze_store.heatmap(page, person)
            data["hot"] = [zone["zone"] for zone in gaze_store.hot_zones(person, page)]
            report_data[page][person] = data

    GAZE_REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with app.test_request_context("/"):
        report_html = render_template(
            "heatmap_offline.html",
            pages=pages,
            people=people,
            report_data=report_data,
        )
    GAZE_REPORT_FILE.write_text(report_html, encoding="utf-8")
    return GAZE_REPORT_FILE


@app.route("/api/gaze/heatmap")
def gaze_heatmap_data():
    page, player = request.args.get("page", ""), request.args.get("player") or None
    data = gaze_store.heatmap(page, player)
    # which areas will be emphasised for this player next time (attention memory)
    data["hot"] = [z["zone"] for z in gaze_store.hot_zones(player, page)] if player else []
    return jsonify(data)

@app.route("/api/gaze/export.csv")
def gaze_export():
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["visit", "player", "page", "condition", "zone", "seconds_looking", "start", "end"])
    writer.writerows(gaze_store.export_rows())
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=gaze_experiment.csv"})

@app.route("/api/gaze/clear", methods=["POST"])
def gaze_clear():
    gaze_store.clear()
    flash("Gaze data cleared.")
    return redirect(url_for("heatmap"))
@app.route("/how-to-play")
def how_to_play():
    return render_template("how_to_play.html")

# ---- Game Setup -----------------------------------------------------------
def game_settings():
    return admin_store.get_game_settings()

# Each player's last setup, so the page can remember it ("context").
PREFS_FILE = Path(__file__).parent / "data" / "player_prefs.json"

def load_prefs():
    if PREFS_FILE.exists():
        return json.loads(PREFS_FILE.read_text(encoding="utf-8"))
    return {}

def save_prefs(prefs):
    PREFS_FILE.parent.mkdir(exist_ok=True)
    PREFS_FILE.write_text(json.dumps(prefs, indent=2), encoding="utf-8")

@app.route("/setup", methods=["GET", "POST"])
def setup():
    player1 = session.get("username")
    if not player1:
        flash("Log in first to set up a game.")
        return redirect(url_for("login", next=url_for("setup")))

    scanner.start()
    current_settings = game_settings()
    difficulties = current_settings["difficulties"]
    round_options = current_settings["round_options"]
    others = [p["name"] for p in players.all_players() if p["name"] != player1]
    prefs = load_prefs()

    if request.method == "POST":
        difficulty = request.form.get("difficulty")
        rounds = request.form.get("rounds", type=int)
        player2 = request.form.get("player2", "").strip()
        if (difficulty not in difficulties or rounds not in round_options
                or player2 not in others + ["Guest"]):
            flash("Something was missing. Check your setup and try again.")
            return redirect(url_for("setup"))

        session["game"] = {
            "id": uuid.uuid4().hex,
            "player1": player1,
            "player1_id": session.get("player_id"),
            "player2": player2,
            "player2_id": (players.by_name(player2) or {}).get("id"),
            "difficulty": difficulty,
            "seconds": difficulties[difficulty]["seconds"],
            "rounds": rounds,
            "round": 1,
            "scores": {player1: 0, player2: 0},
        }
        # Context: remember this player's choices for next time.
        prefs[player1] = {"difficulty": difficulty, "rounds": rounds, "player2": player2}
        save_prefs(prefs)
        return redirect(url_for("game"))

    last = prefs.get(player1) or {}
    player2 = last.get("player2")
    if player2 not in others + ["Guest"]:
        player2 = None
    selected_difficulty = last.get("difficulty")
    if selected_difficulty not in difficulties:
        selected_difficulty = next(iter(difficulties))
    selected_rounds = last.get("rounds")
    if selected_rounds not in round_options:
        selected_rounds = round_options[0]
    return render_template(
        "setup.html",
        player1=player1,
        others=[p for p in players.all_players() if p["name"] != player1],
        difficulties=difficulties,
        player2=player2,
        difficulty=selected_difficulty,
        pro_theme=selected_difficulty == "professional",
        rounds=selected_rounds,
        round_options=round_options,
        remembered=bool(last),
    )

# ---- In-game screens --------------------------------------------------------
def roles(g):
    """Odd rounds: Player 1 draws. Even rounds: Player 2 draws."""
    if g["round"] % 2 == 1:
        return g["player1"], g["player2"]
    return g["player2"], g["player1"]

def game_context(g, you):
    """Values every in-game page needs for the shared header/footer."""
    difficulties = game_settings()["difficulties"]
    return {
        "game": g,
        "you": you,
        "you_score": g["scores"].get(you, 0),
        "difficulty_name": difficulties.get(g["difficulty"], {}).get("name", g["difficulty"]),
    }


def reset_removed_difficulty(g):
    if g.get("difficulty") in game_settings()["difficulties"]:
        return False
    session.pop("game", None)
    flash("That difficulty was removed by the admin. Please set up a new game.")
    return True


@app.route("/game")
def game():
    g = session.get("game")
    if not g:
        return redirect(url_for("setup"))
    if g.get("finished"):
        return redirect(url_for("game_over"))
    if reset_removed_difficulty(g):
        return redirect(url_for("setup"))
    # The server picks the 6 words once per round, so refreshing can't reroll them.
    if not g.get("choices"):
        g["choices"] = pick_words(g["difficulty"], exclude=g.get("used", []))
        session["game"] = g
    drawer, guesser = roles(g)
    return render_template("word.html", drawer=drawer, guesser=guesser,
                           choices=g["choices"], **game_context(g, drawer))

@app.route("/game/word", methods=["POST"])
def choose_word():
    g = session.get("game")
    if not g:
        return redirect(url_for("setup"))
    word = request.form.get("word", "")
    if word not in [c["word"] for c in g.get("choices") or []]:
        return redirect(url_for("game"))
    g["word"] = word
    g["drawing_done"] = False
    g.pop("draw_started", None)
    g.pop("extra_seconds", None)
    g.setdefault("used", []).append(word)
    g["choices"] = None              # next round gets fresh words
    session["game"] = g
    return redirect(url_for("draw"))

# Casual gets 6 colours; Professional gets 4 extra ("more drawing options")
CASUAL_COLORS = [("Ink", "#2a2840"), ("Coral", "#ef7f72"), ("Sky", "#6db3e8"),
                 ("Leaf", "#6bb89a"), ("Sun", "#f6c85f"), ("Grape", "#8460d6")]
PRO_EXTRA_COLORS = [("Slate", "#4a5878"), ("Lavender", "#b7a3e3"),
                    ("Sand", "#e8dcc4"), ("Stone", "#cfcfd4")]
DRAWINGS_DIR = Path(__file__).parent / "data" / "drawings"

def drawing_path(g):
    return DRAWINGS_DIR / f"{g['id']}_round{g['round']}.png"

@app.route("/game/draw")
def draw():
    g = session.get("game")
    if not g or not g.get("word"):
        return redirect(url_for("game"))
    if reset_removed_difficulty(g):
        return redirect(url_for("setup"))
    if g.get("drawing_done"):
        return redirect(url_for("guess"))

    # The clock starts when the canvas first opens; refreshing doesn't reset it.
    if not g.get("draw_started"):
        g["draw_started"] = time.time()
        session["game"] = g
    remaining = max(5, int(g["seconds"] + g.get("extra_seconds", 0) - (time.time() - g["draw_started"])))

    pro = g["difficulty"] == "professional"
    drawer, guesser = roles(g)
    return render_template(
        "draw.html",
        word=g["word"], guesser=guesser, remaining=remaining, pro=pro,
        colors=CASUAL_COLORS + (PRO_EXTRA_COLORS if pro else []),
        default_color=0 if pro else 5,
        **game_context(g, drawer),
    )

EXTRA_SECONDS = 15

@app.route("/api/game/extra-time", methods=["POST"])
def extra_time():
    """Adaptive interface: a drawer who looks upset can ask for a little more time (once per round)."""
    g = session.get("game")
    if not g or not g.get("draw_started") or g.get("drawing_done"):
        abort(400)
    if g.get("extra_seconds"):
        return jsonify({"added": 0})
    g["extra_seconds"] = EXTRA_SECONDS      # only this round; the next round starts normally
    session["game"] = g
    return jsonify({"added": EXTRA_SECONDS})

@app.route("/game/draw", methods=["POST"])
def submit_drawing():
    g = session.get("game")
    if not g or not g.get("word"):
        return redirect(url_for("setup"))
    data = request.form.get("drawing", "")
    prefix = "data:image/png;base64,"
    if not data.startswith(prefix) or len(data) > 10_000_000:
        flash("That drawing couldn't be sent. Try again.")
        return redirect(url_for("draw"))

    g.setdefault("id", uuid.uuid4().hex)
    DRAWINGS_DIR.mkdir(parents=True, exist_ok=True)
    drawing_path(g).write_bytes(base64.b64decode(data[len(prefix):]))

    g["drawing_done"] = True
    g.pop("draw_started", None)
    session["game"] = g
    drawer, guesser = roles(g)
    if request.form.get("reason") == "timeout":
        flash(f"Time's up! Your drawing was sent to {guesser}.")
    else:
        flash(f"Turn submitted! Pass the laptop to {guesser}.")
    return redirect(url_for("guess"))

@app.route("/game/drawing.png")
def drawing_image():
    """The current round's drawing (the Guessing page shows it)."""
    g = session.get("game")
    if not g or not g.get("drawing_done") or not drawing_path(g).exists():
        abort(404)
    return send_file(drawing_path(g), mimetype="image/png", max_age=0)

# ---- Guessing ---------------------------------------------------------------
GUESSER_POINTS = 20   # for guessing right
DRAWER_POINTS = 10    # for drawing something your friend could guess

@app.route("/game/guess")
def guess():
    g = session.get("game")
    if not g or not g.get("drawing_done"):
        return redirect(url_for("game"))
    if reset_removed_difficulty(g):
        return redirect(url_for("setup"))
    # 4 answers, picked once per round so refreshing doesn't change them
    if not g.get("options"):
        g["options"] = answer_options(g["difficulty"], g["word"])
        session["game"] = g
    drawer, guesser = roles(g)
    return render_template(
        "guess.html",
        drawer=drawer, guesser=guesser,
        options=g["options"],
        guess=g.get("guess"), guess_correct=g.get("guess_correct"), word=g["word"],
        last_round=g["round"] >= g["rounds"],
        **game_context(g, guesser),
    )

@app.route("/game/guess", methods=["POST"])
def submit_guess():
    g = session.get("game")
    if not g or not g.get("drawing_done") or not g.get("options"):
        abort(400)
    drawer, guesser = roles(g)

    if not g.get("guess"):                       # only the first guess counts
        answer = (request.get_json(silent=True) or {}).get("answer", "")
        if answer not in g["options"]:
            abort(400)
        correct = answer == g["word"]
        if correct:
            g["scores"][guesser] = g["scores"].get(guesser, 0) + GUESSER_POINTS
            g["scores"][drawer] = g["scores"].get(drawer, 0) + DRAWER_POINTS
        g["guess"], g["guess_correct"] = answer, correct
        session["game"] = g

    return jsonify({
        "guess": g["guess"],
        "correct": g["guess_correct"],
        "word": g["word"],
        "points": GUESSER_POINTS if g["guess_correct"] else 0,
        "score": g["scores"].get(guesser, 0),
    })

@app.route("/game/next", methods=["POST"])
def next_round():
    g = session.get("game")
    if not g:
        return redirect(url_for("setup"))
    if not g.get("guess"):
        return redirect(url_for("guess"))
    for key in ("word", "choices", "options", "guess", "guess_correct", "draw_started"):
        g.pop(key, None)
    g["drawing_done"] = False
    if g["round"] >= g["rounds"]:
        g["finished"] = True
        session["game"] = g
        return redirect(url_for("game_over"))
    g["round"] += 1
    session["game"] = g
    return redirect(url_for("game"))

# ---- Game over --------------------------------------------------------------
@app.route("/game/over")
def game_over():
    g = session.get("game")
    if not g:
        return redirect(url_for("setup"))
    if not g.get("finished"):
        return redirect(url_for("game"))
    if not g.get("player1_id"):
        g["player1_id"] = (players.by_name(g["player1"]) or {}).get("id")
    if not g.get("player2_id"):
        g["player2_id"] = (players.by_name(g["player2"]) or {}).get("id")
    player_stats.record_game(g)
    session["game"] = g
    names = [g["player1"], g["player2"]]
    results = [(n, g["scores"].get(n, 0)) for n in names]
    top = max(score for _, score in results)
    winners = [n for n, score in results if score == top]
    tones = {n: (players.by_name(n) or {}).get("tone", "gray") for n in names}
    return render_template("game_over.html", game=g, results=results,
                           winner=winners[0], tie=len(winners) > 1, tones=tones)


@app.route("/player/dashboard")
def player_dashboard():
    player_id = session.get("player_id")
    player = players.by_id(player_id) if player_id else None
    if not player:
        flash("Sign in to view your player dashboard.")
        return redirect(url_for("login", next=url_for("player_dashboard")))
    return render_template(
        "player_dashboard.html",
        player=player,
        stats=player_stats.get_player_stats(player_id),
    )


@app.route("/game/again", methods=["POST"])
def play_again():
    """End this game and go back to Game Setup (last choices are pre-selected there)."""
    session.pop("game", None)
    return redirect(url_for("setup"))

@app.route("/game/quit", methods=["POST"])
def quit_game():
    session.pop("game", None)
    flash("Game ended. Set up a new one whenever you're ready.")
    return redirect(url_for("setup"))

# ---- Admin -----------------------------------------------------------------
def _admin_template(template, **context):
    return render_template(template, admin_name=ADMIN_PLAYER_NAME, **context)


def _player_values(form, config, player_id=None):
    name = form.get("name", "").strip()
    bt_address = form.get("bt_address", "").strip().upper().replace("-", ":")
    tone = form.get("tone", "").strip().lower()
    current = next((p for p in config["players"] if p["id"] == player_id), None)
    if not name or len(name) > 40:
        raise ValueError("Player names must be between 1 and 40 characters.")
    if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", bt_address):
        raise ValueError("Enter a Bluetooth address in AA:BB:CC:DD:EE:FF format.")
    if tone not in {"yellow", "blue", "green", "pink", "purple", "coral", "gold"}:
        raise ValueError("Choose a supported player color.")
    if current and player_id == ADMIN_PLAYER_ID and name != ADMIN_PLAYER_NAME:
        raise ValueError("The primary admin name cannot be changed.")
    if any(p["id"] != player_id and p["name"].casefold() == name.casefold()
           for p in config["players"]):
        raise ValueError("That player name is already in use.")
    if any(p["id"] != player_id and players.normalize(p["bt_address"]) == bt_address
           for p in config["players"]):
        raise ValueError("That Bluetooth address is already assigned.")
    return {
        "id": player_id or re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-"),
        "name": name,
        "bt_address": bt_address,
        "tone": tone,
    }


@app.route("/admin")
@admin_required
def admin_dashboard():
    config = admin_store.load_config()
    return _admin_template(
        "admin/dashboard.html",
        active="dashboard",
        player_count=len(config["players"]),
        word_count=sum(len(bank) for bank in config["words"].values()),
        difficulty_count=len(config["game"]["difficulties"]),
    )


@app.route("/admin/players", methods=["GET", "POST"])
@admin_required
def admin_players():
    config = admin_store.load_config()
    if request.method == "POST":
        try:
            player = _player_values(request.form, config)
            if not player["id"]:
                raise ValueError("A player ID could not be made from that name.")
            if any(p["id"] == player["id"] for p in config["players"]):
                raise ValueError("That player ID is already in use.")
            config["players"].append(player)
            admin_store.save_config(config)
        except ValueError as exc:
            flash(str(exc), "error")
        else:
            flash(f"Added {player['name']}.", "success")
        return redirect(url_for("admin_players"))
    return _admin_template(
        "admin/players.html",
        active="players",
        players=config["players"],
        tones=["yellow", "blue", "green", "pink", "purple", "coral", "gold"],
    )


@app.route("/admin/players/<player_id>/update", methods=["POST"])
@admin_required
def admin_update_player(player_id):
    config = admin_store.load_config()
    current = next((p for p in config["players"] if p["id"] == player_id), None)
    if not current:
        abort(404)
    try:
        old_name = current["name"]
        current.update(_player_values(request.form, config, player_id))
        admin_store.save_config(config)
        if current["name"] != old_name:
            face_service.forget(old_name)
    except ValueError as exc:
        flash(str(exc), "error")
    else:
        message = f"Updated {current['name']}."
        if current["name"] != old_name:
            message += " The player must enroll Face ID again."
        flash(message, "success")
    return redirect(url_for("admin_players"))


@app.route("/admin/players/<player_id>/delete", methods=["POST"])
@admin_required
def admin_delete_player(player_id):
    if player_id == ADMIN_PLAYER_ID:
        flash("The primary admin profile cannot be deleted.", "error")
        return redirect(url_for("admin_players"))
    config = admin_store.load_config()
    player = next((p for p in config["players"] if p["id"] == player_id), None)
    if not player:
        abort(404)
    config["players"].remove(player)
    prefs = load_prefs()
    prefs.pop(player["name"], None)
    admin_store.save_config(config)
    save_prefs(prefs)
    face_service.forget(player["name"])
    flash(f"Deleted {player['name']} and their saved setup/face data.", "success")
    return redirect(url_for("admin_players"))


def _words_from_form(value):
    words = [word.strip() for word in value.split(",") if word.strip()]
    if len(words) < 6:
        raise ValueError("Each difficulty needs at least six words.")
    if len(words) > 100 or any(len(word) > 40 for word in words):
        raise ValueError("Use at most 100 words, each 40 characters or fewer.")
    if len({word.casefold() for word in words}) != len(words):
        raise ValueError("Words must be unique within a difficulty.")
    return words


@app.route("/admin/words", methods=["GET", "POST"])
@admin_required
def admin_words():
    config = admin_store.load_config()
    if request.method == "POST":
        difficulty = request.form.get("difficulty", "")
        word = request.form.get("word", "").strip()
        bank = config["words"].get(difficulty)
        if bank is None:
            abort(404)
        if not word or len(word) > 40:
            flash("Words must be between 1 and 40 characters.", "error")
        elif any(existing.casefold() == word.casefold() for existing in bank):
            flash("That word already exists in this difficulty.", "error")
        else:
            bank.append(word)
            admin_store.save_config(config)
            flash(f"Added “{word}” to {config['game']['difficulties'][difficulty]['name']}.", "success")
        return redirect(url_for("admin_words"))
    return _admin_template("admin/words.html", active="words", config=config)


@app.route("/admin/words/<difficulty>/update", methods=["POST"])
@admin_required
def admin_update_word(difficulty):
    config = admin_store.load_config()
    bank = config["words"].get(difficulty)
    old_word = request.form.get("old_word", "").strip()
    new_word = request.form.get("word", "").strip()
    if bank is None or old_word not in bank:
        abort(404)
    if not new_word or len(new_word) > 40:
        flash("Words must be between 1 and 40 characters.", "error")
    elif any(word.casefold() == new_word.casefold() and word != old_word for word in bank):
        flash("That word already exists in this difficulty.", "error")
    else:
        bank[bank.index(old_word)] = new_word
        admin_store.save_config(config)
        flash(f"Updated “{old_word}” to “{new_word}”.", "success")
    return redirect(url_for("admin_words"))


@app.route("/admin/words/<difficulty>/delete", methods=["POST"])
@admin_required
def admin_delete_word(difficulty):
    config = admin_store.load_config()
    bank = config["words"].get(difficulty)
    word = request.form.get("word", "").strip()
    if bank is None or word not in bank:
        abort(404)
    if len(bank) <= 6:
        flash("A difficulty must keep at least six words.", "error")
    else:
        bank.remove(word)
        admin_store.save_config(config)
        flash(f"Deleted “{word}”.", "success")
    return redirect(url_for("admin_words"))


@app.route("/admin/settings", methods=["GET", "POST"])
@admin_required
def admin_settings():
    config = admin_store.load_config()
    if request.method == "POST":
        rounds_text = request.form.get("round_options", "")
        try:
            rounds = sorted({int(item.strip()) for item in rounds_text.split(",") if item.strip()})
            if not rounds or len(rounds) > 8 or any(value < 1 or value > 20 for value in rounds):
                raise ValueError("Choose between one and eight round counts from 1 to 20.")
            config["game"]["round_options"] = rounds
            admin_store.save_config(config)
        except ValueError as exc:
            flash(str(exc), "error")
        else:
            flash("Updated available round counts.", "success")
        return redirect(url_for("admin_settings"))
    return _admin_template("admin/settings.html", active="settings", config=config)


@app.route("/admin/settings/difficulties", methods=["POST"])
@admin_required
def admin_create_difficulty():
    config = admin_store.load_config()
    key = request.form.get("key", "").strip().lower()
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    try:
        seconds = int(request.form.get("seconds", ""))
        words = _words_from_form(request.form.get("words", ""))
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,29}", key):
            raise ValueError("Difficulty IDs must be 2–30 lowercase letters, numbers, _ or -.")
        if key in config["game"]["difficulties"]:
            raise ValueError("That difficulty ID already exists.")
        if not name or len(name) > 40 or len(description) > 200:
            raise ValueError("Enter a name (up to 40 characters) and description (up to 200).")
        if seconds < 15 or seconds > 300:
            raise ValueError("Round time must be between 15 and 300 seconds.")
        config["game"]["difficulties"][key] = {
            "name": name,
            "seconds": seconds,
            "description": description,
        }
        config["words"][key] = words
        admin_store.save_config(config)
    except ValueError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Created the {name} difficulty.", "success")
    return redirect(url_for("admin_settings"))


@app.route("/admin/settings/difficulties/<difficulty>/update", methods=["POST"])
@admin_required
def admin_update_difficulty(difficulty):
    config = admin_store.load_config()
    setting = config["game"]["difficulties"].get(difficulty)
    if setting is None:
        abort(404)
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    try:
        seconds = int(request.form.get("seconds", ""))
        if not name or len(name) > 40 or len(description) > 200:
            raise ValueError("Enter a name (up to 40 characters) and description (up to 200).")
        if seconds < 15 or seconds > 300:
            raise ValueError("Round time must be between 15 and 300 seconds.")
        setting.update(name=name, seconds=seconds, description=description)
        admin_store.save_config(config)
    except ValueError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Updated {name}.", "success")
    return redirect(url_for("admin_settings"))


@app.route("/admin/settings/difficulties/<difficulty>/delete", methods=["POST"])
@admin_required
def admin_delete_difficulty(difficulty):
    config = admin_store.load_config()
    if difficulty not in config["game"]["difficulties"]:
        abort(404)
    if len(config["game"]["difficulties"]) <= 1:
        flash("At least one difficulty must remain.", "error")
    else:
        setting = config["game"]["difficulties"].pop(difficulty)
        config["words"].pop(difficulty, None)
        admin_store.save_config(config)
        flash(f"Deleted {setting['name']} and its word bank.", "success")
    return redirect(url_for("admin_settings"))


@app.route("/settings")
def settings():     return _soon("Settings")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You've been logged out. See you soon!")
    return redirect(url_for("home"))


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    session.clear()
    flash("Admin session ended.")
    return redirect(url_for("home"))


if __name__ == "__main__":
    try:
        app.run(debug=True)
    finally:
        report_file = write_offline_gaze_report().resolve()
        print(f"Gaze heatmap report saved to {report_file}")
        if not webbrowser.open(report_file.as_uri()):
            print("Open the report file above in a browser to view the heatmap.")
