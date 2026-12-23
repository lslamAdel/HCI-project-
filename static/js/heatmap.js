// Gaze heatmap: draws every recorded gaze point as a soft blob, adds them up,
// then colours the result (blue = a little, red = a lot). Zone outlines show
// where each part of the page was.
(function () {
  const pageSel = document.getElementById("hm-page");
  const playerSel = document.getElementById("hm-player");
  const canvas = document.getElementById("hm-canvas");
  if (!canvas) return;
  const stage = document.getElementById("hm-stage");
  const zonesBody = document.getElementById("hm-zones");
  const note = document.getElementById("hm-note");
  const reportEl = document.getElementById("hm-report-data");
  const reportData = reportEl ? JSON.parse(reportEl.textContent) : null;

  // colour ramp: transparent -> blue -> green -> yellow -> red
  const ramp = (() => {
    const c = document.createElement("canvas");
    c.width = 256; c.height = 1;
    const g = c.getContext("2d");
    const grad = g.createLinearGradient(0, 0, 256, 0);
    grad.addColorStop(0.0, "rgba(0,0,255,0)");
    grad.addColorStop(0.25, "rgba(0,120,255,1)");
    grad.addColorStop(0.5, "rgba(0,200,120,1)");
    grad.addColorStop(0.75, "rgba(255,210,0,1)");
    grad.addColorStop(1.0, "rgba(230,30,30,1)");
    g.fillStyle = grad;
    g.fillRect(0, 0, 256, 1);
    return g.getImageData(0, 0, 256, 1).data;
  })();

  function draw(data) {
    const [sw, sh] = data.size[0] ? data.size : [1440, 900];
    const w = stage.clientWidth;
    const h = Math.round(w * sh / sw);
    canvas.width = w; canvas.height = h;
    stage.style.height = `${h}px`;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, w, h);

    // 1) heat: each point adds a faint radial blob
    const heat = document.createElement("canvas");
    heat.width = w; heat.height = h;
    const hc = heat.getContext("2d");
    const r = Math.max(18, w * 0.035);
    const alpha = Math.min(0.6, Math.max(0.03, 25 / Math.max(data.points.length, 1)));
    for (const [x, y] of data.points) {
      const px = x * w, py = y * h;
      const g = hc.createRadialGradient(px, py, 0, px, py, r);
      g.addColorStop(0, `rgba(0,0,0,${alpha})`);
      g.addColorStop(1, "rgba(0,0,0,0)");
      hc.fillStyle = g;
      hc.fillRect(px - r, py - r, r * 2, r * 2);
    }
    // 2) colour it by intensity
    const img = hc.getImageData(0, 0, w, h);
    const px = img.data;
    let max = 1;
    for (let i = 3; i < px.length; i += 4) if (px[i] > max) max = px[i];
    for (let i = 0; i < px.length; i += 4) {
      const a = px[i + 3];
      if (!a) continue;
      const k = Math.min(255, Math.round((a / max) * 255)) * 4;
      px[i] = ramp[k]; px[i + 1] = ramp[k + 1]; px[i + 2] = ramp[k + 2];
      px[i + 3] = Math.min(220, ramp[k + 3] * 0.85 + 30);
    }
    hc.putImageData(img, 0, 0);

    // 3) page areas (outlines + names), then the heat on top
    ctx.font = "700 12px Nunito, sans-serif";
    for (const z of data.layout) {
      const zx = z.x * w, zy = z.y * h, zw = z.w * w, zh = z.h * h;
      if ((data.hot || []).includes(z.zone)) {      // glow the areas that will be emphasised
        ctx.save();
        ctx.shadowColor = "rgba(132, 96, 214, 0.7)";
        ctx.shadowBlur = 18;
        ctx.strokeStyle = "rgba(132, 96, 214, 0.9)";
        ctx.lineWidth = 3;
        ctx.strokeRect(zx, zy, zw, zh);
        ctx.restore();
      }
      ctx.fillStyle = "rgba(132, 96, 214, 0.05)";
      ctx.fillRect(zx, zy, zw, zh);
      ctx.strokeStyle = "rgba(111, 76, 196, 0.55)";
      ctx.setLineDash([6, 4]);
      ctx.lineWidth = 1.5;
      ctx.strokeRect(zx + .5, zy + .5, zw - 1, zh - 1);
      ctx.setLineDash([]);
      ctx.fillStyle = "rgba(111, 76, 196, 0.9)";
      ctx.fillText(z.label, zx + 8, zy + 16);
    }
    ctx.drawImage(heat, 0, 0);

    // table
    zonesBody.innerHTML = "";
    const labels = Object.fromEntries(data.layout.map((z) => [z.zone, z.label]));
    for (const z of data.zones) {
      const tr = document.createElement("tr");
      const hot = (data.hot || []).includes(z.zone) ? '<span class="hm-hot" title="Shown bigger and clearer for this player next time">✨ emphasised next time</span>' : "";
      tr.innerHTML = `<td>${labels[z.zone] || z.zone}${hot}</td><td>${z.seconds}</td>
        <td><span class="hm-bar"><i style="width:${z.percent}%"></i></span>${z.percent}%</td>`;
      zonesBody.appendChild(tr);
    }
    const secs = (data.points.length * 0.1).toFixed(1);
    note.textContent = `${data.points.length} gaze samples (${secs} s of looking) on "${pageSel.selectedOptions[0].textContent}"${playerSel.value ? ` by ${playerSel.value}` : ""}.`;
  }

  let last = null;
  async function load() {
    if (reportData) {
      last = reportData[pageSel.value]?.[playerSel.value] || {
        points: [], zones: [], layout: [], size: [1440, 900], hot: [],
      };
      draw(last);
      return;
    }
    const q = new URLSearchParams({ page: pageSel.value, player: playerSel.value });
    const res = await fetch(`/api/gaze/heatmap?${q}`, { cache: "no-store" });
    last = await res.json();
    draw(last);
  }
  pageSel.addEventListener("change", load);
  playerSel.addEventListener("change", load);
  new ResizeObserver(() => last && draw(last)).observe(stage);
  load();
})();
