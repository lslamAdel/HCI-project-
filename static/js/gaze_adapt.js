// Adaptive interface: the game changes depending on WHERE the player is looking.
// Each rule only runs on the page that has the matching elements.
//
//  1. Looked away  -> Drawing: auto-pause so no time is lost.  Other pages: "look at the screen" banner.
//  2. Gesture guide -> Keeps checking it? It grows and stays open next round (novice).
//                      Never looks at it? It folds away to give the canvas room (expert).
//  3. Timer         -> Under 10 s and the player hasn't glanced at it? It grows and warns them.
//  4. Guessing      -> Staring at the drawing but not at the answers? The answers gently pulse.
//  5. Cards/answers -> The one you look at gets a soft highlight, so a pinch confirms it.
//  6. Attention memory -> Areas you stared at a lot last time on this screen come back
//                      bigger, with clearer text and a soft glow (decided by the server
//                      from your last 3 visits; fades away once you stop staring).
(function () {
  if (!window.gaze) return;
  const player = gaze.config.player || "guest";
  const $ = (sel) => document.querySelector(sel);

  // Every adaptation is logged in the console, handy for the demo and the report.
  function note(text) { console.info(`[gaze adapt] ${text}`); }

  // ---------- 1. Looked away ----------
  const banner = document.createElement("div");
  banner.className = "gaze-banner";
  banner.hidden = true;
  banner.setAttribute("role", "status");
  document.body.appendChild(banner);

  const pauseDialog = $("#pause-dialog");
  const pauseText = pauseDialog?.querySelector(".modal-text");
  const normalPauseText = pauseText?.textContent;
  let pausedByGaze = false;

  function drawingActive() {
    const wrap = $("#canvas-wrap");
    return wrap && !wrap.classList.contains("is-locked") && !pauseDialog?.open
      && !document.querySelector("dialog[open]");
  }

  gaze.on("away", () => {
    if (drawingActive() && window.game) {
      pausedByGaze = true;
      if (pauseText) pauseText.textContent = "We couldn't see your eyes, so we paused the clock for you. Look back at the screen and press Resume (or open your palm).";
      game.pause();
      note("player looked away -> game paused");
    } else {
      banner.textContent = "👀 Look back at the screen, we can't see your eyes";
      banner.hidden = false;
      note("player looked away -> reminder banner");
    }
  });
  gaze.on("back", () => {
    banner.hidden = true;
    if (pausedByGaze && pauseText) pauseText.textContent = "Welcome back! Press Resume (or open your palm) when you're ready.";
  });
  if (window.game?.on) game.on("resume", () => {
    if (pausedByGaze && pauseText) pauseText.textContent = normalPauseText;
    pausedByGaze = false;
  });

  // ---------- 2. Gesture guide: novice vs expert ----------
  const guide = $(".guide-card");
  const NOVICE_KEY = `skribble-guide-novice-${player}`;
  let guideState = "normal";
  function setGuide(state, why) {
    if (!guide || guideState === state) return;
    guideState = state;
    document.body.classList.toggle("gaze-guide-big", state === "big");
    document.body.classList.toggle("gaze-guide-folded", state === "folded");
    if (state === "big") localStorage.setItem(NOVICE_KEY, "1");
    note(`gesture guide -> ${state} (${why})`);
  }
  if (guide) {
    // context: a player who needed the guide last round starts with it big
    if (localStorage.getItem(NOVICE_KEY) === "1") setGuide("big", "needed it last round");
    const guideTitle = guide.querySelector(".guide-title");
    if (guideTitle) guideTitle.addEventListener("click", () => setGuide("normal", "opened by hand"));
  }
  const pageStart = performance.now();

  // ---------- 3. Timer warning ----------
  const timer = $("#timer");
  let lastTimerLook = performance.now();

  // ---------- 4. Guessing nudge ----------
  const answers = $("#answers");
  const answersPanel = $(".answers-panel");
  const prompt = document.querySelector(".box-prompt p");
  const normalPrompt = prompt?.innerHTML;
  let nudged = false;

  // ---------- 5. Soft highlight on the card / answer being looked at ----------
  let focused = null;
  function setFocus(el) {
    if (focused === el) return;
    focused?.classList.remove("gaze-focus");
    focused = el;
    focused?.classList.add("gaze-focus");
  }
  gaze.on("item-leave", () => setFocus(null));

  // ---------- 6. Attention memory ----------
  (gaze.config.hot_zones || []).forEach(({ zone, level, share }, i) => {
    document.querySelectorAll(`[data-gaze-zone="${zone}"]`).forEach((el) => {
      el.classList.add("gaze-hot", `gaze-hot-${level}`);
      if (i === 0) {   // one small tag, on the most-looked-at area only
        const tag = document.createElement("span");
        tag.className = "gaze-hot-tag";
        tag.textContent = "👁 Made clearer for you";
        el.appendChild(tag);
        setTimeout(() => tag.remove(), 6500);
      }
    });
    note(`attention memory: you looked at "${zone}" ${Math.round(share * 100)}% of the time last time -> made bigger / clearer (level ${level})`);
  });

  // ---------- run the rules 10x a second ----------
  gaze.on("tick", ({ zone, item, zoneSeconds, itemSeconds, totals }) => {
    const t = (z) => totals[z] || 0;

    // 2. guide
    if (guide) {
      if (guideState !== "big" && t("guide") >= 2.5) setGuide("big", "looked at it for 2.5 s");
      else if (guideState === "normal" && t("guide") < 0.3 && performance.now() - pageStart > 25000)
        setGuide("folded", "never looked at it in 25 s");
      else if (guideState === "folded" && zone === "guide" && zoneSeconds >= 1) setGuide("normal", "looked at the folded guide");
    }

    // 3. timer
    if (timer) {
      if (zone === "timer") lastTimerLook = performance.now();
      const alert = timer.classList.contains("is-low") && performance.now() - lastTimerLook > 4000;
      if (alert !== timer.classList.contains("gaze-timer-alert")) {
        timer.classList.toggle("gaze-timer-alert", alert);
        if (alert) note("time is running out and the player hasn't seen the timer -> timer enlarged");
      }
    }

    // 4. guessing nudge
    if (answers && !answers.classList.contains("is-locked")) {
      const stuck = zone === "drawing" && zoneSeconds >= 6 && t("answers") < 0.5;
      if (stuck && !nudged) {
        nudged = true;
        answersPanel?.classList.add("gaze-nudge");
        if (prompt) prompt.innerHTML = "Ready when you are! Look at an answer,<br>then pinch to choose it.";
        note("staring at the drawing, never at the answers -> answers nudged");
      }
      if (nudged && zone === "answers") {
        answersPanel?.classList.remove("gaze-nudge");
        if (prompt) prompt.innerHTML = normalPrompt;
        nudged = false;
      }
    }

    // 5. focus highlight
    const pickable = item && !item.disabled && !item.closest(".is-locked") && !item.querySelector("input:disabled");
    setFocus(pickable && itemSeconds >= 0.8 ? item : null);
  });
})();
