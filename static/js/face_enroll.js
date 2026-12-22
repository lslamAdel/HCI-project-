// Save my face: the player looks at the camera, the server takes 5 photos and keeps the face "fingerprint".
(function () {
  const root = document.getElementById("enroll");
  if (!root) return;
  const player = root.dataset.player;
  const csrfHeaders = { "X-CSRF-Token": root.dataset.csrfToken };
  const startBtn = document.getElementById("enroll-start");
  const forgetBtn = document.getElementById("enroll-forget");
  const status = document.getElementById("enroll-status");
  const bar = document.getElementById("enroll-bar");
  const done = document.getElementById("enroll-done");
  let started = false;

  function say(text, state) { status.textContent = text; status.dataset.state = state || ""; }

  startBtn.addEventListener("click", async () => {
    startBtn.disabled = true;
    const res = await fetch("/api/face/enroll", { method: "POST", headers: csrfHeaders });
    if (!res.ok) { say((await res.json()).error || "Could not start.", "error"); startBtn.disabled = false; return; }
    started = true;
    say("Look at the camera and hold still...", "wait");
  });

  forgetBtn.addEventListener("click", async () => {
    await fetch("/api/face/forget", { method: "POST", headers: csrfHeaders });
    say("Your saved face was deleted.", "");
    done.hidden = true;
  });

  setInterval(() => {
    const raw = window.face?.raw();
    if (!raw) return;
    if (!raw.available) { say(raw.error || "Face ID isn't available on this laptop.", "error"); startBtn.disabled = true; return; }
    if (!raw.ready) { say("Face ID is starting (the first time takes a little while)...", "wait"); startBtn.disabled = true; return; }
    if (raw.enrolling) {
      bar.style.width = `${(100 * raw.enrolling.done) / raw.enrolling.total}%`;
      say(`Saving your face... ${raw.enrolling.done} of ${raw.enrolling.total}. Look at the camera, alone in the picture.`, "wait");
      return;
    }
    if (started) {
      started = false;
      bar.style.width = "100%";
      say("Saved ✓ Next time you can sign in with your face.", "ok");
      done.hidden = false;
      startBtn.disabled = false;
      return;
    }
    if (!startBtn.dataset.touched) {
      startBtn.disabled = false;
      const has = raw.enrolled.includes(player);
      startBtn.textContent = has ? "Save my face again" : "Save my face";
      if (has) say("Your face is already saved ✓", "ok");
      else say(raw.face ? "Ready. Press the button." : "Face the camera, then press the button.", "");
    }
  }, 300);
})();
