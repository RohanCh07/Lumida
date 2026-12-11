// Lumida landing page: small, dependency-free interactions.
(() => {
  "use strict";

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const canObserve = "IntersectionObserver" in window;
  document.documentElement.classList.remove("no-js");

  // Navigation: background on scroll, mobile menu ---------------------------------------
  const nav = document.querySelector(".nav");
  const toggle = document.querySelector(".nav__toggle");
  const links = document.getElementById("nav-links");
  const onScroll = () => nav.classList.toggle("is-scrolled", window.scrollY > 8);
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();
  toggle.addEventListener("click", () => {
    const open = links.classList.toggle("is-open");
    toggle.setAttribute("aria-expanded", String(open));
  });
  links.addEventListener("click", (event) => {
    if (event.target.closest("a")) {
      links.classList.remove("is-open");
      toggle.setAttribute("aria-expanded", "false");
    }
  });

  // Hero: a lighthouse beam sweeps a sea of data cells ------------------------------------
  // The cells sit on a plane drawn in perspective; the beam is a wedge from a lamp on the
  // horizon. One cell is wrong: when the light reaches it, it burns white and says why.
  const hero = document.querySelector(".hero");
  const canvas = document.getElementById("sea");
  const found = document.getElementById("found");
  const copy = document.getElementById("hero-copy");
  if (hero && canvas && canvas.getContext) startSea();

  function startSea() {
    const ctx = canvas.getContext("2d");
    if (!ctx) return; // no canvas support: the hero keeps its plain dark background
    const AMBER = [245, 158, 11];
    const CHAMPAGNE = [245, 208, 169];
    const BEAM_HALF = 0.075; // half the beam's width, radians
    let cells = [];
    let lamp = { x: 0, y: 0 };
    let world = null;
    let anomaly = null;
    let width = 0;
    let height = 0;
    let visible = true;
    let litUntil = 0;
    let frame = 0;

    const layout = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      width = hero.clientWidth;
      height = hero.clientHeight;
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);

      const copyBottom = copy.offsetTop + copy.offsetHeight;
      const horizon = Math.max(height * 0.45, Math.min(copyBottom + 40, height - 250));
      const focal = Math.max(width, 700) * 0.42;
      const zNear = 1.1;
      const k = (height - horizon) * zNear; // screen y = horizon + k / z
      const step = 0.085; // world distance between cells
      const lampZ = 11;
      const lampX = ((Math.min(width * 0.13, 200) - width / 2) * lampZ) / focal;
      world = { horizon, focal, k, lampX, lampZ };
      lamp = { x: width / 2 + (lampX * focal) / lampZ, y: horizon - 14 };

      cells = [];
      for (let z = zNear; z < 10; z *= 1 + (focal * step) / k) {
        const spacing = (focal * step) / z;
        if (spacing < 2.2) break;
        const y = horizon + k / z;
        const half = Math.ceil(width / 2 / spacing) + 1;
        const size = spacing * 0.36;
        const fog = Math.min(1, (y - horizon) / (height - horizon) * 1.6);
        for (let i = -half; i <= half; i++) {
          const X = i * step;
          const x = width / 2 + i * spacing;
          const dx = X - lampX;
          const dz = lampZ - z;
          cells.push({ x, y, size, base: 0.025 + 0.05 * fog, angle: Math.atan2(dx, dz), dist: Math.hypot(dx, dz) });
        }
      }
      // The wrong cell: right of centre, halfway between the horizon and the product picture
      // that rises over the bottom of the hero.
      const overlap = width < 600 ? 120 : 170;
      const targetY = horizon + Math.max(24, (height - overlap - horizon) * 0.5);
      let best = null;
      for (const c of cells) {
        const score = Math.abs(c.x - width * (width < 600 ? 0.62 : 0.72)) + Math.abs(c.y - targetY) * 3;
        if (!best || score < best.score) best = { cell: c, score };
      }
      anomaly = best ? best.cell : null;
      if (anomaly && found) {
        found.style.left = `${anomaly.x}px`;
        found.style.top = `${anomaly.y}px`;
      }
    };

    const beamAt = (t) => {
      // A slow sweep from the shore out to the right and back, about 16 seconds a pass.
      const lo = 0.12;
      const hi = anomaly ? Math.min(1.45, anomaly.angle + 0.5) : 1.3;
      return lo + (hi - lo) * (0.5 - 0.5 * Math.cos(t / 2600));
    };

    const draw = (phi, now) => {
      ctx.clearRect(0, 0, width, height);
      const { horizon } = world;

      // The beam's haze above the water.
      ctx.save();
      ctx.globalCompositeOperation = "lighter";
      const reach = 40;
      const tip = (a) => {
        const X = world.lampX + Math.sin(a) * reach;
        const Z = Math.max(0.9, world.lampZ - Math.cos(a) * reach);
        return { x: width / 2 + (X * world.focal) / Z, y: horizon + world.k / Z };
      };
      const p1 = tip(phi - BEAM_HALF * 1.6);
      const p2 = tip(phi + BEAM_HALF * 1.6);
      const haze = ctx.createLinearGradient(lamp.x, lamp.y, (p1.x + p2.x) / 2, (p1.y + p2.y) / 2);
      haze.addColorStop(0, "rgba(245, 190, 110, 0.22)");
      haze.addColorStop(0.35, "rgba(245, 158, 11, 0.07)");
      haze.addColorStop(1, "rgba(245, 158, 11, 0)");
      ctx.fillStyle = haze;
      ctx.beginPath();
      ctx.moveTo(lamp.x, lamp.y);
      ctx.lineTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.closePath();
      ctx.fill();
      ctx.restore();

      // The horizon: a hairline that brightens near the lamp.
      const line = ctx.createLinearGradient(0, 0, width, 0);
      const lx = lamp.x / width;
      line.addColorStop(0, "rgba(255,255,255,0.03)");
      line.addColorStop(Math.max(0, lx - 0.08), "rgba(255,255,255,0.05)");
      line.addColorStop(lx, "rgba(245,208,169,0.35)");
      line.addColorStop(Math.min(1, lx + 0.3), "rgba(255,255,255,0.06)");
      line.addColorStop(1, "rgba(255,255,255,0.02)");
      ctx.fillStyle = line;
      ctx.fillRect(0, horizon, width, 1);

      // The cells.
      let anomalyLight = 0;
      for (const c of cells) {
        const off = (c.angle - phi) / BEAM_HALF;
        const light = Math.exp(-off * off) / (1 + c.dist * 0.07);
        if (c === anomaly) anomalyLight = light;
        const s = c.size;
        if (light > 0.04) {
          const warm = Math.min(1, light * 1.5);
          const col = warm > 0.75 ? CHAMPAGNE : AMBER;
          ctx.fillStyle = `rgba(${col[0]},${col[1]},${col[2]},${Math.min(0.95, c.base + light * 0.9)})`;
        } else {
          ctx.fillStyle = `rgba(255,255,255,${c.base})`;
        }
        ctx.fillRect(c.x - s / 2, c.y - s / 2, s, s);
      }

      // The wrong cell, once the light has found it.
      if (anomaly) {
        if (anomalyLight > 0.35) litUntil = now + 2600;
        const on = now < litUntil;
        const s = anomaly.size * (on ? 1.25 : 1);
        if (on) {
          const glow = ctx.createRadialGradient(anomaly.x, anomaly.y, 0, anomaly.x, anomaly.y, s * 4);
          glow.addColorStop(0, "rgba(255,255,255,0.55)");
          glow.addColorStop(1, "rgba(255,255,255,0)");
          ctx.fillStyle = glow;
          ctx.fillRect(anomaly.x - s * 4, anomaly.y - s * 4, s * 8, s * 8);
          ctx.fillStyle = "#ffffff";
        } else {
          ctx.fillStyle = "rgba(255,255,255,0.16)";
        }
        ctx.fillRect(anomaly.x - s / 2, anomaly.y - s / 2, s, s);
        if (found) found.classList.toggle("is-on", on);
      }

      // The lamp.
      const g = ctx.createRadialGradient(lamp.x, lamp.y, 0, lamp.x, lamp.y, 26);
      g.addColorStop(0, "rgba(255, 236, 200, 0.95)");
      g.addColorStop(0.18, "rgba(245, 158, 11, 0.55)");
      g.addColorStop(1, "rgba(245, 158, 11, 0)");
      ctx.fillStyle = g;
      ctx.fillRect(lamp.x - 26, lamp.y - 26, 52, 52);
      ctx.fillStyle = "rgba(255,255,255,0.14)";
      ctx.fillRect(lamp.x - 1.5, lamp.y + 4, 3, horizon - lamp.y - 4);
    };

    const tick = (now) => {
      frame = 0;
      if (!visible || document.hidden) return;
      draw(beamAt(now), now);
      frame = requestAnimationFrame(tick);
    };
    const resume = () => { if (!frame && visible && !document.hidden && !reduceMotion) frame = requestAnimationFrame(tick); };
    const still = () => {
      // Reduced motion: one still picture, the light resting on the wrong cell.
      litUntil = Infinity;
      draw(anomaly ? anomaly.angle : 0.6, 0);
    };

    layout();
    if (reduceMotion) still(); else resume();
    let resizing = 0;
    window.addEventListener("resize", () => {
      cancelAnimationFrame(resizing);
      resizing = requestAnimationFrame(() => { layout(); if (reduceMotion) still(); });
    }, { passive: true });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { layout(); if (reduceMotion) still(); });
    if (canObserve) {
      new IntersectionObserver((entries) => {
        visible = entries[0].isIntersecting;
        resume();
      }).observe(hero);
    }
    document.addEventListener("visibilitychange", resume);
  }

  // The finding under the hero: confirm it, or mark it normal ------------------------------
  const shot = document.getElementById("finding-shot");
  const shotAsk = document.getElementById("fs-ask");
  shot.addEventListener("click", (event) => {
    const action = event.target.closest("[data-act]");
    if (!action) return;
    shot.classList.add("is-done");
    shotAsk.textContent = action.dataset.act === "confirm"
      ? "Confirmed. It stays open until it's fixed, and the digest won't repeat it."
      : "Marked as normal. Lumida won't raise it again.";
  });

  // Scroll-driven pieces share one frame loop -----------------------------------------------
  const onFrame = [];
  let framePending = false;
  const runFrame = () => { framePending = false; onFrame.forEach((fn) => fn()); };
  const queueFrame = () => { if (!framePending) { framePending = true; requestAnimationFrame(runFrame); } };
  window.addEventListener("scroll", queueFrame, { passive: true });
  window.addEventListener("resize", queueFrame, { passive: true });

  // The statement lights up word by word as it passes the middle of the screen
  const lit = document.getElementById("lit");
  if (lit && !reduceMotion) {
    const words = lit.textContent.trim().split(/\s+/);
    lit.replaceChildren(...words.flatMap((word, i) => {
      const span = document.createElement("span");
      span.className = "w";
      span.textContent = word;
      return i ? [document.createTextNode(" "), span] : [span];
    }));
    const spans = [...lit.querySelectorAll(".w")];
    document.documentElement.classList.add("js-lit");
    onFrame.push(() => {
      const box = lit.getBoundingClientRect();
      const view = window.innerHeight;
      // 0 when the text's top reaches 85% of the screen, 1 when its bottom reaches 45%
      const progress = (view * 0.85 - box.top) / (box.height + view * 0.4);
      const count = Math.round(Math.min(1, Math.max(0, progress)) * spans.length);
      spans.forEach((span, i) => span.classList.toggle("on", i < count));
    });
  }

  // How it works: the chapter in the middle of the screen is lit, and a light runs down the
  // rail beside them
  const chapters = document.getElementById("chapters");
  const railLight = document.getElementById("rail-light");
  if (chapters) {
    const items = [...chapters.querySelectorAll(".chapter")];
    document.documentElement.classList.add("js-chapters");
    onFrame.push(() => {
      const view = window.innerHeight;
      const middle = view * 0.5;
      let active = items[0];
      // The copy decides: on wide screens .chapter is display: contents and has no box of its own.
      for (const item of items) if (item.querySelector(".chapter__copy").getBoundingClientRect().top < middle) active = item;
      items.forEach((item) => item.classList.toggle("is-active", item === active));
      if (railLight && !reduceMotion) {
        const box = chapters.getBoundingClientRect();
        const y = Math.max(0, Math.min(box.height - 11, middle - box.top));
        railLight.style.transform = `translateY(${y.toFixed(1)}px)`;
      }
    });
  }

  // "It asks you, briefly." ------------------------------------------------------------------
  const ask = document.getElementById("ask");
  const result = ask.querySelector(".ask__result");
  const outcomes = {
    yes: "Rule added: postal_code is always filled. Checked from tonight.",
    no: "Noted: an empty postal code is fine here. Nothing will alert on it.",
    skip: "Skipped. Lumida will ask again in 30 days.",
  };
  ask.addEventListener("click", (event) => {
    const button = event.target.closest("[data-answer]");
    if (!button) return;
    ask.querySelectorAll("[data-answer]").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    result.textContent = outcomes[button.dataset.answer];
  });

  // Install: two ways, one terminal that types the run out ------------------------------------
  const terminal = document.getElementById("terminal");
  const scripts = {
    docker: terminal.textContent.split("\n"),
    pip: [
      "$ pip install lumida",
      "$ lumida serve",
      "  web app     http://127.0.0.1:8000",
      "  setup       finish in the browser, with the one-time code shown here",
      "  nightly     every database at the time you choose",
    ],
  };
  let termLines = scripts.docker;
  let typing = 0;
  const renderTerminal = (count, caret) => {
    const html = termLines
      .slice(0, count)
      .map((line) =>
        line.startsWith("$")
          ? `<span class="prompt">$</span>${escapeHtml(line.slice(2))}`
          : escapeHtml(line).replace(/\b(ok|healthy)\b/, '<span class="ok">$1</span>'),
      )
      .join("\n");
    terminal.innerHTML = `<code>${html}${caret ? '<span class="caret"></span>' : ""}</code>`;
  };
  const typeOut = () => {
    clearTimeout(typing);
    if (reduceMotion) { renderTerminal(termLines.length, false); return; }
    let shown = 0;
    const next = () => {
      shown += 1;
      renderTerminal(shown, shown < termLines.length);
      if (shown < termLines.length) {
        const isCommand = termLines[shown] && termLines[shown].startsWith("$");
        typing = setTimeout(next, isCommand ? 900 : 260);
      }
    };
    renderTerminal(0, true);
    typing = setTimeout(next, 300);
  };
  if (reduceMotion || !canObserve) {
    renderTerminal(termLines.length, false);
  } else {
    renderTerminal(0, true);
    const watch = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      watch.disconnect();
      typeOut();
    }, { threshold: 0.5 });
    watch.observe(terminal);
  }
  const tabs = [...document.querySelectorAll(".term__tabs [role=tab]")];
  const selectTab = (tab) => {
    tabs.forEach((t) => {
      const on = t === tab;
      t.setAttribute("aria-selected", String(on));
      t.tabIndex = on ? 0 : -1;
    });
    terminal.setAttribute("aria-labelledby", tab.id);
    termLines = scripts[tab.dataset.tab];
    typeOut();
  };
  tabs.forEach((tab, i) => {
    tab.tabIndex = i === 0 ? 0 : -1;
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      const next = tabs[(i + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length];
      next.focus();
      selectTab(next);
    });
  });

  queueFrame();

  // Reveal sections as they scroll in ---------------------------------------------------
  // Anything that has come into view, or was scrolled past quickly, is shown.
  let hidden = [...document.querySelectorAll(".reveal")];
  if (reduceMotion) {
    hidden.forEach((el) => el.classList.add("is-visible"));
  } else {
    let queued = false;
    const revealSeen = () => {
      queued = false;
      const fold = window.innerHeight * 0.92;
      hidden = hidden.filter((el) => {
        if (el.getBoundingClientRect().top > fold) return true;
        el.classList.add("is-visible");
        return false;
      });
      if (!hidden.length) window.removeEventListener("scroll", onReveal);
    };
    const onReveal = () => {
      if (!queued) {
        queued = true;
        requestAnimationFrame(revealSeen);
      }
    };
    window.addEventListener("scroll", onReveal, { passive: true });
    window.addEventListener("resize", onReveal, { passive: true });
    revealSeen();
  }

  // Early access ------------------------------------------------------------------------
  // On Netlify, the form is collected by Netlify Forms (the form tag has data-netlify):
  // it's posted, URL-encoded, to the page itself. Previewed locally there's nothing to
  // collect it, so the page says so instead of pretending.
  const form = document.getElementById("signup");
  const message = document.getElementById("signup-msg");
  const isLocalPreview = ["localhost", "127.0.0.1", ""].includes(location.hostname);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const email = form.email.value.trim();
    message.classList.remove("is-error");
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      message.textContent = "Please enter a valid work email.";
      message.classList.add("is-error");
      return;
    }
    if (isLocalPreview) {
      message.textContent = "This is a local preview: sign-ups are collected once the site is live.";
      return;
    }
    try {
      const response = await fetch("/", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams(new FormData(form)).toString(),
      });
      if (!response.ok) throw new Error(String(response.status));
      form.reset();
      message.textContent = "Thanks! We'll be in touch.";
    } catch {
      message.textContent = "That didn't go through. Please try again in a moment.";
      message.classList.add("is-error");
    }
  });

  document.getElementById("year").textContent = String(new Date().getFullYear());

  function escapeHtml(text) {
    return text.replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
  }
})();
