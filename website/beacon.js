// Lumida hero: a lighthouse beam that reads your data.
//
// The whole of a table lies spread out in the dark, too faint to read. A lamp turns slowly
// in the middle of it, and wherever its beam passes the values light up and fade again,
// like phosphor. One value is wrong. When the beam reaches it, the beam slows, the value
// burns amber, and the hero says what Lumida found. Drawn on a 2D canvas, no libraries.
//
// window.LumidaBeacon.create(canvas, { copy, found, mono }) returns { layout, draw, still }.
// draw(now) paints one frame for a time in milliseconds; the caller runs the animation loop.
(() => {
  "use strict";

  const TAU = Math.PI * 2;
  const BEAM = 0.12; // the beam's half width in radians, where its light falls to about a third
  const TURN = 15000; // one full turn, in milliseconds, before slowing for the find
  const WRONG = "Ana@shop.example";

  // A small seeded random number generator, so the table is the same on every visit.
  const seeded = (seed) => () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };

  const NAMES = ["ana", "jonas", "mei", "lucas", "amara", "noah", "priya", "elif", "mateo", "sofia", "kenji", "lea", "omar", "ines", "ravi", "hana", "theo", "zara"];
  const COLUMNS = [
    { width: 64, make: (r) => `#${10400 + Math.floor(r() * 900)}` },
    { width: 150, email: true, make: (r) => `${NAMES[Math.floor(r() * NAMES.length)]}${r() < 0.4 ? Math.floor(r() * 90) : ""}@shop.example` },
    { width: 34, make: (r) => ["DE", "US", "FR", "IN", "JP", "BR", "GB", "NL"][Math.floor(r() * 8)] },
    { width: 76, make: (r) => ["shipped", "paid", "pending", "shipped", "paid", "refunded"][Math.floor(r() * 6)] },
    { width: 70, make: (r) => (12 + r() * 480).toFixed(2) },
    { width: 92, make: (r) => `2026-${r() < 0.5 ? 11 : 12}-${String(1 + Math.floor(r() * 28)).padStart(2, "0")}` },
    { width: 52, make: (r) => (r() < 0.06 ? "null" : String(10000 + Math.floor(r() * 89999))) },
  ];

  function create(canvas, options = {}) {
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    const mono = options.mono || "JetBrains Mono, ui-monospace, monospace";
    const base = document.createElement("canvas"); // the faint table, drawn once per layout
    const baseCtx = base.getContext("2d");
    const motes = [];
    let tokens = [];
    let wrong = null;
    let lamp = { x: 0, y: 0 };
    let width = 0;
    let height = 0;
    let ratio = 1;
    let quiet = null; // the area behind the headline, where the light is kept low
    let phi = -Math.PI / 2;
    let last = null;
    let beamFill = null;
    let reach = 0;

    // How strongly the beam at angle phi lights a point at angle a and distance d.
    const lightAt = (a, d, beam) => {
      let off = a - beam;
      off -= TAU * Math.round(off / TAU);
      const x = off / BEAM;
      return Math.exp(-x * x) * (1 / (1 + d / 900));
    };

    // Kept low behind the headline so it stays easy to read: 0.18 at the centre of the copy.
    const calm = (x, y) => {
      if (!quiet) return 1;
      const dx = (x - quiet.x) / quiet.rx;
      const dy = (y - quiet.y) / quiet.ry;
      const d = dx * dx + dy * dy;
      return d >= 1 ? 1 : 0.18 + 0.82 * d * d;
    };

    function layout() {
      ratio = Math.min(window.devicePixelRatio || 1, 2);
      width = canvas.clientWidth || canvas.width;
      height = canvas.clientHeight || canvas.height;
      for (const c of [canvas, base]) {
        c.width = Math.round(width * ratio);
        c.height = Math.round(height * ratio);
      }
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      baseCtx.setTransform(ratio, 0, 0, ratio, 0, 0);

      const small = width < 640;
      const size = small ? 10 : 11.5;
      const row = small ? 20 : 23;
      const scale = small ? 0.82 : 1;
      const copy = options.copy;
      const copyTop = copy ? copy.offsetTop : height * 0.2;
      const copyBottom = copy ? copy.offsetTop + copy.offsetHeight : height * 0.5;
      const overlap = small ? 120 : 170; // the product picture rises over the bottom of the hero
      lamp = { x: width / 2, y: Math.round(copyBottom + Math.max(60, (height - overlap - copyBottom) * 0.5)) };
      quiet = { x: width / 2, y: (copyTop + copyBottom) / 2, rx: Math.min(width * 0.46, 620), ry: (copyBottom - copyTop) * 0.72 };

      const r = seeded(48213);
      tokens = [];
      for (let y = 18, line = 0; y < height + row; y += row, line++) {
        let x = -((line * 37) % 140); // each row starts a little further along, like a long table
        let c = Math.floor(r() * COLUMNS.length);
        while (x < width + 40) {
          const col = COLUMNS[c % COLUMNS.length];
          const text = col.make(r);
          const dx = x - lamp.x;
          const dy = y - lamp.y;
          tokens.push({ x, y, text, email: !!col.email, angle: Math.atan2(dy, dx), dist: Math.hypot(dx, dy), glow: 0, calm: calm(x + 30, y) });
          x += col.width * scale + 22;
          c++;
        }
      }

      // The wrong value: an email, up and to the right of the lamp, clear of the headline.
      const target = { x: width * (small ? 0.62 : 0.76), y: lamp.y - (small ? 70 : 110) };
      wrong = null;
      let best = Infinity;
      for (const t of tokens) {
        if (!t.email) continue;
        const score = Math.hypot(t.x - target.x, (t.y - target.y) * 2) + (t.calm < 0.99 ? 1e4 : 0);
        if (score < best) { best = score; wrong = t; }
      }
      if (wrong) wrong.text = WRONG;

      reach = Math.hypot(width, height);
      beamFill = ctx.createRadialGradient(lamp.x, lamp.y, 0, lamp.x, lamp.y, reach);
      beamFill.addColorStop(0, "rgba(255, 228, 185, 1)");
      beamFill.addColorStop(0.07, "rgba(245, 185, 100, 0.75)");
      beamFill.addColorStop(0.45, "rgba(245, 158, 11, 0.22)");
      beamFill.addColorStop(1, "rgba(245, 158, 11, 0)");

      baseCtx.clearRect(0, 0, width, height);
      baseCtx.font = `400 ${size}px ${mono}`;
      baseCtx.textBaseline = "middle";
      for (const t of tokens) {
        // Darkest at the top and the edges, so the table reads as something deep in the night.
        const edge = Math.min(1, t.y / (height * 0.55)) * Math.min(1, Math.min(t.x + 80, width - t.x) / (width * 0.22));
        baseCtx.fillStyle = `rgba(255,255,255,${(0.034 * t.calm * Math.max(0.25, edge)).toFixed(3)})`;
        baseCtx.fillText(t.text, t.x, t.y);
      }
      ctx.font = baseCtx.font;
      ctx.textBaseline = "middle";

      motes.length = 0;
      const m = seeded(7);
      for (let i = 0; i < (small ? 70 : 140); i++) {
        motes.push({ x: m() * width, y: m() * height, vx: (m() - 0.5) * 0.012, vy: -0.004 - m() * 0.01, s: 0.5 + m() * 1.3 });
      }
      if (options.found && wrong) {
        // The caption sits above the lit value with a hairline down to it. Near the right edge it
        // shifts left, and the hairline moves with it so it still lands on the value.
        const capWidth = Math.min(options.found.offsetWidth || 300, width - 32);
        const left = Math.max(16, Math.min(wrong.x - 8, width - 16 - capWidth));
        options.found.style.left = `${Math.round(left)}px`;
        options.found.style.top = `${Math.round(wrong.y - 12)}px`;
        options.found.style.setProperty("--stem", `${Math.round(wrong.x + 10 - left)}px`);
      }
      last = null;
    }

    // The beam turns at an even pace, slowing almost to a stop as it passes the wrong value.
    function advance(now) {
      const dt = last === null ? 16 : Math.min(64, now - last);
      last = now;
      let off = wrong ? wrong.angle - phi : 1;
      off -= TAU * Math.round(off / TAU);
      const slow = wrong ? 0.88 * Math.exp(-((off / 0.16) ** 2)) : 0;
      phi += (TAU / TURN) * dt * (1 - slow);
      return dt;
    }

    function paint(dt, hold) {
      ctx.clearRect(0, 0, width, height);
      ctx.drawImage(base, 0, 0, width, height);

      // Atmosphere, then the beam: thin slices whose brightness follows the beam's soft
      // profile, so it has no hard edges, all added as light.
      ctx.save();
      ctx.globalCompositeOperation = "lighter";
      ctx.fillStyle = beamFill;
      for (const [spread, strength, slices] of [[BEAM * 3.4, 0.05, 14], [BEAM, 0.28, 24]]) {
        const step = (spread * 2.6) / slices;
        for (let k = 0; k < slices; k++) {
          const o = -spread * 1.3 + step * (k + 0.5);
          ctx.globalAlpha = strength * Math.exp(-((o / spread) ** 2));
          ctx.beginPath();
          ctx.moveTo(lamp.x, lamp.y);
          ctx.arc(lamp.x, lamp.y, reach, phi + o - step * 0.56, phi + o + step * 0.56);
          ctx.closePath();
          ctx.fill();
        }
      }
      ctx.globalAlpha = 1;

      // Dust in the beam: only visible where the light falls on it.
      for (const p of motes) {
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        if (p.y < -4) { p.y = height + 4; }
        if (p.x < -4) p.x = width + 4; else if (p.x > width + 4) p.x = -4;
        const dx = p.x - lamp.x;
        const dy = p.y - lamp.y;
        const l = lightAt(Math.atan2(dy, dx), Math.hypot(dx, dy), phi) * calm(p.x, p.y);
        if (l < 0.05) continue;
        ctx.fillStyle = `rgba(255, 236, 205, ${(l * 0.55).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.s, 0, TAU);
        ctx.fill();
      }
      ctx.restore();

      // The values the light is reading, with a fading afterglow where it has just been.
      const decay = Math.exp(-dt / 900);
      for (const t of tokens) {
        const l = lightAt(t.angle, t.dist, phi);
        t.glow = Math.max(l, t.glow * decay);
        if (t === wrong || t.glow < 0.03) continue;
        const a = Math.min(0.92, t.glow * 0.95) * t.calm;
        const warm = Math.min(1, l * 1.4);
        const g = Math.round(236 - 40 * warm);
        const b = Math.round(225 - 95 * warm);
        ctx.fillStyle = `rgba(255, ${g}, ${b}, ${a.toFixed(3)})`;
        ctx.fillText(t.text, t.x, t.y);
      }

      // The wrong value: once the light has found it, it keeps burning for a while.
      let on = false;
      if (wrong) {
        on = hold || wrong.glow > 0.3;
        if (on) {
          const w = ctx.measureText(wrong.text).width;
          const cx = wrong.x + w / 2;
          ctx.save();
          ctx.globalCompositeOperation = "lighter";
          const halo = ctx.createRadialGradient(cx, wrong.y, 0, cx, wrong.y, w);
          halo.addColorStop(0, "rgba(245, 158, 11, 0.28)");
          halo.addColorStop(1, "rgba(245, 158, 11, 0)");
          ctx.fillStyle = halo;
          ctx.fillRect(cx - w, wrong.y - w, w * 2, w * 2);
          ctx.restore();
          ctx.strokeStyle = "rgba(245, 208, 169, 0.55)";
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.roundRect ? ctx.roundRect(wrong.x - 8, wrong.y - 12, w + 16, 24, 7) : ctx.rect(wrong.x - 8, wrong.y - 12, w + 16, 24);
          ctx.stroke();
          ctx.fillStyle = "#fff4e0";
        } else {
          ctx.fillStyle = `rgba(255,255,255,${(0.05 + wrong.glow * 0.8).toFixed(3)})`;
        }
        ctx.fillText(wrong.text, wrong.x, wrong.y);
      }
      if (options.found) options.found.classList.toggle("is-on", on);

      // The lamp: a bright point, a soft bloom, a long thin flare, and a ring of lens ticks
      // that turns with the beam.
      ctx.save();
      ctx.globalCompositeOperation = "lighter";
      const bloom = ctx.createRadialGradient(lamp.x, lamp.y, 0, lamp.x, lamp.y, 90);
      bloom.addColorStop(0, "rgba(255, 244, 224, 0.9)");
      bloom.addColorStop(0.06, "rgba(255, 214, 150, 0.6)");
      bloom.addColorStop(0.3, "rgba(245, 158, 11, 0.12)");
      bloom.addColorStop(1, "rgba(245, 158, 11, 0)");
      ctx.fillStyle = bloom;
      ctx.fillRect(lamp.x - 90, lamp.y - 90, 180, 180);
      const flare = ctx.createLinearGradient(lamp.x - 260, 0, lamp.x + 260, 0);
      flare.addColorStop(0, "rgba(245, 190, 110, 0)");
      flare.addColorStop(0.5, "rgba(255, 230, 190, 0.5)");
      flare.addColorStop(1, "rgba(245, 190, 110, 0)");
      ctx.fillStyle = flare;
      ctx.fillRect(lamp.x - 260, lamp.y - 0.75, 520, 1.5);
      ctx.restore();

      ctx.save();
      ctx.translate(lamp.x, lamp.y);
      ctx.rotate(phi);
      ctx.strokeStyle = "rgba(245, 208, 169, 0.22)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(0, 0, 22, 0, TAU);
      ctx.stroke();
      for (let i = 0; i < 36; i++) {
        const a = (i / 36) * TAU;
        const long = i % 9 === 0;
        ctx.strokeStyle = long ? "rgba(245, 208, 169, 0.5)" : "rgba(245, 208, 169, 0.16)";
        ctx.beginPath();
        ctx.moveTo(Math.cos(a) * 26, Math.sin(a) * 26);
        ctx.lineTo(Math.cos(a) * (long ? 34 : 29), Math.sin(a) * (long ? 34 : 29));
        ctx.stroke();
      }
      ctx.fillStyle = "#fffaf0";
      ctx.beginPath();
      ctx.arc(0, 0, 2.4, 0, TAU);
      ctx.fill();
      ctx.restore();
    }

    return {
      layout,
      draw(now) { paint(advance(now), false); },
      // Reduced motion: one still picture, the beam resting on the wrong value.
      still() {
        if (wrong) phi = wrong.angle;
        for (const t of tokens) t.glow = 0;
        paint(16, true);
      },
      get angle() { return phi; },
    };
  }

  window.LumidaBeacon = { create };
})();
