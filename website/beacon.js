// Lumida hero: a lighthouse beam that reads your data.
//
// The whole of a table lies spread out in the dark, too faint to read. A lighthouse stands in
// the middle of it, and wherever its beam passes the values light up and fade again, like
// phosphor. The beam sweeps the sky over the tower and dims as it turns behind it. One value is wrong. When the beam reaches it, the beam slows, the value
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
    const tower = document.createElement("canvas"); // the lighthouse, drawn once per layout
    const towerCtx = tower.getContext("2d");
    let unit = 3; // the lighthouse's size: one hundredth of its height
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

    // The beam turns in a circle around the lantern. Pointing down, it is behind the tower and
    // under the horizon, so it fades to almost nothing there.
    const facing = (beam) => {
      const s = Math.sin(beam);
      const k = Math.min(1, Math.max(0, (s + 0.05) / 0.5));
      return 1 - 0.93 * k * k * (3 - 2 * k);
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
      for (const c of [canvas, base, tower]) {
        c.width = Math.round(width * ratio);
        c.height = Math.round(height * ratio);
      }
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      baseCtx.setTransform(ratio, 0, 0, ratio, 0, 0);
      towerCtx.setTransform(ratio, 0, 0, ratio, 0, 0);

      const small = width < 640;
      const size = small ? 10 : 11.5;
      const row = small ? 20 : 23;
      const scale = small ? 0.82 : 1;
      const copy = options.copy;
      const copyTop = copy ? copy.offsetTop : height * 0.2;
      const copyBottom = copy ? copy.offsetTop + copy.offsetHeight : height * 0.5;
      const overlap = small ? 120 : 170; // the product picture rises over the bottom of the hero
      lamp = { x: width / 2, y: Math.round(copyBottom + Math.max(small ? 70 : 84, (height - overlap - copyBottom) * 0.42)) };
      unit = Math.max(1.6, Math.min(small ? 2.7 : 3.5, (height - lamp.y) / 88));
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

      towerCtx.clearRect(0, 0, width, height);
      drawTower(towerCtx, lamp.x, lamp.y, unit);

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

    // The lighthouse, in the logo's colours: a white tower with graphite bands, a gallery, a
    // glass lantern and a dark dome, on a rock. Shaded as a cylinder, lit from above by its own
    // lantern. u is one hundredth of the tower's height; y is the centre of the lantern.
    function drawTower(c, x, y, u) {
      const at = (dy) => y + dy * u;
      const body = (top, bottom, halfTop, halfBottom) => {
        c.beginPath();
        c.moveTo(x - halfTop * u, at(top));
        c.lineTo(x + halfTop * u, at(top));
        c.lineTo(x + halfBottom * u, at(bottom));
        c.lineTo(x - halfBottom * u, at(bottom));
        c.closePath();
      };
      const round = (half, alpha = 1) => {
        const g = c.createLinearGradient(x - half * u, 0, x + half * u, 0);
        g.addColorStop(0, `rgba(0,0,0,${0.62 * alpha})`);
        g.addColorStop(0.32, `rgba(255,255,255,${0.1 * alpha})`);
        g.addColorStop(0.55, `rgba(0,0,0,${0.08 * alpha})`);
        g.addColorStop(1, `rgba(0,0,0,${0.78 * alpha})`);
        return g;
      };
      const WHITE = "#d8d5ce";
      const BAND = "#26262c";
      const METAL = "#1c1c21";

      // The rock, and a soft pool of light where the lantern falls on it.
      c.beginPath();
      c.moveTo(x - 40 * u, at(98));
      c.bezierCurveTo(x - 30 * u, at(88), x - 22 * u, at(86), x - 15 * u, at(84));
      c.lineTo(x + 15 * u, at(84));
      c.bezierCurveTo(x + 24 * u, at(85), x + 31 * u, at(89), x + 42 * u, at(98));
      c.closePath();
      const rock = c.createLinearGradient(0, at(84), 0, at(98));
      rock.addColorStop(0, "#1a1a1e");
      rock.addColorStop(1, "#0b0b0d");
      c.fillStyle = rock;
      c.fill();
      c.strokeStyle = "rgba(245, 208, 169, 0.12)";
      c.lineWidth = 1;
      c.beginPath();
      c.moveTo(x - 30 * u, at(89.5));
      c.bezierCurveTo(x - 22 * u, at(86), x + 22 * u, at(86), x + 31 * u, at(89.5));
      c.stroke();

      // The plinth and the tower, in bands.
      body(80, 85, 14, 15);
      c.fillStyle = METAL;
      c.fill();
      c.fillStyle = round(15);
      c.fill();
      c.save();
      body(10, 80, 7.4, 12);
      c.clip();
      const bands = [[10, 24, WHITE], [24, 38, BAND], [38, 52, WHITE], [52, 66, BAND], [66, 80, WHITE]];
      for (const [a, b, colour] of bands) {
        c.fillStyle = colour;
        c.fillRect(x - 13 * u, at(a), 26 * u, (b - a) * u + 0.5);
      }
      body(10, 80, 7.4, 12);
      c.fillStyle = round(12);
      c.fill();
      // Warm light from the lantern on the top of the tower.
      const warm = c.createRadialGradient(x, at(6), 0, x, at(6), 34 * u);
      warm.addColorStop(0, "rgba(245, 170, 70, 0.32)");
      warm.addColorStop(1, "rgba(245, 170, 70, 0)");
      c.fillStyle = warm;
      c.fillRect(x - 13 * u, at(10), 26 * u, 40 * u);
      // Windows and the door.
      c.fillStyle = "#0d0d10";
      for (const wy of [29, 57]) {
        c.beginPath();
        c.roundRect ? c.roundRect(x - 1.1 * u, at(wy), 2.2 * u, 4.4 * u, 1.1 * u) : c.rect(x - 1.1 * u, at(wy), 2.2 * u, 4.4 * u);
        c.fill();
      }
      c.fillStyle = "rgba(245, 170, 70, 0.55)";
      c.fillRect(x - 0.6 * u, at(29.8), 1.2 * u, 3 * u);
      c.fillStyle = "#0d0d10";
      c.beginPath();
      c.moveTo(x - 2.2 * u, at(80));
      c.lineTo(x - 2.2 * u, at(75));
      c.arc(x, at(75), 2.2 * u, Math.PI, 0);
      c.lineTo(x + 2.2 * u, at(80));
      c.closePath();
      c.fill();
      c.restore();

      // Under the gallery, the gallery deck and its railing.
      body(7, 10, 9.5, 7.4);
      c.fillStyle = METAL;
      c.fill();
      c.fillStyle = round(9.5);
      c.fill();
      c.fillStyle = "#2a2a30";
      c.fillRect(x - 11 * u, at(5.2), 22 * u, 1.9 * u);
      c.fillStyle = round(11, 0.8);
      c.fillRect(x - 11 * u, at(5.2), 22 * u, 1.9 * u);
      c.fillStyle = "rgba(255, 230, 190, 0.22)";
      c.fillRect(x - 11 * u, at(5.2), 22 * u, 0.35 * u);

      // The lantern room: dark glass for now (it is lit on every frame), with a frame.
      c.fillStyle = "#16120c";
      c.fillRect(x - 5.4 * u, at(-5.6), 10.8 * u, 10.8 * u);

      // The dome, a vent and a finial.
      c.fillStyle = METAL;
      c.fillRect(x - 7 * u, at(-6.8), 14 * u, 1.3 * u);
      c.beginPath();
      c.ellipse(x, at(-6.8), 6.2 * u, 5.4 * u, 0, Math.PI, 0);
      c.closePath();
      c.fill();
      c.fillStyle = round(6.2);
      c.fill();
      c.fillStyle = "rgba(255, 220, 170, 0.18)";
      c.beginPath();
      c.ellipse(x - 2 * u, at(-9.6), 1.6 * u, 0.9 * u, -0.5, 0, Math.PI * 2);
      c.fill();
      c.fillStyle = METAL;
      c.fillRect(x - 1.1 * u, at(-13.4), 2.2 * u, 1.4 * u);
      c.fillRect(x - 0.25 * u, at(-17), 0.5 * u, 3.8 * u);
      c.beginPath();
      c.arc(x, at(-17.2), 0.75 * u, 0, Math.PI * 2);
      c.fill();
    }

    // The lit parts of the lantern, drawn on every frame over the tower: the glowing glass, its
    // frame, and the railing in front of it.
    function drawLantern(glow) {
      const u = unit;
      const x = lamp.x;
      const y = lamp.y;
      ctx.save();
      ctx.beginPath();
      ctx.rect(x - 5.4 * u, y - 5.6 * u, 10.8 * u, 10.8 * u);
      ctx.clip();
      const glass = ctx.createRadialGradient(x, y, 0, x, y, 8 * u);
      glass.addColorStop(0, `rgba(255, 248, 230, ${0.95 * glow})`);
      glass.addColorStop(0.25, `rgba(255, 196, 110, ${0.85 * glow})`);
      glass.addColorStop(1, `rgba(180, 90, 10, ${0.35 * glow})`);
      ctx.fillStyle = glass;
      ctx.fillRect(x - 5.4 * u, y - 5.6 * u, 10.8 * u, 10.8 * u);
      ctx.restore();
      ctx.strokeStyle = "#1c1c21";
      ctx.lineWidth = Math.max(1, 0.55 * u);
      ctx.beginPath();
      for (const dx of [-5.4, -1.8, 1.8, 5.4]) {
        ctx.moveTo(x + dx * u, y - 5.6 * u);
        ctx.lineTo(x + dx * u, y + 5.2 * u);
      }
      ctx.moveTo(x - 5.4 * u, y - 1.2 * u);
      ctx.lineTo(x + 5.4 * u, y - 1.2 * u);
      ctx.stroke();
      ctx.strokeStyle = "rgba(40, 40, 46, 0.95)";
      ctx.lineWidth = Math.max(0.8, 0.32 * u);
      ctx.beginPath();
      ctx.moveTo(x - 11 * u, y + 1.6 * u);
      ctx.lineTo(x + 11 * u, y + 1.6 * u);
      for (let dx = -10; dx <= 10; dx += 2.5) {
        ctx.moveTo(x + dx * u, y + 1.6 * u);
        ctx.lineTo(x + dx * u, y + 5.2 * u);
      }
      ctx.stroke();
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
      const shown = facing(phi);
      for (const [spread, strength, slices] of [[BEAM * 3.4, 0.05 * shown, 14], [BEAM, 0.28 * shown, 24]]) {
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
        const l = lightAt(Math.atan2(dy, dx), Math.hypot(dx, dy), phi) * calm(p.x, p.y) * shown;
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
        const l = lightAt(t.angle, t.dist, phi) * shown;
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

      // The lighthouse over the table, its lantern lit, and the light around it.
      ctx.drawImage(tower, 0, 0, width, height);
      drawLantern(0.82 + 0.18 * shown);
      ctx.save();
      ctx.globalCompositeOperation = "lighter";
      const r = 20 * unit;
      const bloom = ctx.createRadialGradient(lamp.x, lamp.y, 0, lamp.x, lamp.y, r);
      bloom.addColorStop(0, "rgba(255, 244, 224, 0.55)");
      bloom.addColorStop(0.12, "rgba(255, 200, 120, 0.3)");
      bloom.addColorStop(0.45, "rgba(245, 158, 11, 0.08)");
      bloom.addColorStop(1, "rgba(245, 158, 11, 0)");
      ctx.fillStyle = bloom;
      ctx.fillRect(lamp.x - r, lamp.y - r, r * 2, r * 2);
      // Where the beam faces you, a brief flare across the lantern.
      const toward = Math.max(0, Math.cos(phi) ** 2 * shown - 0.55) / 0.45;
      if (toward > 0.01) {
        const flare = ctx.createLinearGradient(lamp.x - 220, 0, lamp.x + 220, 0);
        flare.addColorStop(0, "rgba(245, 190, 110, 0)");
        flare.addColorStop(0.5, `rgba(255, 232, 196, ${(0.5 * toward).toFixed(3)})`);
        flare.addColorStop(1, "rgba(245, 190, 110, 0)");
        ctx.fillStyle = flare;
        ctx.fillRect(lamp.x - 220, lamp.y - 0.8, 440, 1.6);
      }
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
