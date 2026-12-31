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

  // Scroll-driven pieces share one frame loop -----------------------------------------------
  const onFrame = [];
  let framePending = false;
  const runFrame = () => { framePending = false; onFrame.forEach((fn) => fn()); };
  const queueFrame = () => { if (!framePending) { framePending = true; requestAnimationFrame(runFrame); } };
  window.addEventListener("scroll", queueFrame, { passive: true });
  window.addEventListener("resize", queueFrame, { passive: true });

  // Tabs: a row of buttons, one panel each. Arrow keys move between them.
  const tabset = (list) => {
    const tabs = [...list.querySelectorAll("[role=tab]")];
    const show = (i, focus) => {
      const current = (i + tabs.length) % tabs.length;
      tabs.forEach((tab, k) => {
        tab.setAttribute("aria-selected", String(k === current));
        tab.tabIndex = k === current ? 0 : -1;
        document.getElementById(tab.getAttribute("aria-controls")).hidden = k !== current;
      });
      if (focus) tabs[current].focus();
    };
    tabs.forEach((tab, i) => {
      tab.addEventListener("click", () => show(i));
      tab.addEventListener("keydown", (event) => {
        const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
        if (!step) return;
        event.preventDefault();
        show(i + step, true);
      });
    });
    show(0);
  };
  tabset(document.getElementById("steps"));
  tabset(document.getElementById("app-tabs"));

  // What it finds: eight glass cards on a ring, turned with the arrows, a click or a drag.
  // On phones it's a plain row you swipe.
  const orbit = document.getElementById("orbit");
  const ring = orbit.querySelector(".orbit__ring");
  const cards = [...ring.children];
  const counter = document.getElementById("orbit-n");
  const narrow = window.matchMedia("(max-width: 760px)");
  let front = 0;
  const countTo = (i) => { counter.firstChild.data = String(i + 1).padStart(2, "0"); };
  const turn = () => {
    const n = cards.length;
    cards.forEach((card, i) => {
      let o = (((i - front) % n) + n) % n;
      if (o > n / 2) o -= n;
      const far = Math.abs(o);
      // Seen from inside the ring: the further to the side, the more a card turns to face you
      const x = Math.sign(o) * (far === 0 ? 0 : 390 + (far - 1) * 330);
      card.style.transform = `translateX(${x}px) translateZ(${far ? -60 : 0}px) rotateY(${-o * 24}deg)`;
      card.style.opacity = far > 2 ? "0" : "1";
      card.style.filter = `brightness(${[1, 0.72, 0.45, 0.3, 0.3][far]})`;
      card.style.visibility = far > 3 ? "hidden" : "visible";
      card.style.zIndex = String(10 - far);
      card.classList.toggle("is-front", o === 0);
    });
    countTo(front);
  };
  const go = (by) => {
    if (narrow.matches) {
      ring.scrollBy({ left: by * (cards[0].offsetWidth + 14), behavior: reduceMotion ? "auto" : "smooth" });
      return;
    }
    front = (front + by + cards.length) % cards.length;
    turn();
  };
  const shape = () => { orbit.classList.toggle("is-row", narrow.matches); turn(); };
  narrow.addEventListener("change", shape);
  shape();
  orbit.querySelectorAll("[data-turn]").forEach((b) => b.addEventListener("click", () => go(Number(b.dataset.turn))));
  let grabbed = null;
  let dragged = false;
  ring.addEventListener("pointerdown", (event) => { grabbed = event.clientX; dragged = false; });
  window.addEventListener("pointerup", (event) => {
    if (grabbed === null) return;
    const moved = event.clientX - grabbed;
    grabbed = null;
    if (narrow.matches || Math.abs(moved) < 40) return;
    dragged = true;
    go(moved < 0 ? 1 : -1);
  });
  window.addEventListener("pointercancel", () => { grabbed = null; });
  cards.forEach((card, i) => card.addEventListener("click", () => {
    if (narrow.matches || dragged || i === front) return;
    front = i;
    turn();
  }));
  ring.addEventListener("scroll", () => {
    if (narrow.matches) countTo(Math.min(cards.length - 1, Math.round(ring.scrollLeft / (cards[0].offsetWidth + 14))));
  }, { passive: true });

  // For your team: a soft light follows the pointer across the panel
  document.querySelectorAll(".cells--lamp").forEach((panel) => {
    panel.addEventListener("pointermove", (event) => {
      if (event.pointerType === "touch") return;
      const box = panel.getBoundingClientRect();
      panel.style.setProperty("--x", `${Math.round(event.clientX - box.left)}px`);
      panel.style.setProperty("--y", `${Math.round(event.clientY - box.top)}px`);
      panel.classList.add("is-lit");
    });
    panel.addEventListener("pointerleave", () => panel.classList.remove("is-lit"));
  });

  // Does it work: the fan of cards straightens as it rises into view
  const fan = document.getElementById("fan");
  if (!reduceMotion) {
    onFrame.push(() => {
      const view = window.innerHeight;
      const p = Math.min(1, Math.max(0, (view - fan.getBoundingClientRect().top) / (view * 0.6)));
      fan.style.setProperty("--t", (1 - Math.pow(1 - p, 2)).toFixed(3));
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

  queueFrame();

  // Panels rise a little as they come into view, once
  const rising = [...document.querySelectorAll(".rise")];
  if (!reduceMotion && canObserve) {
    document.documentElement.classList.add("js-rise");
    const riser = new IntersectionObserver((entries) => entries.forEach((entry) => {
      if (!entry.isIntersecting && entry.boundingClientRect.top > 0) return;
      entry.target.classList.add("is-up");
      riser.unobserve(entry.target);
    }), { rootMargin: "0px 0px -10% 0px" });
    rising.forEach((el) => riser.observe(el));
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
