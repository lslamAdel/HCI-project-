// Gaze layer (Phase IV).
// site_gestures.js polls /api/gestures/state ~20x a second; the "gaze" part of it comes
// here. We turn the eye ratios from GazeTracking into a point on the screen (using the
// player's calibration), find which page area ("zone") it's in, record it for the
// heatmap, and tell gaze_adapt.js so the interface can react.
//
// Keys:  G = show/hide the gaze dot    Shift+G = use the mouse as fake eyes (testing)
(function () {
  const cfgEl = document.getElementById("gaze-config");
  const cfg = cfgEl ? JSON.parse(cfgEl.textContent) : {};
  const SMOOTH = 0.3;        // extra on-screen smoothing (lower = steadier)
  const SAMPLE_MS = 100;     // one heatmap sample every 100 ms
  const SEND_MS = 3000;      // upload samples every 3 s
  const AWAY_MS = 2500;      // eyes missing this long = "looked away"
  const FRESH_MS = 600;      // a reading older than this doesn't count

  let mapping = cfg.mapping;
  let raw = null;            // last state from the server
  let point = null;          // smoothed [x, y], 0-1 of the window
  let pointAt = 0;
  let lastFaceAt = performance.now();
  let away = false;
  let mouseMode = false;
  let simulated = false;     // gaze.feed() used by tests
  let lastTick = performance.now();
  const totals = {};         // seconds looked at each zone during this visit
  let run = { zone: null, since: 0 };   // current continuous look at one zone
  let item = { el: null, since: 0 };    // current continuous look at one card / answer
  const listeners = {};
  const samples = [];
  const visit = Math.random().toString(36).slice(2, 8) + Date.now().toString(36);

  // ---------- small UI: gaze dot + status chip ----------
  const dot = document.createElement("div");
  dot.className = "gaze-dot";
  dot.hidden = true;
  document.body.appendChild(dot);
  let showDot = localStorage.getItem("skribble-gaze-dot") === "1";

  const chip = document.createElement("a");
  chip.className = "gaze-chip";
  chip.href = `/gaze/calibrate?player=${encodeURIComponent(cfg.player || "guest")}&next=${encodeURIComponent(location.pathname)}`;
  document.body.appendChild(chip);
  function setChip(kind, text) {
    chip.dataset.state = kind;
    chip.textContent = text;
  }
  setChip("off", "Eye tracking starting...");

  // ---------- helpers ----------
  const clamp = (n) => Math.min(1, Math.max(0, n));
  function emit(name, detail) { (listeners[name] || []).forEach((fn) => fn(detail)); }

  function toScreen(h, v) {
    const m = mapping, M = cfg.margin ?? 0.1;
    const fx = (h - m.h_left) / (m.h_right - m.h_left);
    const fy = (v - m.v_top) / (m.v_bottom - m.v_top);
    return [clamp(M + fx * (1 - 2 * M)), clamp(M + fy * (1 - 2 * M))];
  }

  function hit(x, y) {
    const el = document.elementFromPoint(x * innerWidth, y * innerHeight);
    const z = el?.closest("[data-gaze-zone]");
    return { zone: z ? z.dataset.gazeZone : "outside", item: el?.closest("[data-gaze-item]") || null };
  }

  function layout() {
    return [...document.querySelectorAll("[data-gaze-zone]")].map((el) => {
      const r = el.getBoundingClientRect();
      return { zone: el.dataset.gazeZone, label: el.dataset.gazeLabel || el.dataset.gazeZone,
               x: r.left / innerWidth, y: r.top / innerHeight, w: r.width / innerWidth, h: r.height / innerHeight };
    }).filter((z) => z.w > 0 && z.h > 0);
  }

  // "left", "up-right", "center"... from the on-screen point (thirds of the screen)
  function direction(p) {
    if (!p) return "center";
    const horiz = p[0] < 0.33 ? "left" : p[0] > 0.67 ? "right" : "";
    const vert = p[1] < 0.25 ? "up" : p[1] > 0.75 ? "down" : "";
    if (horiz && vert) return `${vert}-${horiz}`;
    return horiz || vert || "center";
  }

  // ---------- eyes found / lost ----------
  function faceSeen() {
    lastFaceAt = performance.now();
    if (away) { away = false; emit("back"); }
  }
  function faceMissing() {
    if (!away && performance.now() - lastFaceAt > AWAY_MS) { away = true; emit("away"); }
  }

  // ---------- a new point on screen ----------
  function setPoint(target) {
    point = point ? [point[0] + (target[0] - point[0]) * SMOOTH, point[1] + (target[1] - point[1]) * SMOOTH] : target;
    pointAt = performance.now();
    if (showDot) {
      dot.hidden = false;
      dot.style.left = `${point[0] * 100}vw`;
      dot.style.top = `${point[1] * 100}vh`;
    }
  }

  // Called by site_gestures.js with state.gaze
  function update(g) {
    raw = g || null;
    if (mouseMode || simulated) return;
    if (!g || !g.available) {
      setChip("off", g?.error ? "Eye tracking off" : "Eye tracking starting...");
      chip.title = g?.error || "";
      return;
    }
    if (!g.running) {
      // The camera loop isn't sending frames (camera off or hand tracking failed):
      // that's not the player looking away, so don't pause or nag.
      setChip("off", "Camera off");
      chip.title = "The webcam isn't running, so eye tracking can't see you.";
      lastFaceAt = performance.now();
      return;
    }
    if (g.face && g.h != null && g.v != null) {
      faceSeen();
      if (!g.blinking) setPoint(toScreen(g.h, g.v));
      const label = g.blinking ? "Blinking" : `Looking ${direction(point)}`;
      setChip(cfg.calibrated ? "on" : "warn", cfg.calibrated ? label : `${label} · Calibrate`);
    } else {
      faceMissing();
      dot.hidden = true;
      setChip("lost", away ? "Look at the screen" : "Looking for your eyes...");
    }
  }

  // ---------- 10x a second: zones, dwell, samples ----------
  setInterval(() => {
    const now = performance.now();
    const dt = Math.min((now - lastTick) / 1000, 0.3);
    lastTick = now;
    if (!point || now - pointAt > FRESH_MS) {
      run = { zone: null, since: now };
      item = { el: null, since: now };
      if (mouseMode || simulated || (raw?.available && raw?.running)) faceMissing();
      return;
    }
    const { zone, item: el } = hit(point[0], point[1]);
    totals[zone] = (totals[zone] || 0) + dt;
    if (run.zone !== zone) run = { zone, since: now };
    if (item.el !== el) {
      if (item.el) emit("item-leave", { el: item.el });
      item = { el, since: now };
    }
    emit("tick", { zone, item: el, x: point[0], y: point[1],
                   zoneSeconds: (now - run.since) / 1000, itemSeconds: (now - item.since) / 1000, totals });
    if (cfg.record) samples.push([+point[0].toFixed(4), +point[1].toFixed(4), zone, Date.now() / 1000]);
  }, SAMPLE_MS);

  // ---------- upload for the heatmap ----------
  function payload() {
    return JSON.stringify({ visit, player: cfg.player, page: cfg.page, condition: cfg.condition,
                            samples: samples.splice(0, samples.length), layout: layout(),
                            size: [innerWidth, innerHeight] });
  }
  setInterval(() => {
    if (!samples.length) return;
    fetch("/api/gaze/samples", { method: "POST", headers: { "Content-Type": "application/json" }, body: payload() })
      .catch(() => {});
  }, SEND_MS);
  window.addEventListener("pagehide", () => {
    if (samples.length) navigator.sendBeacon("/api/gaze/samples", new Blob([payload()], { type: "application/json" }));
  });

  // ---------- testing without a camera: mouse = eyes ----------
  function setMouseMode(on) {
    mouseMode = on;
    sessionStorage.setItem("skribble-gaze-mouse", on ? "1" : "0");
    setChip(on ? "test" : "off", on ? "Test mode: mouse = eyes" : "Eye tracking starting...");
  }
  document.addEventListener("mousemove", (e) => {
    if (!mouseMode) return;
    faceSeen();
    setPoint([e.clientX / innerWidth, e.clientY / innerHeight]);
    setChip("test", `Test mode · Looking ${direction(point)}`);
  });
  document.documentElement.addEventListener("mouseleave", () => {
    if (mouseMode) { point = null; dot.hidden = true; }   // mouse left the window = looked away
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.matches?.("input, textarea")) return;
    if (e.key === "G" && e.shiftKey) setMouseMode(!mouseMode);
    else if (e.key === "g") {
      showDot = !showDot;
      localStorage.setItem("skribble-gaze-dot", showDot ? "1" : "0");
      if (!showDot) dot.hidden = true;
    }
  });
  if (sessionStorage.getItem("skribble-gaze-mouse") === "1") setMouseMode(true);

  window.gaze = {
    config: cfg,
    update,
    raw: () => raw,
    point: () => point,
    isAway: () => away,
    totals: () => ({ ...totals }),
    on(name, fn) { (listeners[name] = listeners[name] || []).push(fn); },
    setMapping(m) { mapping = m; cfg.calibrated = true; },
    showDot(on) { showDot = on; if (!on) dot.hidden = true; },
    // tests / experiments: pretend the eyes are at (x, y), or gone (null)
    feed(x, y) { simulated = true; if (x == null) { point = null; } else { faceSeen(); setPoint([x, y]); } },
  };
})();
