// Eye calibration: the player looks at 5 dots; we record the eye ratios at each one.
// The server turns the 4 corners into this player's personal "ratio -> screen" mapping.
(function () {
  const root = document.getElementById("cal");
  const player = root.dataset.player;
  const intro = document.getElementById("cal-intro");
  const done = document.getElementById("cal-done");
  const dot = document.getElementById("cal-dot");
  const step = document.getElementById("cal-step");
  const status = document.getElementById("cal-status");
  const startBtn = document.getElementById("cal-start");

  const M = 0.1;   // same margin as the server (dots 10% in from the edges)
  const TARGETS = [
    ["center", 0.5, 0.5, "Look at the dot in the middle"],
    ["tl", M, M, "Now the top-left corner"],
    ["tr", 1 - M, M, "Top-right corner"],
    ["br", 1 - M, 1 - M, "Bottom-right corner"],
    ["bl", M, 1 - M, "Bottom-left corner"],
  ];
  const SETTLE_MS = 700;    // give the eyes time to move
  const COLLECT_MS = 1500;  // then record for this long
  const MIN_SAMPLES = 5;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  function setStatus(text, state) { status.textContent = text; status.dataset.state = state; }

  // ---- intro: wait until the eyes are visible ----
  const ready = setInterval(() => {
    const g = window.gaze?.raw();
    if (!g) return;
    if (!g.available) {
      setStatus(g.error || "Eye tracking isn't available on this laptop.", "error");
      startBtn.disabled = true;
    } else if (g.face) {
      setStatus("Eyes found ✓ You're ready.", "ok");
      startBtn.disabled = false;
    } else {
      setStatus("Looking for your eyes... face the camera.", "wait");
    }
  }, 300);

  async function collect(x, y) {
    dot.style.left = `${x * 100}vw`;
    dot.style.top = `${y * 100}vh`;
    dot.classList.remove("is-collecting");
    await sleep(SETTLE_MS);
    dot.classList.add("is-collecting");
    const hs = [], vs = [];
    const until = performance.now() + COLLECT_MS;
    while (performance.now() < until) {
      const g = window.gaze.raw();
      if (g && g.face && !g.blinking && g.h != null) { hs.push(g.h); vs.push(g.v); }
      await sleep(50);
    }
    if (hs.length < MIN_SAMPLES) return null;
    const median = (a) => a.slice().sort((p, q) => p - q)[Math.floor(a.length / 2)];
    return [median(hs), median(vs)];
  }

  async function run() {
    clearInterval(ready);
    intro.hidden = true;
    done.hidden = true;
    dot.hidden = false;
    step.hidden = false;
    window.gaze.showDot(false);
    const points = {};
    for (const [key, x, y, label] of TARGETS) {
      step.textContent = label;
      let p = await collect(x, y);
      if (!p) { step.textContent = `${label} (we lost your eyes, once more)`; p = await collect(x, y); }
      if (!p) return fail("We couldn't see your eyes clearly. Check the lighting and try again.");
      points[key] = p;
    }
    dot.hidden = true;
    step.textContent = "Saving...";
    const res = await fetch("/api/gaze/calibration", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ player, points }),
    });
    const data = await res.json();
    if (!res.ok) return fail(data.error || "Calibration failed. Try again.");
    window.gaze.setMapping(data.mapping);
    window.gaze.showDot(true);           // let them see it working
    step.hidden = true;
    done.hidden = false;
  }

  function fail(message) {
    dot.hidden = true;
    step.hidden = true;
    intro.hidden = false;
    setStatus(message, "error");
    startBtn.disabled = false;
  }

  startBtn.addEventListener("click", run);
  document.getElementById("cal-again").addEventListener("click", run);
  // leaving the page: hide the dot again unless the player turned it on themselves
  document.getElementById("cal-continue").addEventListener("click", () => {
    if (localStorage.getItem("skribble-gaze-dot") !== "1") window.gaze.showDot(false);
  });
})();
