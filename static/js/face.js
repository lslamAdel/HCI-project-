// Face layer (Lab 6 + Lab 7): who is looking at the camera, and how they feel.
// site_gestures.js polls /api/gestures/state ~20x a second; the "face" part of it comes
// here. We show the mood in a small chip and tell emotion_adapt.js / face_login.js.
//
// Keys:  Shift+M = pretend the mood changed (testing without a camera: cycles the 4 moods)
(function () {
  const LABEL = {
    happy: "😊 Happy", upset: "😟 Upset", surprised: "😮 Surprised", neutral: "😐 Neutral",
  };
  const TEST_ORDER = ["neutral", "happy", "upset", "surprised"];

  let raw = null;
  let mood = null;
  let moodSince = performance.now();
  let simulated = null;      // mood forced by tests / Shift+M
  const listeners = {};
  function emit(name, detail) { (listeners[name] || []).forEach((fn) => fn(detail)); }

  const chip = document.createElement("div");
  chip.className = "face-chip";
  chip.setAttribute("role", "status");
  document.body.appendChild(chip);
  function setChip(kind, text, title) {
    chip.dataset.state = kind;
    chip.textContent = text;
    chip.title = title || "";
  }
  setChip("off", "Face starting...");

  function setMood(next) {
    if (next === mood) return;
    mood = next;
    moodSince = performance.now();
    emit("mood", { mood });
    if (mood) console.info(`[face] mood -> ${mood}`);
  }

  // Called by site_gestures.js with state.face
  function update(f) {
    raw = f || null;
    if (simulated) return;
    if (!f || !f.available) {
      setChip("off", "Face off", f?.error || "");
      setMood(null);
      return;
    }
    if (!f.running || !f.ready) {
      setChip("off", f.error ? "Face off" : "Face loading...", f.error || "The first start downloads a small model.");
      setMood(null);
    } else if (!f.face) {
      setChip("lost", "No face seen");
      setMood(null);
    } else if (!f.mood) {
      setChip("on", "Face detected", f.emotion_error || "");
      setMood(null);
    } else {
      setChip("on", LABEL[f.mood] || f.mood);
      setMood(f.mood);
    }
    emit("tick", { mood, moodSeconds: (performance.now() - moodSince) / 1000 });
  }

  // simulated moods keep ticking, so the adaptive rules can be tested without a camera
  setInterval(() => {
    if (simulated) emit("tick", { mood, moodSeconds: (performance.now() - moodSince) / 1000 });
  }, 100);

  function feed(next) {
    simulated = next;
    if (next) setChip("test", `Test · ${LABEL[next]}`);
    setMood(next || null);
  }

  document.addEventListener("keydown", (e) => {
    if (e.target.matches?.("input, textarea")) return;
    if (e.key === "M" && e.shiftKey) {
      const i = TEST_ORDER.indexOf(simulated || "");
      feed(TEST_ORDER[(i + 1) % TEST_ORDER.length]);
    }
  });

  window.face = {
    update,
    feed,
    raw: () => raw,
    mood: () => mood,
    identity: () => (simulated ? null : raw?.identity || null),
    on(name, fn) { (listeners[name] = listeners[name] || []).push(fn); },
  };
})();
