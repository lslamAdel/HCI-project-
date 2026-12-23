// Tool detection: hold up a pen, pencil or eraser and the drawing tool changes.
// site_gestures.js polls /api/gestures/state; the "tool" part of it (from
// services/tool_service.py) comes here, like gaze.js and face.js.
(function () {
  if (!window.drawing) return;
  const badge = document.getElementById("cam-tool");
  const FORGET_AFTER_MS = 800;    // out of view this long, the same object counts as new
  const names = { pen: "Pen", pencil: "Pencil", eraser: "Eraser" };
  let followed = null;
  let lastSeenAt = 0;
  let holding = false;

  function show(text) {
    badge.hidden = !text;
    badge.textContent = text || "";
  }

  window.toolDetect = {
    // Gripping a pen looks like a Pinch or a Giza, so site_gestures.js ignores hand
    // gestures while this is true. Otherwise showing a tool would scribble or pause the game.
    isHolding: () => holding,
    update(state) {
      if (!state) return;
      holding = state.holding;
      if (!state.available) { show("Tool detection off"); badge.title = state.error || ""; return; }
      const now = performance.now();
      if (!state.seen) {
        if (now - lastSeenAt > FORGET_AFTER_MS) followed = null;
        show("");
        return;
      }
      lastSeenAt = now;
      show(`${names[state.seen]} ${Math.round(state.confidence * 100)}%`);
      // Only follow a *new* object, so choosing a tool by hand isn't undone while one is in view.
      if (state.seen === state.active && state.active !== followed) {
        followed = state.active;
        window.drawing.setTool(state.active);
      }
    },
  };
})();
