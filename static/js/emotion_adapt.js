// Adaptive interface: the game changes depending on HOW the player feels (facial expression).
//
//  1. Drawing: looks upset for 3 s -> offers 15 extra seconds (once per round),
//     and opens a bigger gesture guide with a short tip.
//  2. Guessing, right answer: looks happy -> a little celebration.
//  3. Guessing, wrong answer: looks upset -> an encouraging message.
(function () {
  if (!window.face) return;
  const $ = (sel) => document.querySelector(sel);
  function note(text) { console.info(`[face adapt] ${text}`); }

  // small message / offer at the top of the screen
  const toast = document.createElement("div");
  toast.className = "face-toast";
  toast.hidden = true;
  toast.setAttribute("role", "status");
  document.body.appendChild(toast);
  let hideTimer = null;
  function show(html, ms) {
    toast.innerHTML = html;
    toast.hidden = false;
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => { toast.hidden = true; }, ms);
  }

  // ---------- 1. Drawing: offer extra time ----------
  const timer = $("#timer");
  let offered = false;
  async function takeExtraTime() {
    toast.hidden = true;
    try {
      const res = await fetch("/api/game/extra-time", { method: "POST" });
      const data = await res.json();
      if (data.added && window.drawing?.addTime) {
        window.drawing.addTime(data.added);
        show(`⏱ +${data.added} seconds. Take your time!`, 3000);
        note(`extra time granted (+${data.added} s)`);
      }
    } catch { /* offline: just keep playing */ }
  }

  // the interface itself changes: bigger gesture guide + a tip, until the round ends
  function showHelp() {
    const guide = $(".guide-card");
    if (!guide) return;
    const tip = document.createElement("p");
    tip.className = "face-tip";
    tip.textContent = "Tip: start with one big, simple shape. Made a mistake? Use Undo.";
    guide.insertBefore(tip, guide.querySelector(".guide-item"));
    document.body.classList.add("face-help");
    note("player looks upset while drawing -> bigger gesture guide + tip");
  }

  // ---------- 2 + 3. Guessing: react to the result ----------
  const box = $("#guess-box");
  let reacted = false;

  face.on("tick", ({ mood, moodSeconds }) => {
    if (timer && !offered && mood === "upset" && moodSeconds >= 3
        && !document.querySelector("dialog[open]") && !$("#canvas-wrap")?.classList.contains("is-locked")) {
      offered = true;
      showHelp();
      show(`😟 Looks tricky! <button class="face-toast-btn gesture-target" type="button" id="face-extra">Add 15 seconds</button>`, 10000);
      $("#face-extra").addEventListener("click", takeExtraTime);
      note("player looks upset while drawing -> offered extra time");
    }

    if (box && !reacted) {
      if (box.classList.contains("is-correct") && mood === "happy" && moodSeconds >= 0.5) {
        reacted = true;
        box.classList.add("mood-party");
        show("🎉 You look thrilled! Great guess!", 4000);
        note("correct answer + happy face -> celebration");
      } else if (box.classList.contains("is-wrong") && mood === "upset" && moodSeconds >= 1) {
        reacted = true;
        show("💪 Shake it off! The next one is yours.", 4000);
        note("wrong answer + upset face -> encouragement");
      }
    }
  });
})();