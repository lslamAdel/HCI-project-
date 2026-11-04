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

Mouse and touch controls remain available. If the browser disconnects, the
camera service stops after a short idle timeout.