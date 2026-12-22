// Face ID sign-in (login page): when the camera recognises a saved face, count down
// 2.5 s (can be cancelled) and sign in. The SERVER checks the face again before it signs anyone in.
(function () {
  const COUNTDOWN_MS = 2500;
  const panel = document.getElementById("face-found");
  if (!panel) return;
  const nameEl = document.getElementById("face-found-name");
  const avatar = document.getElementById("face-found-avatar");
  const progress = document.getElementById("face-progress");
  const status = document.getElementById("face-status");
  const form = document.getElementById("face-form");

  let pending = null, timer = null, dismissed = null, signingIn = false;

  function stop() {
    clearTimeout(timer);
    pending = null;
    panel.hidden = true;
    progress.style.transition = "none";
    progress.style.width = "0";
  }

  function start(name) {
    pending = name;
    nameEl.textContent = `Hi ${name}! I recognise your face.`;
    avatar.textContent = name[0];
    panel.hidden = false;
    requestAnimationFrame(() => requestAnimationFrame(() => {
      progress.style.transition = `width ${COUNTDOWN_MS}ms linear`;
      progress.style.width = "100%";
    }));
    timer = setTimeout(() => { signingIn = true; form.submit(); }, COUNTDOWN_MS);
  }

  document.getElementById("face-cancel").addEventListener("click", () => {
    dismissed = pending;
    stop();
    status.textContent = "Face sign-in cancelled.";
  });

  setInterval(() => {
    if (signingIn) return;
    const raw = window.face?.raw();
    if (!raw || !raw.available) { status.textContent = "Face ID isn't available on this laptop."; return; }
    if (!raw.ready) { status.textContent = "Face ID is starting..."; return; }
    if (!raw.enrolled.length) {
      status.textContent = "No saved faces yet. Sign in with your phone, then save your face.";
      return;
    }
    const who = raw.identity;
    if (!who) {
      if (pending) stop();
      dismissed = null;
      status.textContent = raw.face ? "Looking at your face..." : "Look at the camera to sign in.";
    } else if (who !== dismissed && pending !== who) {
      stop();
      start(who);
      status.textContent = "Face recognised!";
    }
  }, 400);

  window.addEventListener("pageshow", () => { signingIn = false; });
})();
