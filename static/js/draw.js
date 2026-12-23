// Drawing page: canvas, tools, undo/clear, countdown timer, submit.
// Mouse/touch work now. Hand tracking plugs in through window.drawing (bottom of file).
(function () {
  const cfg = JSON.parse(document.getElementById("draw-config").textContent);
  const wrap = document.getElementById("canvas-wrap");
  const canvas = document.getElementById("canvas");
  const ctx = canvas.getContext("2d");
  const undoBtn = document.getElementById("undo-btn");
  const clearBtn = document.getElementById("clear-btn");

  // ---------------- drawing state ----------------
  const pick = (sel, attr) => document.querySelector(`${sel}[aria-pressed="true"]`)?.dataset[attr];
  let color = pick(".swatch", "color");
  let size = Number(pick(".size-btn", "size"));
  let tool = pick(".tool-chip", "tool") || "pencil";
  let strokes = [];        // every finished line, so Undo can redraw without the last one
  let current = null;      // the line being drawn right now
  let locked = false;      // true after submitting / time's up

  // Points are stored as 0-1 fractions of the canvas, so resizing the window keeps the drawing.
  function toPoint(clientX, clientY) {
    const r = canvas.getBoundingClientRect();
    return [(clientX - r.left) / r.width, (clientY - r.top) / r.height];
  }

  function strokeStyle(s) {
    const base = { color: s.color, width: s.size, alpha: 0.94 };
    if (s.tool === "brush") return { ...base, width: s.size * 1.9, alpha: 0.85 };
    if (s.tool === "pen" || s.tool === "fineliner") return { ...base, width: Math.max(1.8, s.size * 0.55), alpha: 1 };
    if (s.tool === "eraser") return { ...base, color: "#ffffff", width: s.size * 2.6, alpha: 1 };
    return base;
  }

  function drawStroke(s) {
    const st = strokeStyle(s);
    const w = canvas.clientWidth, h = canvas.clientHeight;
    const pts = s.points.map(([x, y]) => [x * w, y * h]);
    ctx.save();
    ctx.globalAlpha = st.alpha;
    ctx.strokeStyle = st.color;
    ctx.fillStyle = st.color;
    ctx.lineWidth = st.width;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (pts.length === 1) {                       // a single tap = a dot
      ctx.beginPath();
      ctx.arc(pts[0][0], pts[0][1], st.width / 2, 0, Math.PI * 2);
      ctx.fill();
    } else {                                      // smooth curve through the points
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length - 1; i++) {
        const mx = (pts[i][0] + pts[i + 1][0]) / 2, my = (pts[i][1] + pts[i + 1][1]) / 2;
        ctx.quadraticCurveTo(pts[i][0], pts[i][1], mx, my);
      }
      const last = pts[pts.length - 1];
      ctx.lineTo(last[0], last[1]);
      ctx.stroke();
    }
    ctx.restore();
  }

  function redraw() {
    ctx.clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
    strokes.forEach(drawStroke);
    if (current) drawStroke(current);
  }

  function refreshButtons() {
    const hasInk = strokes.length > 0;
    undoBtn.disabled = !hasInk || locked;
    clearBtn.disabled = !hasInk || locked;
    wrap.classList.toggle("has-ink", hasInk || Boolean(current));
  }

  // Keep the canvas sharp at any size / screen density.
  function resize() {
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(canvas.clientWidth * dpr);
    canvas.height = Math.round(canvas.clientHeight * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    redraw();
  }
  new ResizeObserver(resize).observe(canvas);

  // ---------------- stroke lifecycle (shared by mouse and hand) ----------------
  function canDraw() { return !locked && !timer.isPaused(); }
  function startStroke(pt) {
    if (!canDraw()) return;
    current = { color, size, tool, points: [pt] };
    wrap.classList.add("is-drawing");
    redraw(); refreshButtons();
  }
  function extendStroke(pt) {
    if (!current) return;
    const prev = current.points[current.points.length - 1];
    if (Math.hypot(pt[0] - prev[0], pt[1] - prev[1]) < 0.002) return;   // skip tiny jitters
    current.points.push(pt);
    redraw();
  }
  function endStroke() {
    wrap.classList.remove("is-drawing");
    if (!current) return;
    strokes.push(current);
    current = null;
    refreshButtons();
  }

  // Mouse / touch / pen
  canvas.addEventListener("pointerdown", (e) => {
    canvas.setPointerCapture(e.pointerId);
    startStroke(toPoint(e.clientX, e.clientY));
  });
  canvas.addEventListener("pointermove", (e) => { if (current) extendStroke(toPoint(e.clientX, e.clientY)); });
  ["pointerup", "pointercancel"].forEach((t) => canvas.addEventListener(t, endStroke));

  // ---------------- toolbar ----------------
  function choose(group, btn) {
    document.querySelectorAll(group).forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
  }
  function setTool(nextTool, fromYolo = false) {
    const normalized = nextTool === "fineliner" ? "pen" : nextTool;
    const chip = document.querySelector(`.tool-chip[data-tool="${normalized}"]`);
    if (!chip) return false;
    const changed = tool !== normalized;
    choose(".tool-chip", chip);
    tool = normalized;
    if (fromYolo && changed) {
      chip.classList.remove("is-yolo-switched");
      void chip.offsetWidth;
      chip.classList.add("is-yolo-switched");
    }
    return changed;
  }

  document.querySelectorAll(".swatch").forEach((b) => {
    if (["#e8dcc4", "#cfcfd4", "#ffffff"].includes(b.dataset.color)) b.classList.add("is-light");
    b.addEventListener("click", () => {
      choose(".swatch", b); color = b.dataset.color;
      if (tool === "eraser") {                    // picking a colour means "draw again"
        setTool("pencil");
      }
    });
  });
  document.querySelectorAll(".size-btn").forEach((b) =>
    b.addEventListener("click", () => { choose(".size-btn", b); size = Number(b.dataset.size); }));
  document.querySelectorAll(".tool-chip").forEach((b) =>
    b.addEventListener("click", () => { setTool(b.dataset.tool, false); }));

  function undo() {
    if (locked || !strokes.length) return;
    strokes.pop(); redraw(); refreshButtons();
  }
  undoBtn.addEventListener("click", undo);
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); undo(); }
  });

  // ---------------- popups (timer pauses while they're open) ----------------
  function ask(dialog) {
    return new Promise((resolve) => {
      timer.hold("dialog");
      dialog.showModal();
      dialog.querySelector('[data-answer="no"]').focus();
      const done = (answer) => {
        dialog.close(); timer.release("dialog"); resolve(answer);
        dialog.removeEventListener("cancel", onCancel);
      };
      const onCancel = (e) => { e.preventDefault(); done(false); };
      dialog.addEventListener("cancel", onCancel);
      dialog.querySelectorAll("[data-answer]").forEach((b) => {
        b.onclick = () => done(b.dataset.answer === "yes");
      });
    });
  }

  const clearDialog = document.getElementById("clear-dialog");
  const finishDialog = document.getElementById("finish-dialog");
  const finishText = document.getElementById("finish-text");
  const normalFinishText = finishText.textContent;

  clearBtn.addEventListener("click", async () => {
    if (await ask(clearDialog)) { strokes = []; redraw(); refreshButtons(); }
  });

  document.getElementById("finish-btn").addEventListener("click", async () => {
    if (locked) return;
    endStroke();
    finishText.textContent = strokes.length
      ? normalFinishText
      : `Your canvas is still empty! ${cfg.guesser} won't have anything to guess from.`;
    if (await ask(finishDialog)) submit("finished");
  });

  // ---------------- submit ----------------
  function submit(reason) {
    if (locked && reason !== "timeout") return;
    locked = true;
    stopYoloCamera();
    endStroke();
    wrap.classList.add("is-locked");
    refreshButtons();
    // Export on a white background (the canvas itself is transparent).
    const out = document.createElement("canvas");
    out.width = canvas.width; out.height = canvas.height;
    const o = out.getContext("2d");
    o.fillStyle = "#ffffff"; o.fillRect(0, 0, out.width, out.height);
    o.drawImage(canvas, 0, 0);
    document.getElementById("drawing-data").value = out.toDataURL("image/png");
    document.getElementById("submit-reason").value = reason;
    document.getElementById("submit-form").submit();
  }

  // ---------------- countdown timer ----------------
  const timer = (function () {
    const box = document.getElementById("timer");
    const text = document.getElementById("timer-text");
    const holds = new Set();          // reasons the clock is paused ("dialog", "menu")
    let msLeft = cfg.remaining * 1000;
    let last = performance.now();
    let finished = false;

    function render() {
      const s = Math.max(0, Math.ceil(msLeft / 1000));
      text.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
      box.classList.toggle("is-low", s <= 10 && s > 0);
      box.classList.toggle("is-paused", holds.size > 0);
    }
    function tick() {
      const now = performance.now();
      if (!holds.size && !finished) msLeft -= now - last;
      last = now;
      render();
      if (msLeft <= 0 && !finished) { finished = true; timeUp(); }
    }
    setInterval(tick, 200);
    render();
    return {
      hold(reason) { holds.add(reason); render(); },
      release(reason) { holds.delete(reason); last = performance.now(); render(); },
      isPaused() { return holds.size > 0; },
    };
  })();

  function timeUp() {
    endStroke();
    [clearDialog, finishDialog].forEach((d) => d.open && d.close());
    if (window.game) game.resume();
    locked = true;
    refreshButtons();
    document.getElementById("times-up").hidden = false;
    setTimeout(() => submit("timeout"), 1500);
  }

  // The shared pause menu (pause button / fist gesture) also stops the clock.
  if (window.game) {
    game.on("pause", () => { endStroke(); timer.hold("menu"); });
    game.on("resume", () => timer.release("menu"));
  }

  // ---------------- YOLO26 tool detection + camera feed ----------------
  const cursor = document.getElementById("hand-cursor");
  const camStatus = document.querySelectorAll("#cam-status");
  const camVideo = document.getElementById("cam-video");
  const camFeed = document.getElementById("cam-feed");
  const camBoxes = document.getElementById("cam-boxes");
  const camPlaceholder = document.getElementById("cam-placeholder");
  const camLive = document.getElementById("cam-live");
  const camLiveLabel = document.getElementById("cam-live-label");
  const camToolBadge = document.getElementById("cam-tool-badge");
  const camToggleBtn = document.getElementById("cam-toggle-btn");
  const yoloPhotoInput = document.getElementById("yolo-photo-input");

  const BOX_COLORS = {
    pen: "#6c4ed9",
    pencil: "#d98a2b",
    eraser: "#e05a6d",
  };
  const TOOL_NAMES = {
    pen: "Pen",
    pencil: "Pencil",
    eraser: "Eraser",
    brush: "Brush",
  };

  function setCamStatus(state, label) {
    camStatus.forEach((el) => {
      el.hidden = false;
      el.classList.toggle("is-hand", state === "hand");
      el.classList.toggle("is-lost", state === "lost");
      el.querySelector("span").textContent = label;
    });
  }

  let mediaStream = null;
  let detectTimer = null;
  let detectInFlight = false;
  let lastVideoTime = -1;         // the picture must keep moving, or the camera is restarted
  let videoMovedAt = 0;
  const FROZEN_AFTER_MS = 2500;
  const REPLY_LIMIT_MS = 2000;    // give up on a stuck check and send a newer frame
  const captureCanvas = document.createElement("canvas");
  const CAPTURE_WIDTH = 640;      // the largest size the detector works at
  captureCanvas.width = CAPTURE_WIDTH;
  captureCanvas.height = 360;
  const captureCtx = captureCanvas.getContext("2d");

  function clearBoxesOverlay() {
    if (!camBoxes) return;
    const bctx = camBoxes.getContext("2d");
    bctx.clearRect(0, 0, camBoxes.width, camBoxes.height);
  }

  // Detections arrive ~10 times a second; glide the box between them on every screen refresh
  // and keep it for a moment when a blurry frame is missed.
  const HOLD_BOX_MS = 450;
  let boxTarget = null;
  let boxShown = null;
  let boxSeenAt = 0;
  let boxAnim = null;

  function trackBox(det) {
    if (det) {
      boxTarget = det;
      boxSeenAt = performance.now();
      if (!boxAnim) boxAnim = requestAnimationFrame(animateBox);
    }
  }

  function animateBox() {
    boxAnim = null;
    if (!boxTarget || performance.now() - boxSeenAt > HOLD_BOX_MS) {
      boxTarget = boxShown = null;
      clearBoxesOverlay();
      return;
    }
    const from = boxShown || boxTarget.box;
    boxShown = from.map((v, k) => v + (boxTarget.box[k] - v) * 0.3);
    renderDetectionsOverlay([{ ...boxTarget, box: boxShown }]);
    boxAnim = requestAnimationFrame(animateBox);
  }

  function renderDetectionsOverlay(detections) {
    if (!camBoxes) return;
    const dpr = window.devicePixelRatio || 1;
    const w = camBoxes.clientWidth || 240;
    const h = camBoxes.clientHeight || 180;
    if (camBoxes.width !== Math.round(w * dpr) || camBoxes.height !== Math.round(h * dpr)) {
      camBoxes.width = Math.round(w * dpr);
      camBoxes.height = Math.round(h * dpr);
    }
    const bctx = camBoxes.getContext("2d");
    bctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    bctx.clearRect(0, 0, w, h);

    (detections || []).forEach((det) => {
      const [nx1, ny1, nx2, ny2] = det.box;
      const x = nx1 * w;
      const y = ny1 * h;
      const bw = Math.max(8, (nx2 - nx1) * w);
      const bh = Math.max(8, (ny2 - ny1) * h);
      const color = BOX_COLORS[det.label] || "#6c4ed9";
      const pct = Math.round(det.confidence * 100);
      const text = `${TOOL_NAMES[det.label] || det.label} ${pct}%`;

      bctx.strokeStyle = color;
      bctx.lineWidth = 2.2;
      bctx.strokeRect(x, y, bw, bh);

      bctx.font = "700 10.5px system-ui, -apple-system, sans-serif";
      const tw = bctx.measureText(text).width;
      const pillH = 17;
      const py = y > pillH + 2 ? y - pillH : y;
      bctx.fillStyle = color;
      bctx.fillRect(x, py, tw + 10, pillH);
      bctx.fillStyle = "#ffffff";
      bctx.fillText(text, x + 5, py + 12);
    });
  }

  // The server keeps reporting the last locked-in tool, even with nothing in view. Only act
  // when the camera shows a *new* tool, so clicking a tool chip by hand isn't undone.
  const FORGET_AFTER_MS = 800;    // out of view this long, the same object counts as new
  let lastCamTool = null;
  let lastSeenAt = 0;

  function followCameraTool(res) {
    const seen = res.top_detection && res.top_detection.tool;
    if (!seen) {
      if (performance.now() - lastSeenAt > FORGET_AFTER_MS) lastCamTool = null;
      return;
    }
    lastSeenAt = performance.now();
    if (seen === res.active_tool && seen !== lastCamTool) {
      lastCamTool = seen;
      setTool(seen, true);
    }
  }

  function applyDetectionResult(res, modeLabel = "YOLO26") {
    if (!res || !res.ok) {
      setCamStatus("lost", (res && res.error) || "YOLO26 detector unavailable");
      return;
    }

    if (modeLabel === "Photo") lastCamTool = null;   // an uploaded photo always applies
    followCameraTool(res);

    const top = res.top_detection;
    if (top) {
      const pct = Math.round(top.confidence * 100);
      const activeName = TOOL_NAMES[tool] || tool;
      if (camToolBadge) {
        camToolBadge.hidden = false;
        camToolBadge.textContent = `${TOOL_NAMES[top.label] || top.label} · ${pct}%`;
      }
      setCamStatus("hand", `${modeLabel}: ${top.label} (${pct}%) → ${activeName}`);
      if (window.handStatus) handStatus.set("yolo", `YOLO26 · ${activeName} (${pct}%)`);
    } else {
      const activeName = TOOL_NAMES[tool] || tool;
      if (camToolBadge) {
        camToolBadge.hidden = false;
        camToolBadge.textContent = `Tool: ${activeName}`;
      }
      setCamStatus("hand", `${modeLabel} ready · Show pen, pencil, or eraser`);
      if (window.handStatus) handStatus.set("yolo", `YOLO26 · ${activeName} tool`);
    }
  }

  async function detectCurrentVideoFrame() {
    if (locked || detectInFlight || document.hidden || !mediaStream || !camVideo || camVideo.readyState < 2) {
      return;
    }
    detectInFlight = true;
    try {
      const vw = camVideo.videoWidth || 640;
      const vh = camVideo.videoHeight || 480;
      const captureHeight = Math.round((CAPTURE_WIDTH * vh) / vw);
      if (captureCanvas.height !== captureHeight) captureCanvas.height = captureHeight;
      // Mirror horizontally to match the mirrored webcam view 1:1
      captureCtx.save();
      captureCtx.translate(captureCanvas.width, 0);
      captureCtx.scale(-1, 1);
      captureCtx.drawImage(camVideo, 0, 0, captureCanvas.width, captureCanvas.height);
      captureCtx.restore();

      // toBlob encodes off the main thread, so drawing stays smooth
      const blob = await new Promise((done) => captureCanvas.toBlob(done, "image/jpeg", 0.8));
      const fd = new FormData();
      fd.append("image", blob, "frame.jpg");
      fd.append("live", "true");
      fd.append("annotate", "false");
      const resp = await fetch("/api/yolo/detect", {
        method: "POST", body: fd, signal: AbortSignal.timeout(REPLY_LIMIT_MS),
      });
      const data = await resp.json();
      if (!mediaStream) return;    // the camera was stopped while we waited
      trackBox(data.top_detection);
      applyDetectionResult(data, "Live");
    } catch (_) {
      if (mediaStream) setCamStatus("lost", "Detector not answering · Trying again…");
    } finally {
      detectInFlight = false;
    }
  }

  function cameraFroze() {
    const now = performance.now();
    if (document.hidden || camVideo.currentTime !== lastVideoTime) {
      lastVideoTime = camVideo.currentTime;
      videoMovedAt = now;
    }
    return now - videoMovedAt > FROZEN_AFTER_MS;
  }

  // Up to ~14 checks a second. A slow laptop gets a short rest after each check,
  // so detection never uses up the whole CPU.
  async function detectLoop(stream) {
    const started = performance.now();
    await detectCurrentVideoFrame();
    if (mediaStream !== stream) return;    // stopped or restarted meanwhile
    if (cameraFroze()) {
      setCamStatus("lost", "Camera froze · Restarting it…");
      startYoloCamera();
      return;
    }
    const took = performance.now() - started;
    detectTimer = setTimeout(() => detectLoop(stream), Math.max(70 - took, Math.min(took / 2, 250), 10));
  }

  function stopYoloCamera() {
    cameraWanted = false;
    cameraTry += 1;
    clearTimeout(retryTimer);
    if (detectTimer) { clearTimeout(detectTimer); detectTimer = null; }
    boxTarget = boxShown = null;
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
    if (camVideo) { camVideo.srcObject = null; camVideo.hidden = true; }
    if (camBoxes) { clearBoxesOverlay(); camBoxes.hidden = true; }
    if (camLive) camLive.classList.remove("is-live");
    if (camToggleBtn) camToggleBtn.classList.remove("is-active");
  }

  // Keep trying: a webcam that is busy for a moment (or gets unplugged) comes back by itself.
  const CAMERA_ERRORS = {
    NotAllowedError: "Camera blocked · Allow it in the browser's address bar",
    NotFoundError: "No webcam found · Plug one in or use Photo",
    NotReadableError: "Camera is used by another app · Close it (Zoom, Teams, Camera)",
  };
  let cameraWanted = false;
  let cameraTry = 0;
  let retryTimer = null;

  function retryCamera(delay) {
    clearTimeout(retryTimer);
    retryTimer = setTimeout(() => { if (cameraWanted && !locked) startYoloCamera(); }, delay);
  }

  async function startYoloCamera() {
    stopYoloCamera();
    cameraWanted = true;
    const thisTry = ++cameraTry;
    if (camFeed) { camFeed.hidden = true; camFeed.classList.remove("is-annotated"); }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setCamStatus("lost", "Open the game at http://127.0.0.1:5000 to use the camera");
      return;
    }

    let stream = null;
    try {
      // Widescreen, like the clips the model was trained on
      stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: "user" },
        audio: false,
      });
      if (thisTry !== cameraTry || !cameraWanted) {   // stopped or restarted while we waited
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      mediaStream = stream;
      stream.getVideoTracks()[0].addEventListener("ended", () => {
        if (mediaStream === stream) retryCamera(300);
      });
      camVideo.srcObject = stream;
      await camVideo.play();
    } catch (err) {
      if (thisTry !== cameraTry) return;
      stopYoloCamera();
      cameraWanted = true;
      setCamStatus("lost", CAMERA_ERRORS[err.name] || "Camera problem · Trying again…");
      if (camLiveLabel) camLiveLabel.textContent = "Offline";
      if (camPlaceholder) camPlaceholder.hidden = false;
      retryCamera(1500);
      return;
    }
    if (mediaStream !== stream) return;
    camVideo.hidden = false;
    camBoxes.hidden = false;
    if (camPlaceholder) camPlaceholder.hidden = true;
    if (camLive) camLive.classList.add("is-live");
    if (camLiveLabel) camLiveLabel.textContent = "Live";
    if (camToggleBtn) camToggleBtn.classList.add("is-active");
    setCamStatus("hand", "YOLO26 live · Show a pen, pencil, or eraser");
    if (window.handStatus) handStatus.set("yolo", `YOLO26 · ${TOOL_NAMES[tool] || tool} tool`);
    lastVideoTime = -1;
    videoMovedAt = performance.now();
    detectTimer = setTimeout(detectLoop, 0, stream);
  }

  if (camToggleBtn) {
    camToggleBtn.addEventListener("click", () => {
      if (cameraWanted) {
        stopYoloCamera();
        if (camFeed) { camFeed.hidden = true; camFeed.removeAttribute("src"); }
        if (camPlaceholder) camPlaceholder.hidden = false;
        if (camLiveLabel) camLiveLabel.textContent = "Paused";
        if (camToolBadge) camToolBadge.hidden = true;
        setCamStatus("neutral", "Camera paused · Click Cam or Photo");
        if (window.handStatus) handStatus.set("mouse");
      } else {
        startYoloCamera();
      }
    });
  }

  if (yoloPhotoInput) {
    yoloPhotoInput.addEventListener("change", async () => {
      const file = yoloPhotoInput.files && yoloPhotoInput.files[0];
      if (!file) return;
      stopYoloCamera();
      setCamStatus("neutral", "Running YOLO26 detection…");
      const fd = new FormData();
      fd.append("image", file);
      fd.append("annotate", "true");
      try {
        const resp = await fetch("/api/yolo/detect", { method: "POST", body: fd });
        const data = await resp.json();
        if (data.annotated_image && camFeed) {
          camFeed.classList.add("is-annotated");
          camFeed.onload = null;
          camFeed.onerror = null;
          camFeed.src = data.annotated_image;
          camFeed.hidden = false;
          if (camPlaceholder) camPlaceholder.hidden = true;
          if (camLiveLabel) camLiveLabel.textContent = "Photo";
        }
        applyDetectionResult(data, "Photo");
        if (data.ok && (!data.detections || data.detections.length === 0)) {
          setCamStatus("lost", "No pen, pencil, or eraser detected in photo");
        }
      } catch (_) {
        setCamStatus("lost", "Could not run YOLO26 on that image");
      } finally {
        yoloPhotoInput.value = "";
      }
    });
  }

  window.addEventListener("beforeunload", stopYoloCamera);

  window.drawing = {
    // x, y: 0-1 position over the canvas. pinching: true while thumb + index touch.
    handMove(x, y, pinching) {
      cursor.hidden = false;
      cursor.style.left = `${x * 100}%`;
      cursor.style.top = `${y * 100}%`;
      cursor.classList.toggle("is-pinching", pinching);
      setCamStatus("hand", pinching ? "Hand detected · Pinching" : "Hand detected · Open palm");
      if (window.handStatus) handStatus.set("hand");
      if (pinching && !current) startStroke([x, y]);
      else if (pinching) extendStroke([x, y]);
      else endStroke();
    },
    handLost() {
      endStroke();
      cursor.hidden = true;
      setCamStatus("lost", "No hand detected · Raise your hand");
      if (window.handStatus) handStatus.set("lost");
    },
    // Show the webcam stream from the Python side, e.g. setCamFeed("/video_feed")
    setCamFeed(url) {
      document.querySelectorAll("#cam-feed").forEach((img) => { img.src = url; img.hidden = false; });
    },
    setTool: (name) => setTool(name, true),
    getTool: () => tool,
    startCamera: startYoloCamera,
    stopCamera: stopYoloCamera,
    undo,
    clear: () => clearBtn.click(),
    finish: () => document.getElementById("finish-btn").click(),
  };

  refreshButtons();
  startYoloCamera();
})();

