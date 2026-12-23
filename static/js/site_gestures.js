// Webcam gestures are classified by the local Flask app using the notebook's
// saved DollarPy templates. The camera feed and landmark data stay local.
(function () {
  const status = document.getElementById("gesture-dock-status");
  const pointer = document.getElementById("gesture-pointer");
  const POLL_INTERVAL_MS = 50;
  const POSITION_SMOOTHING = 0.65;
  const labels = {
    pinch: "Detected: Pinch",
    open_palm: "Detected: Open palm",
    giza: "Detected: Giza",
  };
  let enabled = true;
  let pollTimer = null;
  let lastSequence = -1;
  let lastGesture = null;
  let smoothedPosition = null;
  let hovered = null;

  function setStatus(message) {
    status.textContent = message;
  }

  function setHover(target) {
    if (hovered === target) return;
    hovered?.classList.remove("gesture-hover");
    hovered = target;
    hovered?.classList.add("gesture-hover");
  }

  function targetAt(x, y) {
    const element = document.elementFromPoint(x, y);
    return element?.closest(
      ".gesture-target, a, button, label, summary, [role='button']"
    ) || null;
  }

  function drawingPosition(x, y) {
    const canvasWrap = document.getElementById("canvas-wrap");
    if (!canvasWrap) return null;
    const rect = canvasWrap.getBoundingClientRect();
    if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) return null;
    return [(x - rect.left) / rect.width, (y - rect.top) / rect.height];
  }

  function setDrawingStatus(gesture) {
    if (window.drawing?.handState) window.drawing.handState(gesture);
  }

  function processState(state) {
    if (!enabled) return;
    if (!state.running) {
      showStopped(
        state.error
          ? `Gesture recognition unavailable: ${state.error}`
          : "Gesture recognition stopped"
      );
      return;
    }

    if (state.sequence === lastSequence) return;
    lastSequence = state.sequence;

    if (!state.hand_detected || !state.gesture) {
      pointer.hidden = true;
      pointer.classList.remove("is-pinching");
      setHover(null);
      smoothedPosition = null;
      setDrawingStatus(state.hand_detected ? null : "lost");
      lastGesture = null;
      setStatus(state.hand_detected ? "Hand detected · hold a gesture steady" : "Show your hand");
      return;
    }

    if (window.toolDetect?.isHolding()) {     // a pen/pencil/eraser is held up: only switch tools
      pointer.hidden = true;
      pointer.classList.remove("is-pinching");
      setHover(null);
      smoothedPosition = null;
      setDrawingStatus("holding");
      lastGesture = "pinch";                  // so putting it down doesn't count as a click
      setStatus("Tool in hand · put it down to draw");
      return;
    }

    const clientX = state.x * window.innerWidth;
    const clientY = state.y * window.innerHeight;
    if (smoothedPosition) {
      smoothedPosition = [
        smoothedPosition[0] + (clientX - smoothedPosition[0]) * POSITION_SMOOTHING,
        smoothedPosition[1] + (clientY - smoothedPosition[1]) * POSITION_SMOOTHING,
      ];
    } else {
      smoothedPosition = [clientX, clientY];
    }
    const [pointerX, pointerY] = smoothedPosition;
    const position = drawingPosition(pointerX, pointerY);
    const target = targetAt(pointerX, pointerY);
    const gesture = state.gesture;

    setStatus(labels[gesture] || "Gesture detected");
    if (window.handStatus) window.handStatus.set("hand");

    if (gesture === "giza") {
      pointer.hidden = true;
      pointer.classList.remove("is-pinching");
      setHover(null);
      setDrawingStatus("giza");
      if (document.getElementById("pause-dialog") && !document.getElementById("pause-dialog").open) {
        window.game?.pause();
      }
      lastGesture = gesture;
      return;
    }

    pointer.hidden = false;
    pointer.style.left = `${pointerX}px`;
    pointer.style.top = `${pointerY}px`;
    pointer.classList.toggle("is-pinching", gesture === "pinch");
    setHover(target);

    if (position) {
      window.drawing?.handMove(position[0], position[1], gesture === "pinch");
    } else {
      setDrawingStatus(gesture);
    }

    if (gesture === "open_palm") {
      const pauseDialog = document.getElementById("pause-dialog");
      if (pauseDialog?.open) window.game?.resume();
    } else if (gesture === "pinch" && lastGesture !== "pinch" && !position && target) {
      const disabled = target.matches(":disabled, [aria-disabled='true']")
        || target.querySelector(":disabled");
      if (!disabled) target.click();
    }

    lastGesture = gesture;
  }

  function stopPolling() {
    if (pollTimer !== null) window.clearTimeout(pollTimer);
    pollTimer = null;
  }

  function showStopped(message) {
    enabled = false;
    stopPolling();
    pointer.hidden = true;
    pointer.classList.remove("is-pinching");
    setHover(null);
    document.querySelectorAll(".cam-feed").forEach((image) => {
      image.removeAttribute("src");
      image.hidden = true;
    });
    smoothedPosition = null;
    window.drawing?.handLost();
    if (window.handStatus) window.handStatus.set("mouse");
    setStatus(message);
  }

  async function pollState() {
    if (!enabled) return;
    try {
      const response = await fetch(`/api/gestures/state${window.toolDetect ? "?tools=1" : ""}`, { cache: "no-store" });
      if (!response.ok) throw new Error("Could not read gesture state.");
      const state = await response.json();
      window.gaze?.update(state.gaze);   // eye tracking rides along with the hand state
      window.face?.update(state.face);   // so do Face ID and the facial expression
      window.toolDetect?.update(state.tool);   // and the pen/pencil/eraser (drawing page only)
      processState(state);
    } catch (error) {
      setStatus(`Gesture control error: ${error.message}`);
      stopPolling();
      return;
    }
    if (enabled) pollTimer = window.setTimeout(pollState, POLL_INTERVAL_MS);
  }

  async function start() {
    setStatus("Starting camera and gesture recognizer…");
    try {
      const response = await fetch("/api/gestures/start", { method: "POST" });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Could not start gesture control.");
      connect();
    } catch (error) {
      showStopped(`Gesture recognition unavailable: ${error.message}`);
    }
  }

  function connect() {
    enabled = true;
    lastSequence = -1;
    lastGesture = null;
    smoothedPosition = null;
    const drawingFeedUrl = `/api/gestures/video?started=${Date.now()}`;
    document.querySelectorAll(".cam-feed").forEach((image) => {
      image.src = drawingFeedUrl;
      image.hidden = false;
    });
    setStatus("Show your hand");
    stopPolling();
    pollState();
  }

  start();
})();
