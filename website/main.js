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

  function escapeHtml(text) {
    return text.replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
  }
})();
