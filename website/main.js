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

  // What it finds: eight glass cards on a ring. Scrolling with the mouse on or near the cards turns
  // them, and so do a drag, a click and the arrows. On phones it's a plain row you swipe.
  const orbit = document.getElementById("orbit");
  const ring = orbit.querySelector(".orbit__ring");
  const cards = [...ring.children];
  const counter = document.getElementById("orbit-n");
  const narrow = window.matchMedia("(max-width: 760px)");
  const many = cards.length;
  const wrap = (v) => ((v % many) + many) % many;
  let at = 0; // where the ring is now, in cards; may be between two
  let goal = 0; // where it is heading
  let turning = 0;
  let shown = 0;
  const countTo = (i) => {
    if (i === shown) return;
    shown = i;
    counter.firstChild.data = String(i + 1).padStart(2, "0");
  };
  const draw = () => {
    cards.forEach((card, i) => {
      let o = wrap(i - at);
      if (o > many / 2) o -= many;
      const far = Math.abs(o);
      // Seen from inside the ring: the further to the side, the more a card turns to face you
      const x = Math.sign(o) * (far < 1 ? far * 390 : 390 + (far - 1) * 330);
      card.style.transform = `translateX(${x.toFixed(1)}px) translateZ(${(Math.min(far, 1) * -60).toFixed(1)}px) rotateY(${(-o * 24).toFixed(2)}deg)`;
      card.style.filter = `brightness(${Math.max(0.3, 1 - far * 0.28).toFixed(3)})`;
      card.style.opacity = Math.min(1, Math.max(0, 3 - far)).toFixed(3);
      card.style.visibility = far >= 3 ? "hidden" : "visible";
      card.style.zIndex = String(100 - Math.round(far * 10));
      card.classList.toggle("is-front", far < 0.5);
    });
    countTo(wrap(Math.round(at)));
  };
  let last = 0;
  const step = (now) => {
    const dt = Math.min(50, now - last);
    last = now;
    at += (goal - at) * (1 - Math.exp(-dt / 110));
    if (Math.abs(goal - at) < 0.001) at = goal;
    draw();
    turning = at === goal ? 0 : requestAnimationFrame(step);
  };
  const turnTo = (value) => {
    goal = value;
    if (reduceMotion) { at = goal; draw(); return; }
    if (!turning) { last = performance.now(); turning = requestAnimationFrame(step); }
  };
  const go = (by) => {
    if (narrow.matches) {
      ring.scrollBy({ left: by * (cards[0].offsetWidth + 14), behavior: reduceMotion ? "auto" : "smooth" });
      return;
    }
    turnTo(Math.round(goal) + by);
  };
  const shape = () => { orbit.classList.toggle("is-row", narrow.matches); draw(); };
  narrow.addEventListener("change", shape);
  shape();
  orbit.querySelectorAll("[data-turn]").forEach((b) => b.addEventListener("click", () => go(Number(b.dataset.turn))));

  // Scrolling: down (or right) goes to the next card, up (or left) to the one before. Once
  // the last card (or, going up, the first) is in front, the page scrolls on as usual.
  const PIXELS_PER_CARD = 200;
  const NEAR = 40; // how close to the cards the pointer has to be, in pixels
  const nearCards = (event) => cards.some((card) => {
    if (card.style.visibility === "hidden") return false;
    const box = card.getBoundingClientRect();
    return event.clientX > box.left - NEAR && event.clientX < box.right + NEAR
      && event.clientY > box.top - NEAR && event.clientY < box.bottom + NEAR;
  });
  let settle = 0;
  let endedAt = 0;
  document.getElementById("checks").addEventListener("wheel", (event) => {
    if (narrow.matches || event.ctrlKey || !nearCards(event)) return;
    const sideways = event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY);
    const raw = Math.abs(event.deltaX) > Math.abs(event.deltaY) ? event.deltaX : event.deltaY;
    if (!raw) return;
    const box = ring.getBoundingClientRect();
    if (!sideways && (box.top < 40 || box.bottom > window.innerHeight + 40)) return; // cards not in view yet
    const pixels = raw * (event.deltaMode === 1 ? 33 : event.deltaMode === 2 ? 400 : 1);
    const turns = Math.floor(Math.round(goal * 1000) / 1000 / many) * many;
    const here = goal - turns;
    const next = Math.min(many - 1, Math.max(0, here + Math.max(-1, Math.min(1, pixels / PIXELS_PER_CARD))));
    const atEnd = next === here;
    if (atEnd && !sideways) {
      // Let the same push of the wheel run out before the page moves on
      if (performance.now() - endedAt > 250) return;
      event.preventDefault();
      return;
    }
    event.preventDefault();
    if (next === 0 || next === many - 1) endedAt = performance.now();
    turnTo(turns + next);
    clearTimeout(settle);
    // One notch of a mouse wheel is enough for one card: come to rest in the direction of travel
    settle = setTimeout(() => turnTo(raw > 0 ? Math.ceil(goal - 0.2) : Math.floor(goal + 0.2)), 160);
  }, { passive: false });

  let grab = null;
  let dragged = false;
  ring.addEventListener("pointerdown", (event) => {
    dragged = false;
    if (!narrow.matches && event.button === 0) grab = { x: event.clientX, goal };
  });
  window.addEventListener("pointermove", (event) => {
    if (!grab) return;
    const moved = event.clientX - grab.x;
    if (Math.abs(moved) > 6) dragged = true;
    if (dragged) turnTo(grab.goal - moved / 390);
  });
  const release = () => {
    if (!grab) return;
    grab = null;
    if (dragged) turnTo(Math.round(goal));
  };
  window.addEventListener("pointerup", release);
  window.addEventListener("pointercancel", release);
  cards.forEach((card, i) => card.addEventListener("click", () => {
    if (narrow.matches || dragged) return;
    let o = wrap(i - Math.round(goal));
    if (o > many / 2) o -= many;
    if (o) turnTo(Math.round(goal) + o);
  }));
  ring.addEventListener("scroll", () => {
    if (narrow.matches) countTo(Math.min(many - 1, Math.round(ring.scrollLeft / (cards[0].offsetWidth + 14))));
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
