// Lumida landing page: small, dependency-free interactions.
(() => {
  "use strict";

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const canObserve = "IntersectionObserver" in window;
  document.documentElement.classList.remove("no-js");

  // The menu: covers the page, closes on a link, Escape or the pill ------------------------
  const pill = document.getElementById("menu-open");
  const menu = document.getElementById("menu");
  const setMenu = (open) => {
    menu.classList.toggle("is-open", open);
    document.body.classList.toggle("is-locked", open);
    pill.setAttribute("aria-expanded", String(open));
    pill.querySelector("span").textContent = open ? "Close" : "Menu";
  };
  pill.addEventListener("click", () => setMenu(!menu.classList.contains("is-open")));
  menu.addEventListener("click", (event) => { if (event.target.closest("a")) setMenu(false); });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && menu.classList.contains("is-open")) { setMenu(false); pill.focus(); }
  });

  // Hero ------------------------------------------------------------------------------------
  // hero3d.js (a module, loaded after this file) draws the lighthouse in WebGL. If it can't
  // (no WebGL2, no modules, or it fails to load), it calls LumidaHeroFallback and the flat 2D
  // version below is drawn by beacon.js instead.
  const hero = document.querySelector(".hero");
  let flatStarted = false;
  const startFlatHero = () => {
    const canvas = document.getElementById("sea");
    if (flatStarted || !hero || !canvas || !window.LumidaBeacon) return;
    flatStarted = true;
    hero.classList.remove("hero--3d");
    hero.classList.add("hero--flat");
    const beacon = window.LumidaBeacon.create(canvas, {
      copy: document.getElementById("hero-copy"),
      found: document.getElementById("found"),
      mono: getComputedStyle(document.documentElement).getPropertyValue("--mono") || "monospace",
    });
    if (!beacon) return;
    let visible = true;
    let frame = 0;
    const tick = (now) => {
      frame = 0;
      if (!visible || document.hidden) return;
      beacon.draw(now);
      frame = requestAnimationFrame(tick);
    };
    const resume = () => { if (!frame && visible && !document.hidden && !reduceMotion) frame = requestAnimationFrame(tick); };
    const refresh = () => { beacon.layout(); if (reduceMotion) beacon.still(); };
    refresh();
    resume();
    let resizing = 0;
    window.addEventListener("resize", () => {
      cancelAnimationFrame(resizing);
      resizing = requestAnimationFrame(refresh);
    }, { passive: true });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(refresh);
    if (canObserve) {
      new IntersectionObserver((entries) => {
        visible = entries[0].isIntersecting;
        resume();
      }).observe(hero);
    }
    document.addEventListener("visibilitychange", resume);
  };
  window.LumidaHeroFallback = startFlatHero;
  if (!("noModule" in HTMLScriptElement.prototype)) {
    startFlatHero();
  } else {
    // If the 3D hero hasn't started 8 s after the page loaded (the module failed to load), draw
    // the flat one so the hero is never empty.
    window.addEventListener("load", () => setTimeout(() => {
      if (hero && !hero.classList.contains("hero--3d")) startFlatHero();
    }, 8000));
  }

  // The finding under the hero: confirm it, or mark it normal ------------------------------
  const shot = document.getElementById("finding-shot");
  const shotAsk = document.getElementById("fs-ask");
  shot.addEventListener("click", (event) => {
    const action = event.target.closest("[data-act]");
    if (!action) return;
    shot.classList.add("is-done");
    shotAsk.textContent = action.dataset.act === "confirm"
      ? "Thanks. It stays on your list until it's fixed, and you won't get the same message twice."
      : "Got it, this is normal here. Lumida won't mention it again.";
  });

  // Scroll-driven pieces share one frame loop -----------------------------------------------
  const onFrame = [];
  let framePending = false;
  const runFrame = () => { framePending = false; onFrame.forEach((fn) => fn()); };
  const queueFrame = () => { if (!framePending) { framePending = true; requestAnimationFrame(runFrame); } };
  window.addEventListener("scroll", queueFrame, { passive: true });
  window.addEventListener("resize", queueFrame, { passive: true });

  // The sheet turns from dark to paper, and back, with the section in the middle of the screen
  const sheet = document.getElementById("sheet");
  const toned = [...sheet.querySelectorAll("[data-tone]")];
  onFrame.push(() => {
    const view = window.innerHeight;
    const atEnd = window.scrollY + view >= document.documentElement.scrollHeight - 8;
    let tone = "night";
    for (const section of toned) {
      // Paper comes early, so nobody reads dark on dark; night waits until the last section leads
      const line = view * (section.dataset.tone === "day" ? 0.6 : 0.45);
      if (atEnd || section.getBoundingClientRect().top < line) tone = section.dataset.tone;
    }
    sheet.classList.toggle("is-paper", tone === "day");
    // The menu pill sits at the top, so it follows what is under it
    document.body.classList.toggle("on-paper", tone === "day" && sheet.getBoundingClientRect().top < 40);
  });

  // Titles and leads: each word arrives in ember and cools to the colour of the text
  const inked = [...document.querySelectorAll(".ink")];
  if (!reduceMotion && canObserve) {
    const wrapWords = (node, count) => {
      [...node.childNodes].forEach((child) => {
        if (child.nodeType === Node.ELEMENT_NODE) { count = wrapWords(child, count); return; }
        if (child.nodeType !== Node.TEXT_NODE) return;
        const parts = child.textContent.split(/([ \n]+)/).filter(Boolean).map((part) => {
          if (!part.trim()) return document.createTextNode(" ");
          const span = document.createElement("span");
          span.className = "w";
          span.textContent = part;
          span.style.setProperty("--d", `${Math.min(count, 40) * 0.018}s`);
          count += 1;
          return span;
        });
        child.replaceWith(...parts);
      });
      return count;
    };
    inked.forEach((el) => wrapWords(el, 0));
    document.documentElement.classList.add("js-ink");
    const dryer = new IntersectionObserver((entries) => entries.forEach((entry) => {
      if (!entry.isIntersecting && entry.boundingClientRect.top > 0) return;
      entry.target.classList.add("is-dry");
      dryer.unobserve(entry.target);
    }), { rootMargin: "0px 0px -12% 0px" });
    inked.forEach((el) => dryer.observe(el));
  }

  // How it works: the step in the middle of the screen picks the picture beside it
  const chapters = document.getElementById("chapters");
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
    });
  }

  // "It asks you a few short questions." ------------------------------------------------------------------
  const ask = document.getElementById("ask");
  const result = ask.querySelector(".ask__result");
  const outcomes = {
    yes: "Got it. From tonight, Lumida tells you if a postal code is missing.",
    no: "Got it. Blank postal codes are fine, so you won't get a message about them.",
    skip: "No problem. Lumida will ask again in 30 days.",
  };
  ask.addEventListener("click", (event) => {
    const button = event.target.closest("[data-answer]");
    if (!button) return;
    ask.querySelectorAll("[data-answer]").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
    result.textContent = outcomes[button.dataset.answer];
  });

  // Install: from lumida serve to the first morning, six steps. While the walkthrough is on
  // screen it moves on by itself every 7 s, until someone picks a step.
  const demo = document.getElementById("demo");
  if (demo) {
    const tabs = [...demo.querySelectorAll("[role=tab]")];
    const panels = tabs.map((t) => document.getElementById(t.getAttribute("aria-controls")));
    let current = 0;
    let timer = 0;
    let auto = !reduceMotion;
    let inView = false;
    const show = (i, focus) => {
      current = (i + tabs.length) % tabs.length;
      tabs.forEach((t, k) => {
        const on = k === current;
        t.setAttribute("aria-selected", String(on));
        t.tabIndex = on ? 0 : -1;
        panels[k].hidden = !on;
        panels[k].classList.toggle("is-on", on);
      });
      if (focus) tabs[current].focus();
      schedule();
    };
    const schedule = () => {
      clearTimeout(timer);
      demo.classList.toggle("is-auto", auto && inView);
      if (auto && inView) timer = setTimeout(() => show(current + 1), 7000);
    };
    tabs.forEach((tab, i) => {
      tab.addEventListener("click", () => { auto = false; show(i); });
      tab.addEventListener("keydown", (event) => {
        const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
        if (!step) return;
        event.preventDefault();
        auto = false;
        show(current + step, true);
      });
    });
    if (canObserve) {
      new IntersectionObserver((entries) => {
        inView = entries[0].isIntersecting;
        schedule();
      }, { threshold: 0.35 }).observe(demo);
    }
    show(0);
  }

  // Pictures are flooded with lamp light, which then drains away and leaves the picture.
  // The light is a small canvas of soft noise, cut at a level that rises and falls.
  const NOISE_W = 200;
  const washNoise = (w, h) => {
    const field = new Float32Array(w * h);
    [[34, 0.5], [15, 0.3], [6, 0.12]].forEach(([size, weight]) => {
      const gw = Math.ceil(w / size) + 2;
      const grid = Float32Array.from({ length: gw * (Math.ceil(h / size) + 2) }, Math.random);
      for (let y = 0; y < h; y += 1) {
        const gy = Math.floor(y / size);
        let fy = y / size - gy;
        fy = fy * fy * (3 - 2 * fy);
        for (let x = 0; x < w; x += 1) {
          const gx = Math.floor(x / size);
          let fx = x / size - gx;
          fx = fx * fx * (3 - 2 * fx);
          const i = gy * gw + gx;
          const top = grid[i] + (grid[i + 1] - grid[i]) * fx;
          const low = grid[i + gw] + (grid[i + gw + 1] - grid[i + gw]) * fx;
          field[y * w + x] += (top + (low - top) * fy) * weight;
        }
      }
    });
    return field;
  };
  const wash = (el, canvas) => {
    const box = el.getBoundingClientRect();
    const w = NOISE_W;
    const h = Math.max(20, Math.min(320, Math.round((w * box.height) / box.width)));
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    const image = ctx.createImageData(w, h);
    const field = washNoise(w, h);
    for (let i = 0; i < w * h; i += 1) {
      field[i] = field[i] * 0.55 + (1 - Math.floor(i / w) / h) * 0.5; // rises from the bottom edge
      image.data[i * 4] = 255;
    }
    const RISE = 620;
    const FALL = 900;
    const start = performance.now();
    const frame = (now) => {
      const t = now - start;
      const falling = t > RISE;
      const p = Math.min(1, falling ? (t - RISE) / FALL : t / RISE);
      const cut = p * 1.12 - 0.06;
      if (falling) el.classList.remove("is-waiting");
      for (let i = 0; i < w * h; i += 1) {
        const covered = Math.min(1, Math.max(0, (cut - field[i]) * 26));
        image.data[i * 4 + 1] = 118 + 40 * field[i];
        image.data[i * 4 + 2] = 22;
        image.data[i * 4 + 3] = 255 * (falling ? 1 - covered : covered);
      }
      ctx.putImageData(image, 0, 0);
      if (falling && p >= 1) canvas.remove();
      else requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  };
  const washed = [...document.querySelectorAll(".wash")];
  if (!reduceMotion && canObserve) {
    const washer = new IntersectionObserver((entries) => entries.forEach((entry) => {
      const el = entry.target;
      const canvas = el.querySelector(".wash__ink");
      if (entry.isIntersecting) {
        washer.unobserve(el);
        wash(el, canvas);
      } else if (entry.boundingClientRect.bottom < 0) {
        // Already scrolled past: just show it
        washer.unobserve(el);
        el.classList.remove("is-waiting");
        canvas.remove();
      }
    }), { rootMargin: "0px 0px -22% 0px" });
    washed.forEach((el) => {
      const canvas = document.createElement("canvas");
      canvas.className = "wash__ink";
      canvas.setAttribute("aria-hidden", "true");
      el.append(canvas);
      el.classList.add("is-waiting");
      washer.observe(el);
    });
  }

  queueFrame();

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
})();
