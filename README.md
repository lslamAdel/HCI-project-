# HCI Project — Skribble

## Run locally

Install the requirements in the project's Python environment, then start Flask:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:5000` and gesture recognition starts automatically. Allow
the local app to access the webcam. Gesture recognition runs on the computer running Flask; the
camera frames are not sent to an external service. Keep `gesture_dataset.json` in
the project root so DollarPy can load the saved templates. The camera preview
appears on the drawing page only.

## Gestures

- **Open palm** moves the on-screen pointer.
- **Pinch** selects the control under the pointer; on the drawing canvas, pinch
  and move to draw.
- **Giza** (fist with thumb and pinkie pointing outward) pauses an active game.
  Open your palm to resume.
- The same pointer and pinch navigation work in the admin console.

Mouse and touch controls remain available. If the browser disconnects, the
camera service stops after a short idle timeout.

Signed-in players can open **My dashboard** from the welcome menu to see their
completed games, opponents, scores, wins, losses, and draws. Match history is
stored locally in `data/player_stats.json`.

## Pen, pencil and eraser detection (YOLO26)

On the drawing screen, hold an object up to the camera to change the drawing tool.
The model was trained on webcam clips of these three objects:

| Hold up | Tool |
|---|---|
| Blue-capped pen | Pen |
| Blue mechanical pencil | Pencil |
| Dark-capped pen (stands in for the eraser) | Eraser |

It shares the webcam with hand tracking: `services/gesture_service.py` hands frames to
`services/tool_service.py`, which runs in its own thread and only while a drawing page is
open. The result is sent to the browser inside `/api/gestures/state` and handled by
`static/js/tool_detect.js`. Tools can still be picked by hand.
While an object is held up, hand gestures are ignored, because gripping a pen looks like a
Pinch or a Giza. Put it down to draw.

It needs only `openvino` (in `requirements.txt`), not PyTorch or Ultralytics. Without it the
game still runs and the camera card says "Tool detection off". The model is in
`models/tool_detector/`. Training scripts are in
[lslamAdel/HCI-project-](https://github.com/lslamAdel/HCI-project-).

## Eye tracking (Phase IV)

Gaze tracking uses [GazeTracking](https://github.com/antoinelame/GazeTracking) (MIT licence).
It shares the webcam with hand tracking: `services/gesture_service.py` hands every
frame to `services/gaze_service.py`, which runs in its own thread so the hand pointer
stays smooth. The eye position is sent to the browser inside `/api/gestures/state`.

**Setup (once per laptop):** clone GazeTracking next to this project and install it
into this project's `.venv`:

```powershell
cd C:\Projects
git clone https://github.com/antoinelame/GazeTracking.git
cd HCI-project-
.\.venv\Scripts\activate
pip install -e ..\GazeTracking
```

**Using it**

- **Calibrate:** Game Setup → "Eye tracking: … calibrate", or click the 👁 chip at the
  bottom of any screen. Each player follows a dot to 5 spots (about 10 s).
- **Heatmap:** `http://127.0.0.1:5000/heatmap` (also linked from the results screen).
  When you stop the Flask program, it saves and opens an offline heatmap report at
  `data/gaze_heatmap_report.html`. This report can be viewed after the server is closed.
  "Download CSV" on the live heatmap exports seconds-per-area for every visit, for the
  experiments / ANOVA.
- **Keys:** `G` shows/hides the gaze dot. `Shift+G` makes the mouse act as your eyes
  (testing without a camera).

**Adaptive interface** (`static/js/gaze_adapt.js`)

1. Look away while drawing → the game pauses so no time is lost. Elsewhere → a reminder banner.
2. Keep checking the gesture guide → it grows and starts big next round (novice).
   Never look at it → it folds away to give the canvas room (expert).
3. Under 10 s left and you haven't looked at the timer → the timer grows and says "hurry!".
4. Guessing: staring at the drawing but never at the answers → the answers pulse.
5. The word card / answer you're looking at gets a soft highlight, so a pinch confirms it.
