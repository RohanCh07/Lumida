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

  // One night: sections and product pictures are lit as they come into view (styles.css,
  // "One night, top to bottom"), and the eight checks are read one row at a time by a beam
  // that sits a little below the middle of the screen.
  const litTargets = [...document.querySelectorAll(".section, .reveal-shot, .finding-shot, .shot, .term")];
  if (reduceMotion || !canObserve) {
    litTargets.forEach((el) => el.classList.add("is-lit"));
  } else {
    const lighter = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-lit");
        lighter.unobserve(entry.target);
      });
    }, { threshold: 0.18, rootMargin: "0px 0px -12% 0px" });
    litTargets.forEach((el) => lighter.observe(el));
  }
  const rows = [...document.querySelectorAll(".index li")];
  if (rows.length) {
    onFrame.push(() => {
      const beam = window.innerHeight * 0.56;
      let read = null;
      let best = Infinity;
      for (const row of rows) {
        const box = row.getBoundingClientRect();
        const d = Math.abs(box.top + box.height / 2 - beam);
        if (d < best) { best = d; read = row; }
      }
      if (best > window.innerHeight * 0.3) read = null;
      rows.forEach((row) => row.classList.toggle("is-read", row === read));
    });
  }

  // Depth: product pictures straighten as they rise into view
  const tilted = [...document.querySelectorAll(".tilt")];
  if (tilted.length && !reduceMotion) {
    document.documentElement.classList.add("js-tilt");
    onFrame.push(() => {
      const view = window.innerHeight;
      tilted.forEach((el) => {
        const top = el.getBoundingClientRect().top;
        // 0 when the top is at the bottom of the screen, 1 once it has risen 55% of the way up
        const p = Math.min(1, Math.max(0, (view - top) / (view * 0.55)));
        el.style.setProperty("--tilt", (1 - Math.pow(1 - p, 3)).toFixed(3));
      });
    });
  }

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
})();
