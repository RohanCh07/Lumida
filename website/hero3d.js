// Lumida hero, in 3D: a lighthouse whose beam reads your data.
//
// A lighthouse stands on a rock in a dark sea made of data values. Its beam turns, and the
// values it passes glow and fade like phosphor. Three values are wrong. When the beam reaches
// one, it slows and holds, the value burns amber and lifts out of its row, and a finding card
// appears over it, then flies up into the morning report, the way Lumida turns problems into a
// digest. After all three, the report stays a while, the values settle, and it starts again.
//
// WebGL through three.js (vendor/three.min.js, served by us). Everything is drawn here: no
// images, no models. Reduced motion shows one still frame; the loop pauses off screen and in
// background tabs. If WebGL2 isn't there, main.js draws the flat 2D hero instead (beacon.js).
//
// Plain ES module, no build step. Loaded by index.html after main.js.

const TAU = Math.PI * 2;
const SPEED = TAU / 17; // radians a second while sweeping: one turn in 17 s
const LAMP_Y = 10.15; // height of the lamp above the sea
const BEAM_WIDTH = 0.2; // the beam's half width in radians, for lighting the values

// The three wrong values, in the order the beam meets them, with the card each becomes.
// az: direction from the lighthouse (0 = right, PI/2 = towards the viewer); r: distance.
const WRONG = [
  { text: "customer_id 88412", az: Math.PI / 2 - 0.78, r: 9.5 },
  { text: "Ana@shop.example", az: Math.PI / 2 - 0.3, r: 12.5 },
  { text: "null", az: Math.PI / 2 + 0.24, r: 10.5 },
];

const hero = document.querySelector(".hero");
const stage = document.getElementById("hero-stage");
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

const fallback = (error) => {
  if (error) console.warn("Lumida hero: drawing the flat version instead.", error);
  stage?.replaceChildren();
  if (typeof window.LumidaHeroFallback === "function") window.LumidaHeroFallback();
};

if (hero && stage && !hero.classList.contains("hero--flat")) {
  start().catch(fallback);
}

async function start() {
  const probe = document.createElement("canvas");
  if (!probe.getContext("webgl2")) throw new Error("WebGL2 is not available");
  const THREE = await import("./vendor/three.min.js");
  if (hero.classList.contains("hero--flat")) return; // the fallback won the race
  if (document.fonts && document.fonts.load) {
    await Promise.race([
      document.fonts.load('400 32px "JetBrains Mono"'),
      new Promise((resolve) => setTimeout(resolve, 1500)),
    ]).catch(() => {});
  }
  const scene = createScene(THREE);
  hero.classList.add("hero--3d");
  scene.run();
}

// ------------------------------------------------------------------------------------------
function createScene(THREE) {
  const small = window.matchMedia("(max-width: 760px)").matches;
  const renderer = new THREE.WebGLRenderer({ antialias: !small, alpha: false, powerPreference: "high-performance" });
  renderer.setClearColor(0x09090b, 1);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.05;
  const canvas = renderer.domElement;
  canvas.setAttribute("aria-hidden", "true");
  stage.appendChild(canvas);

  const scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0x09090b, 0.0065);
  const camera = new THREE.PerspectiveCamera(30, 1, 0.5, 900);
  const CAM = new THREE.Vector3(0, 8.8, 42);
  camera.position.copy(CAM);
  camera.lookAt(0, 5.6, 0);

  const shared = {
    uBeam: { value: 0 },
    uTime: { value: 0 },
    uGlare: { value: 0 },
    uPulse: { value: null }, // set below: x, z of the value being read, progress, strength
  };
  const pulse = new THREE.Vector4(0, 1, 0, 0);
  shared.uPulse.value = pulse;
  WRONG.forEach((w) => { w.x = Math.cos(w.az) * w.r; w.z = Math.sin(w.az) * w.r; });
  const BEAM_GLSL = /* glsl */ `
    uniform float uBeam;
    float wrapAngle(float a) { return a - 6.2831853 * floor((a + 3.14159265) / 6.2831853); }
    // How much light the beam gives a point at azimuth az, distance d from the lighthouse.
    // The beam turns towards larger angles; what it has just passed keeps an afterglow.
    float beamWide(float az, float d, float width) {
      float off = wrapAngle(az - uBeam);
      float core = exp(-off * off / (width * width));
      float trail = off < 0.0 ? exp(off / 0.85) * 0.5 : 0.0;
      return max(core, trail) / (1.0 + d / 45.0);
    }
    float beamAt(float az, float d) { return beamWide(az, d, ${BEAM_WIDTH.toFixed(3)}); }
    // The leading edge of the beam on the water: a thin bright scan line.
    float scanAt(float az) {
      float off = wrapAngle(az - uBeam) - 0.02;
      return exp(-off * off / (0.028 * 0.028));
    }
  `;
  const NOISE_GLSL = /* glsl */ `
    float hash(vec3 p) { p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
    float noise(vec3 x) {
      vec3 i = floor(x); vec3 f = fract(x); f = f * f * (3.0 - 2.0 * f);
      return mix(mix(mix(hash(i), hash(i + vec3(1,0,0)), f.x), mix(hash(i + vec3(0,1,0)), hash(i + vec3(1,1,0)), f.x), f.y),
                 mix(mix(hash(i + vec3(0,0,1)), hash(i + vec3(1,0,1)), f.x), mix(hash(i + vec3(0,1,1)), hash(i + vec3(1,1,1)), f.x), f.y), f.z);
    }
    float fbm(vec3 p) { float v = 0.0; float a = 0.5; for (int i = 0; i < 5; i++) { v += a * noise(p); p *= 2.03; a *= 0.5; } return v; }
  `;

  // Sky: night with a lifted horizon, a warm glow around the lighthouse, a thin line of light
  // on the horizon, and a band of low cloud that the beam lights as it passes. -----------------
  const sky = new THREE.Mesh(
    new THREE.SphereGeometry(600, 48, 24),
    new THREE.ShaderMaterial({
      side: THREE.BackSide,
      depthWrite: false,
      fog: false,
      uniforms: { ...shared, uCam: { value: CAM } },
      vertexShader: /* glsl */ `
        varying vec3 vDir;
        void main() {
          vec4 w = modelMatrix * vec4(position, 1.0);
          vDir = w.xyz - cameraPosition;
          gl_Position = projectionMatrix * viewMatrix * w;
        }`,
      fragmentShader: /* glsl */ `
        uniform float uTime; uniform float uGlare; uniform vec3 uCam;
        varying vec3 vDir;
        ${BEAM_GLSL}
        ${NOISE_GLSL}
        void main() {
          vec3 d = normalize(vDir);
          float h = d.y;
          vec3 col = vec3(0.035, 0.035, 0.043);
          col += vec3(0.045, 0.042, 0.046) * exp(-max(h, 0.0) * 9.0);
          // where a ray at this height meets a dome of cloud around the lighthouse
          vec3 p = uCam + d * 95.0;
          float az = atan(p.z, p.x);
          float toward = exp(-pow(atan(d.x, -d.z) * 2.2, 2.0));
          col += vec3(0.10, 0.06, 0.02) * toward * exp(-max(h, 0.0) * 16.0) * 0.55;
          // low cloud: a band above the horizon, drifting slowly
          float band = smoothstep(-0.01, 0.05, h) * (1.0 - smoothstep(0.05, 0.32, h));
          float c = fbm(vec3(az * 3.2 + uTime * 0.006, h * 13.0, uTime * 0.02));
          c = smoothstep(0.42, 0.85, c) * band;
          float lit = beamAt(az, 60.0) * exp(-pow((p.y - ${LAMP_Y.toFixed(2)}) / 26.0, 2.0));
          col += c * vec3(0.05, 0.05, 0.055);
          col += c * lit * vec3(0.96, 0.78, 0.55) * 0.9;
          col += lit * vec3(0.25, 0.17, 0.08) * 0.11 * band;
          // the horizon line, brightest under the lamp
          float line = exp(-abs(h + 0.003) * 300.0);
          col += line * (0.008 + 0.2 * toward + 0.25 * uGlare * toward) * vec3(1.0, 0.82, 0.6);
          // the beam pointing at us lifts the whole sky a little
          col += uGlare * vec3(0.06, 0.04, 0.02) * (1.0 - smoothstep(0.0, 0.6, h));
          // grain, so the gradients don't band
          col += (hash(vec3(gl_FragCoord.xy, uTime)) - 0.5) * 0.012;
          gl_FragColor = vec4(col, 1.0);
        }`,
    }),
  );
  sky.renderOrder = -10;
  scene.add(sky);

  // Stars, faint, only high up --------------------------------------------------------------
  {
    const count = small ? 220 : 420;
    const pos = new Float32Array(count * 3);
    const seed = new Float32Array(count);
    const rand = seeded(7);
    for (let i = 0; i < count; i++) {
      const az = rand() * TAU;
      const h = 0.06 + Math.pow(rand(), 0.7) * 0.9;
      const r = 500;
      pos.set([Math.cos(az) * Math.cos(h) * r, Math.sin(h) * r, Math.sin(az) * Math.cos(h) * r], i * 3);
      seed[i] = rand();
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geo.setAttribute("aSeed", new THREE.BufferAttribute(seed, 1));
    const stars = new THREE.Points(
      geo,
      new THREE.ShaderMaterial({
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
        uniforms: { ...shared, uRatio: { value: 1 } },
        vertexShader: /* glsl */ `
          attribute float aSeed; uniform float uTime; uniform float uRatio; varying float vA;
          void main() {
            vec4 mv = modelViewMatrix * vec4(position, 1.0);
            gl_Position = projectionMatrix * mv;
            float tw = 0.65 + 0.35 * sin(uTime * (0.6 + aSeed * 1.7) + aSeed * 40.0);
            vA = (0.18 + 0.55 * aSeed * aSeed) * tw * smoothstep(20.0, 120.0, position.y);
            gl_PointSize = (0.8 + aSeed * 1.4) * uRatio;
          }`,
        fragmentShader: /* glsl */ `
          varying float vA;
          void main() { float d = length(gl_PointCoord - 0.5); float a = vA * smoothstep(0.5, 0.0, d); gl_FragColor = vec4(vec3(1.0), a); }`,
      }),
    );
    stars.renderOrder = -9;
    stars.userData.ratio = stars.material.uniforms.uRatio;
    scene.add(stars);
    shared.starRatio = stars.material.uniforms.uRatio;
  }

  // The sea: almost black water with glints under the lamp and where the beam passes ---------
  const sea = new THREE.Mesh(
    new THREE.PlaneGeometry(900, 900, 1, 1),
    new THREE.ShaderMaterial({
      depthWrite: true,
      uniforms: { ...shared, uCam: { value: CAM } },
      vertexShader: /* glsl */ `
        varying vec3 vW;
        void main() { vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }`,
      fragmentShader: /* glsl */ `
        uniform float uTime; uniform float uGlare; uniform vec3 uCam; uniform vec4 uPulse;
        varying vec3 vW;
        ${BEAM_GLSL}
        ${NOISE_GLSL}
        void main() {
          vec3 toP = vW - uCam;
          float dist = length(toP);
          vec3 col = vec3(0.028, 0.028, 0.034);
          // ripples, stretched across the view so they read as distance
          float rip = noise(vec3(vW.x * 0.55, vW.z * 2.4 + uTime * 0.35, uTime * 0.25));
          float rip2 = noise(vec3(vW.x * 1.7 + 3.0, vW.z * 6.0 - uTime * 0.6, uTime * 0.4));
          float glint = pow(max(0.0, rip * 0.65 + rip2 * 0.5 - 0.35), 3.0);
          // the lamp's reflection: a column of glints between the lighthouse and the viewer
          vec2 a = normalize(toP.xz);
          vec2 b = normalize(-uCam.xz);
          float side = a.x * b.y - a.y * b.x;
          float column = exp(-side * side / 0.0009) * step(0.0, dot(a, b));
          float beyond = smoothstep(${"36.0"}, 46.0, dist);
          col += column * glint * vec3(1.0, 0.72, 0.4) * (0.9 + 2.4 * uGlare) * (1.0 - beyond * 0.7);
          col += column * vec3(0.06, 0.035, 0.012) * (0.4 + uGlare);
          // the beam's light scattered on the water around the lighthouse
          float az = atan(vW.z, vW.x);
          float r = length(vW.xz);
          float reach = smoothstep(4.0, 9.0, r) * (1.0 - smoothstep(38.0, 100.0, r));
          float lit = beamWide(az, r, 0.3) * reach;
          col += lit * (0.26 + glint * 2.6) * vec3(0.96, 0.78, 0.55);
          col += scanAt(az) * reach * (0.55 + glint * 2.0) * vec3(1.0, 0.86, 0.66) / (1.0 + r / 25.0);
          // a found value: light runs along the water from the rock to it, then rings out
          vec2 target = uPulse.xy;
          float prog = uPulse.z;
          float t = clamp(dot(vW.xz, target) / dot(target, target), 0.0, 1.0);
          float dl = length(vW.xz - target * t);
          float along = step(t, min(prog, 1.0)) * smoothstep(0.2, 1.0, r);
          float spark = exp(-pow(length(vW.xz - target * min(prog, 1.0)), 2.0) / 0.35);
          float ringR = max(0.0, prog - 1.0) * 3.2;
          float ring = exp(-pow(length(vW.xz - target) - ringR, 2.0) / 0.06) * (1.0 - smoothstep(1.0, 2.0, prog)) * step(1.0, prog);
          col += uPulse.w * (exp(-dl * dl / 0.03) * along * 0.35 + spark * 1.4 + ring * 0.8) * vec3(0.96, 0.62, 0.1);
          // fade into the night towards the horizon
          col = mix(col, vec3(0.06, 0.055, 0.058), smoothstep(60.0, 420.0, dist) * 0.6);
          gl_FragColor = vec4(col, 1.0);
        }`,
    }),
  );
  sea.rotation.x = -Math.PI / 2;
  scene.add(sea);

  // Light ---------------------------------------------------------------------------------
  scene.add(new THREE.HemisphereLight(0x2a2a30, 0x050506, 0.9));
  const moon = new THREE.DirectionalLight(0xdfe1e6, 0.55);
  moon.position.set(-30, 40, 24);
  scene.add(moon);
  const rim = new THREE.DirectionalLight(0xf5d0a9, 1.9);
  rim.position.set(22, 18, -30);
  scene.add(rim);
  const lampLight = new THREE.PointLight(0xffc98a, 38, 0, 2);
  lampLight.position.set(0, LAMP_Y, 0);
  scene.add(lampLight);

  // The lighthouse ------------------------------------------------------------------------
  const lighthouse = buildLighthouse(THREE, shared);
  scene.add(lighthouse.group);

  // The beam: two cones of light from the lens, a narrow core inside a wide soft one --------
  const beam = new THREE.Group();
  beam.position.set(0, LAMP_Y, 0);
  const beamMaterial = (strength, width) =>
    new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
      fog: false,
      uniforms: { ...shared, uStrength: { value: strength }, uWidth: { value: width } },
      vertexShader: /* glsl */ `
        attribute float aT; varying float vT; varying vec3 vN; varying vec3 vV; varying vec3 vW;
        void main() {
          vT = aT;
          vec4 w = modelMatrix * vec4(position, 1.0);
          vW = w.xyz;
          vN = normalize(mat3(modelMatrix) * normal);
          vV = cameraPosition - w.xyz;
          gl_Position = projectionMatrix * viewMatrix * w;
        }`,
      fragmentShader: /* glsl */ `
        uniform float uTime; uniform float uStrength;
        varying float vT; varying vec3 vN; varying vec3 vV; varying vec3 vW;
        ${NOISE_GLSL}
        void main() {
          float facing = abs(dot(normalize(vN), normalize(vV)));
          float soft = pow(facing, 2.2);
          float along = pow(1.0 - vT, 1.7) * smoothstep(0.0, 0.025, vT);
          float dust = 0.62 + 0.55 * fbm(vec3(vW.x * 0.18, vW.y * 0.25 - uTime * 0.15, vW.z * 0.18 + uTime * 0.05));
          float nearEye = smoothstep(5.0, 22.0, length(vV));
          float a = soft * along * dust * uStrength * nearEye;
          vec3 col = mix(vec3(1.0, 0.86, 0.64), vec3(0.96, 0.66, 0.24), smoothstep(0.0, 0.8, vT));
          gl_FragColor = vec4(col, a);
        }`,
    });
  const cone = (length, endRadius, strength) => {
    const geo = new THREE.CylinderGeometry(endRadius, 0.18, length, 64, 1, true);
    geo.rotateZ(-Math.PI / 2);
    geo.translate(length / 2, 0, 0);
    const p = geo.attributes.position;
    const t = new Float32Array(p.count);
    for (let i = 0; i < p.count; i++) t[i] = p.getX(i) / length;
    geo.setAttribute("aT", new THREE.BufferAttribute(t, 1));
    const mesh = new THREE.Mesh(geo, beamMaterial(strength));
    mesh.renderOrder = 5;
    return mesh;
  };
  // tipped a little towards the sea, so the light visibly falls on the values it reads
  const tilt = new THREE.Group();
  tilt.rotation.z = -0.24;
  beam.add(tilt);
  tilt.add(cone(78, 78 * 0.13, 0.32));
  tilt.add(cone(70, 70 * 0.045, 0.55));
  scene.add(beam);

  // Glow around the lamp: sprites drawn from canvas gradients, and a long thin flare along the
  // horizon that brightens as the beam turns towards us. -------------------------------------
  const glowTexture = makeTexture(THREE, 256, 256, (ctx, w, h) => {
    const g = ctx.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, w / 2);
    g.addColorStop(0, "rgba(255,255,255,1)");
    g.addColorStop(0.08, "rgba(255,236,205,0.85)");
    g.addColorStop(0.25, "rgba(245,190,120,0.32)");
    g.addColorStop(0.55, "rgba(245,158,11,0.08)");
    g.addColorStop(1, "rgba(245,158,11,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  });
  const streakTexture = makeTexture(THREE, 512, 32, (ctx, w, h) => {
    const g = ctx.createLinearGradient(0, 0, w, 0);
    g.addColorStop(0, "rgba(245,158,11,0)");
    g.addColorStop(0.35, "rgba(245,190,120,0.25)");
    g.addColorStop(0.5, "rgba(255,240,220,1)");
    g.addColorStop(0.65, "rgba(245,190,120,0.25)");
    g.addColorStop(1, "rgba(245,158,11,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    const v = ctx.createLinearGradient(0, 0, 0, h);
    v.addColorStop(0, "rgba(0,0,0,1)");
    v.addColorStop(0.5, "rgba(0,0,0,0)");
    v.addColorStop(1, "rgba(0,0,0,1)");
    ctx.globalCompositeOperation = "destination-out";
    ctx.fillStyle = v;
    ctx.fillRect(0, 0, w, h);
  });
  const sprite = (texture, opacity) => {
    const s = new THREE.Sprite(
      new THREE.SpriteMaterial({ map: texture, color: 0xffffff, transparent: true, opacity, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending, fog: false }),
    );
    s.position.set(0, LAMP_Y, 0);
    s.renderOrder = 20;
    scene.add(s);
    return s;
  };
  const core = sprite(glowTexture, 1);
  const halo = sprite(glowTexture, 0.55);
  const bloom = sprite(glowTexture, 0.2);
  const streak = sprite(streakTexture, 0.3);

  // The sea of values ------------------------------------------------------------------------
  const values = buildValues(THREE, shared, BEAM_GLSL, small);
  scene.add(values.mesh);

  // Sizing --------------------------------------------------------------------------------
  let width = 0;
  let height = 0;
  let ratio = 1;
  let compact = false; // phones and narrow windows: no report, cards fade where they appear
  const layout = () => {
    const box = hero.getBoundingClientRect();
    width = Math.max(1, Math.round(box.width));
    height = Math.max(1, Math.round(box.height));
    compact = width < 1100;
    const portrait = width / height < 0.9;
    ratio = Math.min(window.devicePixelRatio || 1, small ? 1.5 : 2) * quality;
    renderer.setPixelRatio(ratio);
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.fov = portrait ? 54 : width < 1100 ? 34 : 30;
    // Where the lighthouse stands on screen: right of the copy on wide screens, above it on
    // phones. The camera keeps looking at the lighthouse and the picture is shifted.
    const fx = portrait ? (width < 600 ? 0.34 : 0.5) : width < 1100 ? 0.66 : 0.62;
    const fy = portrait ? 0.27 : 0.5;
    camera.setViewOffset(width, height, width / 2 - fx * width, height / 2 - fy * height, width, height);
    camera.updateProjectionMatrix();
    shared.starRatio.value = ratio;
    // Keep the values quiet behind the headline
    const copy = document.getElementById("hero-copy");
    if (copy) {
      const c = copy.getBoundingClientRect();
      const inner = copy.querySelector("h1");
      const top = inner ? inner.getBoundingClientRect().top : c.top;
      const cx = (c.left + Math.min(c.width, 620) / 2 - box.left) / width;
      const bottom = Math.min(box.bottom, c.bottom + height * 0.18);
      const cy = ((top + bottom) / 2 - box.top) / height;
      values.calm.value.set(cx * 2 - 1, 1 - cy * 2, (Math.min(c.width, 620) / width) * 1.35, ((bottom - top) / height) * 1.25);
    }
    cards.measure();
  };

  // Cards and the report -----------------------------------------------------------------
  const cards = createCards(hero);

  // The story, as a small state machine ---------------------------------------------------
  const order = WRONG.map((w, i) => i);
  const firstAz = WRONG[0].az;
  let phi = firstAz - 1.7;
  let speed = 1;
  let state = "sweep";
  let target = 0;
  let stateTime = 0;
  const lift = WRONG.map(() => 0);
  const burn = WRONG.map(() => 0);
  const ahead = (to, from) => ((to - from) % TAU + TAU) % TAU; // forward distance in [0, TAU)
  const clamp01 = (x) => Math.min(1, Math.max(0, x));
  const ease = (x) => 1 - Math.pow(1 - clamp01(x), 3);

  const step = (dt) => {
    stateTime += dt;
    if (state === "sweep") {
      speed = Math.min(1, speed + dt * 0.9);
      if (target < order.length) {
        if (ahead(WRONG[target].az, phi) < 0.55) state = "approach";
      } else if (stateTime > 9) {
        state = "reset";
        stateTime = 0;
        cards.clear();
      }
    } else if (state === "approach") {
      const left = ahead(WRONG[target].az, phi);
      if (left < 0.003 || left > TAU - 0.2) {
        phi = WRONG[target].az;
        speed = 0;
        state = "hold";
        stateTime = 0;
      } else {
        speed = Math.max(0.035, Math.min(1, Math.pow(left / 0.55, 0.8)));
      }
    } else if (state === "hold") {
      burn[target] = ease(stateTime / 0.8);
      pulse.set(WRONG[target].x, WRONG[target].z, stateTime / 0.8, 1);
      if (stateTime > 1.0) {
        state = "lift";
        stateTime = 0;
      }
    } else if (state === "lift") {
      lift[target] = ease(stateTime / 1.3);
      pulse.set(WRONG[target].x, WRONG[target].z, 1.25 + stateTime * 0.6, Math.max(0, 1 - stateTime / 1.6));
      if (stateTime > 0.45) cards.show(target);
      if (stateTime > 2.1) {
        cards.dock(target, compact);
        state = "release";
        stateTime = 0;
        target += 1;
      }
    } else if (state === "release") {
      pulse.w = 0;
      speed = ease(stateTime / 1.4) * 0.999;
      if (stateTime > 1.4) {
        state = "sweep";
        stateTime = 0;
      }
    } else if (state === "reset") {
      for (let i = 0; i < lift.length; i++) {
        lift[i] *= Math.pow(0.12, dt);
        burn[i] *= Math.pow(0.2, dt);
      }
      if (stateTime > 1.8) {
        lift.fill(0);
        burn.fill(0);
        target = 0;
        state = "sweep";
        stateTime = 0;
      }
    }
    phi += SPEED * speed * dt;
    if (phi > TAU * 4) phi -= TAU * 2;
  };

  // One frame --------------------------------------------------------------------------------
  const tmp = new THREE.Vector3();
  const render = (time) => {
    shared.uTime.value = time;
    shared.uBeam.value = phi;
    beam.rotation.y = -phi;
    // How directly the beam points at the viewer
    const toEye = Math.atan2(CAM.z, CAM.x);
    const facing = Math.cos(phi - toEye);
    const glare = Math.pow(Math.max(0, facing), 22);
    shared.uGlare.value = glare;
    const flicker = 1 + Math.sin(time * 7.3) * 0.015 + Math.sin(time * 3.1) * 0.01;
    core.scale.setScalar((0.9 + glare * 2.2) * flicker);
    halo.scale.setScalar(4.6 + glare * 7);
    halo.material.opacity = 0.5 + glare * 0.4;
    bloom.scale.setScalar(16 + glare * 26);
    bloom.material.opacity = 0.14 + glare * 0.3;
    streak.scale.set(46 + glare * 50, 0.55 + glare * 0.9, 1);
    streak.material.opacity = 0.18 + glare * 0.75 + Math.max(0, facing) * 0.08;
    lampLight.intensity = 34 + glare * 30;
    lighthouse.update(phi, glare);
    for (let i = 0; i < WRONG.length; i++) values.lift.value[i].set(lift[i], burn[i], 0);
    renderer.render(scene, camera);
    // Cards follow their values while they hang over them
    cards.follow((k) => {
      tmp.copy(values.wrongPosition(k, lift[k])).project(camera);
      return { x: (tmp.x * 0.5 + 0.5) * width, y: (-tmp.y * 0.5 + 0.5) * height };
    });
  };

  let reduceMotionDebug = false;
  // Quality: drop the resolution if frames are slow --------------------------------------------
  let quality = 1;
  let slowFrames = 0;
  let measured = 0;

  // The loop --------------------------------------------------------------------------------
  let visible = true;
  let frame = 0;
  let last = 0;
  let clock = 0;
  const tick = (now) => {
    frame = 0;
    if (!visible || document.hidden) return;
    const dt = last ? Math.min(0.05, (now - last) / 1000) : 1 / 60;
    if (last && measured < 240) {
      measured += 1;
      slowFrames += now - last > 26 ? 1 : 0;
      if (measured === 240 && slowFrames > 120 && quality > 0.6) {
        quality = 0.65;
        layout();
      }
    }
    last = now;
    clock += dt;
    step(dt);
    render(clock);
    frame = requestAnimationFrame(tick);
  };
  const resume = () => {
    if (!frame && visible && !document.hidden && !reduceMotion) {
      last = 0;
      frame = requestAnimationFrame(tick);
    }
  };

  // Reduced motion: one still frame, the beam on the email, its value lifted, the report full.
  const still = () => {
    phi = WRONG[1].az;
    lift.fill(0);
    burn.fill(0);
    lift[1] = 1;
    burn[1] = 1;
    burn[0] = 0.6;
    burn[2] = 0.6;
    if (compact) {
      cards.show(1, true);
    } else {
      [0, 1, 2].forEach((k) => cards.dock(k, false, true));
    }
    render(4);
  };

  // For checking the story frame by frame in a test browser: add #hero-debug to the address.
  if (location.hash === "#hero-debug") {
    window.__lumidaHero = {
      advance(seconds) { for (let t = 0; t < seconds; t += 1 / 30) { clock += 1 / 30; step(1 / 30); } render(clock); },
      state: () => ({ state, target, phi }),
    };
    reduceMotionDebug = true;
  }

  const run = () => {
    layout();
    if (reduceMotionDebug) { render(0); return; }
    if (reduceMotion) {
      still();
    } else {
      resume();
    }
    let resizing = 0;
    window.addEventListener("resize", () => {
      cancelAnimationFrame(resizing);
      resizing = requestAnimationFrame(() => {
        layout();
        if (reduceMotion) render(4);
      });
    }, { passive: true });
    if ("IntersectionObserver" in window) {
      new IntersectionObserver((entries) => {
        visible = entries[0].isIntersecting;
        resume();
      }).observe(hero);
    }
    document.addEventListener("visibilitychange", resume);
    canvas.addEventListener("webglcontextlost", (event) => {
      event.preventDefault();
      cancelAnimationFrame(frame);
      frame = 0;
      visible = false;
    });
    // Scroll: the copy blurs away and the scene sinks as the next section rises
    if (!reduceMotion) {
      let queued = false;
      const onScroll = () => {
        if (queued) return;
        queued = true;
        requestAnimationFrame(() => {
          queued = false;
          const p = Math.min(1, Math.max(0, window.scrollY / Math.max(1, height)));
          hero.style.setProperty("--hero-p", p.toFixed(3));
        });
      };
      window.addEventListener("scroll", onScroll, { passive: true });
      onScroll();
    }
  };

  return { run };
}

// ------------------------------------------------------------------------------------------
// The lighthouse: a tapered white tower with two graphite bands, on a rock; a gallery with a
// railing; a lantern room of Fresnel glass around the lamp; a dark dome with a vent and rod.
function buildLighthouse(THREE, shared) {
  const group = new THREE.Group();
  const white = new THREE.Color(0xe9e7e2);
  const band = new THREE.Color(0x2a2a2f);
  const iron = new THREE.MeshStandardMaterial({ color: 0x1d1d22, metalness: 0.65, roughness: 0.38 });
  const ironLight = new THREE.MeshStandardMaterial({ color: 0x2a2a30, metalness: 0.5, roughness: 0.45 });

  // Rock: a few boulders, faceted
  const rockMaterial = new THREE.MeshStandardMaterial({ color: 0x18181b, roughness: 0.82, metalness: 0.05 });
  const boulder = (radius, detail, sx, sy, sz, x, y, z, seed) => {
    const geo = new THREE.SphereGeometry(radius, 24 * detail, 12 * detail);
    geo.rotateY(Math.PI / 2);
    const p = geo.attributes.position;
    const rand = seeded(seed);
    const bumps = Array.from({ length: 14 }, (_, j) => [rand() * 2 - 1, rand() * 2 - 1, rand() * 2 - 1, (0.6 + rand() * 1.4) * (1 + j * 0.35)]);
    for (let i = 0; i < p.count; i++) {
      const vx = p.getX(i), vy = p.getY(i), vz = p.getZ(i);
      let k = 1;
      for (const [bx, by, bz, f] of bumps) k += (0.11 / f) * Math.sin((vx * bx + vy * by + vz * bz) * f * 3.1 + f * 7.0);
      p.setXYZ(i, vx * k * sx, Math.max(vy * k * sy, -0.6), vz * k * sz);
    }
    geo.computeVertexNormals();
    const mesh = new THREE.Mesh(geo, rockMaterial);
    mesh.position.set(x, y, z);
    group.add(mesh);
  };
  boulder(1, 6, 4.9, 1.9, 3.9, 0, -0.35, 0, 3);
  boulder(1, 6, 2.2, 0.9, 1.9, 4.6, -0.15, 1.6, 5);
  boulder(1, 6, 1.6, 0.7, 1.4, -4.4, -0.1, 2.2, 9);
  boulder(1, 6, 1.1, 0.55, 1.0, 2.2, -0.05, 4.1, 11);

  // Tower: a lathe whose colours change in sharp bands
  const BASE = 1.0;
  const TOP = 9.0;
  const radiusAt = (y) => {
    const t = (y - BASE) / (TOP - BASE);
    return 1.04 + 0.5 * Math.pow(1 - t, 1.3);
  };
  const edges = [BASE, 3.3, 4.35, 5.95, 7.0, TOP];
  const ys = [];
  for (let y = BASE; y <= TOP + 1e-6; y += 0.25) ys.push(y);
  edges.forEach((e) => { ys.push(e - 0.003, e + 0.003); });
  const profile = [...new Set(ys.map((y) => Math.min(TOP, Math.max(BASE, y)).toFixed(4)))].map(Number).sort((a, b) => a - b);
  const points = [new THREE.Vector2(0.001, BASE), ...profile.map((y) => new THREE.Vector2(radiusAt(y), y)), new THREE.Vector2(0.001, TOP)];
  const towerGeo = new THREE.LatheGeometry(points, 96);
  const colors = new Float32Array(towerGeo.attributes.position.count * 3);
  const isBand = (y) => (y > 3.3 && y < 4.35) || (y > 5.95 && y < 7.0);
  for (let i = 0; i < towerGeo.attributes.position.count; i++) {
    const y = towerGeo.attributes.position.getY(i);
    const shade = 0.72 + 0.28 * Math.min(1, (y - BASE) / (TOP - BASE));
    (isBand(y) ? band : white).clone().multiplyScalar(shade).toArray(colors, i * 3);
  }
  towerGeo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  const tower = new THREE.Mesh(towerGeo, new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.72, metalness: 0 }));
  group.add(tower);

  // Plinth, door and windows facing the viewer
  const plinth = new THREE.Mesh(new THREE.CylinderGeometry(1.72, 1.85, 0.5, 64), ironLight);
  plinth.position.y = BASE + 0.1;
  group.add(plinth);
  const opening = new THREE.MeshStandardMaterial({ color: 0x0b0b0d, roughness: 0.6 });
  const door = new THREE.Mesh(new THREE.BoxGeometry(0.62, 1.05, 0.2), opening);
  door.position.set(0, BASE + 0.85, radiusAt(BASE + 0.85) - 0.04);
  group.add(door);
  const windowGlow = new THREE.MeshBasicMaterial({ color: 0xf5c48a });
  [[2.55, 0, opening], [5.1, 0, opening], [7.85, 0, windowGlow]].forEach(([y, , material]) => {
    const w = new THREE.Mesh(new THREE.BoxGeometry(0.26, 0.42, 0.2), material);
    w.position.set(0, y, radiusAt(y) - 0.05);
    group.add(w);
  });

  // Gallery: corbel, deck, railing
  const corbel = new THREE.Mesh(new THREE.CylinderGeometry(1.66, 1.04, 0.42, 64), ironLight);
  corbel.position.y = TOP - 0.13;
  group.add(corbel);
  const deck = new THREE.Mesh(new THREE.CylinderGeometry(1.7, 1.7, 0.14, 64), iron);
  deck.position.y = TOP + 0.13;
  group.add(deck);
  [TOP + 0.55, TOP + 0.85].forEach((y, i) => {
    const rail = new THREE.Mesh(new THREE.TorusGeometry(1.64, i ? 0.028 : 0.018, 6, 96), iron);
    rail.rotation.x = Math.PI / 2;
    rail.position.y = y;
    group.add(rail);
  });
  const posts = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.022, 0.022, 0.66, 6), iron, 30);
  const m = new THREE.Matrix4();
  for (let i = 0; i < 30; i++) {
    const a = (i / 30) * TAU;
    m.makeTranslation(Math.cos(a) * 1.64, TOP + 0.53, Math.sin(a) * 1.64);
    posts.setMatrixAt(i, m);
  }
  group.add(posts);

  // Lantern room: a low wall, Fresnel glass, astragals, a top ring
  const wall = new THREE.Mesh(new THREE.CylinderGeometry(1.0, 1.0, 0.44, 64), ironLight);
  wall.position.y = TOP + 0.42;
  group.add(wall);
  const glassHeight = 1.16;
  const glassY = LAMP_Y;
  const glass = new THREE.Mesh(
    new THREE.CylinderGeometry(0.9, 0.9, glassHeight, 96, 1, true),
    new THREE.ShaderMaterial({
      uniforms: { ...shared, uLamp: { value: new THREE.Vector3(0, LAMP_Y, 0) } },
      vertexShader: /* glsl */ `
        varying vec3 vW; varying vec3 vN;
        void main() { vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; vN = normalize(mat3(modelMatrix) * normal); gl_Position = projectionMatrix * viewMatrix * w; }`,
      fragmentShader: /* glsl */ `
        uniform float uBeam; uniform float uGlare; uniform float uTime; uniform vec3 uLamp;
        varying vec3 vW; varying vec3 vN;
        void main() {
          vec3 rel = vW - uLamp;
          float az = atan(rel.z, rel.x);
          float off = az - uBeam; off -= 6.2831853 * floor((off + 3.14159265) / 6.2831853);
          // the bullseye of the lens panel that faces the beam
          vec2 q = vec2(off * 0.9, rel.y);
          float d = length(q);
          float rings = 0.5 + 0.5 * cos(d * 46.0);
          float panel = exp(-d * d / 0.16);
          // horizontal prisms all round
          float prisms = 0.5 + 0.5 * cos(rel.y * 58.0);
          float back = 0.55 + 0.45 * cos(off);
          vec3 warm = vec3(0.96, 0.62, 0.18);
          vec3 hot = vec3(1.0, 0.93, 0.8);
          vec3 col = warm * (0.22 + 0.18 * prisms) * back;
          col += mix(warm, hot, panel) * panel * (0.7 + 0.6 * rings) * 1.25;
          col += hot * uGlare * 0.5;
          float edge = 1.0 - smoothstep(0.42, 0.58, abs(rel.y));
          gl_FragColor = vec4(col * (0.55 + 0.45 * edge), 1.0);
        }`,
    }),
  );
  glass.position.y = glassY;
  group.add(glass);
  for (let i = 0; i < 10; i++) {
    const a = (i / 10) * TAU + 0.15;
    const bar = new THREE.Mesh(new THREE.BoxGeometry(0.05, glassHeight, 0.05), iron);
    bar.position.set(Math.cos(a) * 0.92, glassY, Math.sin(a) * 0.92);
    bar.rotation.y = -a;
    group.add(bar);
  }
  [glassY - glassHeight / 2, glassY + glassHeight / 2].forEach((y) => {
    const ring = new THREE.Mesh(new THREE.CylinderGeometry(0.97, 0.97, 0.07, 64), iron);
    ring.position.y = y;
    group.add(ring);
  });

  // Dome, vent ball and lightning rod
  const domeGeo = new THREE.SphereGeometry(1.04, 64, 20, 0, TAU, 0, Math.PI / 2);
  domeGeo.scale(1, 0.78, 1);
  const dome = new THREE.Mesh(domeGeo, new THREE.MeshStandardMaterial({ color: 0x18181c, metalness: 0.75, roughness: 0.32 }));
  dome.position.y = glassY + glassHeight / 2 + 0.02;
  group.add(dome);
  const vent = new THREE.Mesh(new THREE.SphereGeometry(0.15, 24, 12), iron);
  vent.position.y = dome.position.y + 0.86;
  group.add(vent);
  const rod = new THREE.Mesh(new THREE.CylinderGeometry(0.018, 0.024, 0.8, 8), iron);
  rod.position.y = vent.position.y + 0.45;
  group.add(rod);

  // The bulb itself
  const bulb = new THREE.Mesh(new THREE.SphereGeometry(0.2, 24, 16), new THREE.MeshBasicMaterial({ color: 0xfff3e0 }));
  bulb.position.y = LAMP_Y;
  group.add(bulb);

  return {
    group,
    update(phi, glare) {
      windowGlow.color.setRGB(0.55 + glare * 0.2, 0.37, 0.18);
    },
  };
}

// ------------------------------------------------------------------------------------------
// The sea of values: thousands of short data values standing on the water in rings around the
// lighthouse, like the rows of a table seen from its edge. Drawn as instanced quads that sample
// one texture of text, so they cost one draw call.
function buildValues(THREE, shared, BEAM_GLSL, small) {
  const COLS = 8;
  const ROWS = 32;
  const CELL_W = 256;
  const CELL_H = 64;
  const rand = seeded(20261212);
  const names = ["ana", "jonas", "mei", "lucas", "amara", "noah", "priya", "elif", "mateo", "sofia", "kenji", "lea", "omar", "ines", "ravi", "hana", "theo", "zara"];
  const makers = [
    () => `#${10400 + Math.floor(rand() * 900)}`,
    () => `${names[Math.floor(rand() * names.length)]}${rand() < 0.4 ? Math.floor(rand() * 90) : ""}@shop.example`,
    () => ["DE", "US", "FR", "IN", "JP", "BR", "GB", "NL"][Math.floor(rand() * 8)],
    () => ["shipped", "paid", "pending", "shipped", "paid", "refunded"][Math.floor(rand() * 6)],
    () => (12 + rand() * 480).toFixed(2),
    () => `2026-${rand() < 0.5 ? 11 : 12}-${String(1 + Math.floor(rand() * 28)).padStart(2, "0")}`,
    () => String(10000 + Math.floor(rand() * 89999)),
    () => `${1 + Math.floor(rand() * 3)}`,
  ];
  const texts = [];
  const cells = COLS * ROWS - WRONG.length;
  for (let i = 0; i < cells; i++) texts.push(makers[i % makers.length]());
  WRONG.forEach((w) => texts.push(w.text));
  const firstWrongCell = cells;

  const atlas = document.createElement("canvas");
  atlas.width = COLS * CELL_W;
  atlas.height = ROWS * CELL_H;
  const ctx = atlas.getContext("2d");
  ctx.fillStyle = "#fff";
  ctx.textBaseline = "middle";
  ctx.textAlign = "center";
  texts.forEach((text, i) => {
    const size = text.length > 14 ? 27 : 31;
    ctx.font = `400 ${size}px "JetBrains Mono", ui-monospace, monospace`;
    const x = (i % COLS) * CELL_W + CELL_W / 2;
    const y = Math.floor(i / COLS) * CELL_H + CELL_H / 2;
    ctx.fillText(text, x, y, CELL_W - 12);
  });
  const texture = new THREE.CanvasTexture(atlas);
  texture.generateMipmaps = true;
  texture.minFilter = THREE.LinearMipmapLinearFilter;
  texture.magFilter = THREE.LinearFilter;
  texture.anisotropy = 4;

  // Places: rings around the rock; none right in front of the camera, none crowding a wrong one
  const wrongPos = WRONG.map((w) => new THREE.Vector3(Math.cos(w.az) * w.r, 0.32, Math.sin(w.az) * w.r));
  const keep = small ? 0.3 : 0.5;
  const offsets = [];
  const cellsOf = [];
  const seeds = [];
  const kinds = [];
  const scales = [];
  for (let r = 6.2; r < 70; r += 1.15 + r * 0.012) {
    const step = 1.75 + r * 0.004;
    const n = Math.floor((TAU * r) / step);
    const turn = rand() * TAU;
    for (let i = 0; i < n; i++) {
      if (rand() > keep * (r > 40 ? 0.7 : 1)) continue;
      const a = turn + (i / n) * TAU + (rand() - 0.5) * 0.01;
      const x = Math.cos(a) * r;
      const z = Math.sin(a) * r;
      if (z > 25) continue;
      if (wrongPos.some((p) => Math.hypot(p.x - x, p.z - z) < 1.9)) continue;
      offsets.push(x, 0.3 + (rand() - 0.5) * 0.06, z);
      cellsOf.push(Math.floor(rand() * cells));
      seeds.push(rand());
      kinds.push(0);
      scales.push(0.34);
    }
  }
  WRONG.forEach((w, k) => {
    offsets.push(wrongPos[k].x, wrongPos[k].y, wrongPos[k].z);
    cellsOf.push(firstWrongCell + k);
    seeds.push(rand());
    kinds.push(k + 1);
    scales.push(0.5);
  });

  const geo = new THREE.InstancedBufferGeometry();
  const plane = new THREE.PlaneGeometry(1, 1);
  geo.index = plane.index;
  geo.setAttribute("position", plane.attributes.position);
  geo.setAttribute("uv", plane.attributes.uv);
  geo.setAttribute("aOffset", new THREE.InstancedBufferAttribute(new Float32Array(offsets), 3));
  geo.setAttribute("aCell", new THREE.InstancedBufferAttribute(new Float32Array(cellsOf), 1));
  geo.setAttribute("aSeed", new THREE.InstancedBufferAttribute(new Float32Array(seeds), 1));
  geo.setAttribute("aKind", new THREE.InstancedBufferAttribute(new Float32Array(kinds), 1));
  geo.setAttribute("aScale", new THREE.InstancedBufferAttribute(new Float32Array(scales), 1));
  geo.instanceCount = kinds.length;

  const lift = { value: WRONG.map(() => new THREE.Vector3()) };
  const calm = { value: new THREE.Vector4(-0.5, 0, 0.6, 0.5) };
  const material = new THREE.ShaderMaterial({
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    uniforms: { ...shared, uMap: { value: texture }, uLift: lift, uCalm: calm, uAtlas: { value: new THREE.Vector2(COLS, ROWS) } },
    vertexShader: /* glsl */ `
      attribute vec3 aOffset; attribute float aCell; attribute float aSeed; attribute float aKind; attribute float aScale;
      uniform float uTime; uniform vec3 uLift[${WRONG.length}]; uniform vec4 uCalm; uniform vec2 uAtlas;
      varying vec2 vUv; varying float vLight; varying float vHot; varying float vFade;
      ${BEAM_GLSL}
      void main() {
        vec3 p = aOffset;
        float lift = 0.0; float burn = 0.0;
        if (aKind > 0.5) {
          int k = int(aKind + 0.5) - 1;
          vec3 L = k == 0 ? uLift[0] : (k == 1 ? uLift[1] : uLift[2]);
          lift = L.x; burn = L.y;
        }
        p.y += lift * 2.4 + sin(uTime * 0.7 + aSeed * 6.2831) * 0.035 * (1.0 - lift);
        float az = atan(p.z, p.x);
        float light = beamAt(az, length(p.xz));
        float scan = scanAt(az);
        // being read: values in the beam brighten, grow and rise a little
        p.y += (light * 0.22 + scan * 0.18) * (1.0 - lift);
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        float s = aScale * (1.0 + lift * 0.35 + (light * 0.4 + scan * 0.25) * (1.0 - lift));
        mv.xy += position.xy * vec2(s * 4.0, s);
        gl_Position = projectionMatrix * mv;
        float col = mod(aCell, uAtlas.x);
        float row = floor(aCell / uAtlas.x);
        vUv = vec2((col + uv.x) / uAtlas.x, 1.0 - (row + 1.0 - uv.y) / uAtlas.y);
        float depth = -mv.z;
        vFade = smoothstep(110.0, 36.0, depth) * smoothstep(4.0, 12.0, depth);
        vec2 ndc = gl_Position.xy / gl_Position.w;
        vec2 q = (ndc - uCalm.xy) / uCalm.zw;
        float c = dot(q, q);
        float calm = c >= 1.0 ? 1.0 : 0.12 + 0.88 * c * c;
        float twinkle = 0.85 + 0.15 * sin(uTime * 1.3 + aSeed * 40.0);
        vLight = (light * 1.3 + scan * 0.8) * mix(calm, 1.0, burn) * twinkle + burn * 1.6;
        vHot = max(burn, step(0.5, aKind) * smoothstep(0.2, 0.7, light));
        vFade *= mix(calm, 1.0, max(burn, step(0.5, aKind) * 0.6));
      }`,
    fragmentShader: /* glsl */ `
      uniform sampler2D uMap;
      varying vec2 vUv; varying float vLight; varying float vHot; varying float vFade;
      void main() {
        float a = texture2D(uMap, vUv).a;
        float L = clamp(vLight, 0.0, 2.2);
        vec3 cool = vec3(0.63, 0.63, 0.67);
        vec3 champagne = vec3(0.96, 0.816, 0.663);
        vec3 amber = vec3(0.96, 0.62, 0.043);
        vec3 col = mix(cool, champagne, smoothstep(0.0, 0.5, L));
        col = mix(col, vec3(1.0, 0.97, 0.92), smoothstep(0.7, 1.3, L) * 0.55);
        col = mix(col, amber * 1.25, vHot);
        float alpha = a * vFade * (0.13 + L * 0.95);
        gl_FragColor = vec4(col, alpha);
      }`,
  });
  const mesh = new THREE.Mesh(geo, material);
  mesh.frustumCulled = false;
  mesh.renderOrder = 4;
  const out = new THREE.Vector3();
  return {
    mesh,
    lift,
    calm,
    wrongPosition(k, amount) {
      return out.copy(wrongPos[k]).setY(wrongPos[k].y + amount * 2.4 + 0.42);
    },
  };
}

// ------------------------------------------------------------------------------------------
// Finding cards (HTML, in index.html) and the morning report they gather in.
function createCards(root) {
  const layer = root.querySelector(".hero__cards");
  const report = root.querySelector(".hreport");
  const els = [...root.querySelectorAll(".hcard")];
  const slots = [...root.querySelectorAll(".hreport__slot")];
  const anchored = new Set();
  const docked = new Set();
  const place = (el, x, y) => { el.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(1)}px, 0)`; };
  const slotPosition = (k) => {
    const r = root.getBoundingClientRect();
    const s = slots[k].getBoundingClientRect();
    return { x: s.left - r.left, y: s.top - r.top };
  };
  const timers = new Map();
  return {
    measure() {
      docked.forEach((k) => { if (slots[k]) { const p = slotPosition(k); place(els[k], p.x, p.y); } });
    },
    show(k, instant) {
      if (anchored.has(k) || docked.has(k) || !els[k]) return;
      anchored.add(k);
      els[k].classList.remove("is-docked", "is-leaving");
      els[k].classList.add("is-on", "is-anchored");
      if (instant) els[k].classList.add("is-instant");
    },
    follow(project) {
      anchored.forEach((k) => {
        const p = project(k);
        const el = els[k];
        const box = root.getBoundingClientRect();
        const w = el.offsetWidth;
        const x = Math.min(Math.max(12, p.x - 22), box.width - w - 12);
        el.style.setProperty("--stem", `${Math.round(Math.min(w - 12, Math.max(12, p.x - x)))}px`);
        place(el, x, p.y - el.offsetHeight - 24);
      });
    },
    dock(k, compact, instant) {
      if (!els[k]) return;
      const el = els[k];
      anchored.delete(k);
      if (compact || !report || getComputedStyle(report).display === "none") {
        // no report on small screens: the card fades where it is
        el.classList.add("is-leaving");
        timers.set(k, setTimeout(() => el.classList.remove("is-on", "is-anchored", "is-leaving"), 900));
        return;
      }
      report.classList.add("is-on");
      docked.add(k);
      el.classList.add("is-on", "is-docked");
      el.classList.remove("is-anchored");
      if (instant) el.classList.add("is-instant");
      slots[k].style.height = `${el.offsetHeight}px`;
      const p = slotPosition(k);
      place(el, p.x, p.y);
    },
    clear() {
      timers.forEach((t) => clearTimeout(t));
      timers.clear();
      anchored.clear();
      docked.clear();
      report?.classList.remove("is-on");
      setTimeout(() => slots.forEach((slot) => slot.style.removeProperty("height")), 900);
      els.forEach((el) => {
        el.classList.add("is-leaving");
        setTimeout(() => el.classList.remove("is-on", "is-anchored", "is-docked", "is-leaving"), 700);
      });
    },
    layer,
  };
}

// ------------------------------------------------------------------------------------------
function makeTexture(THREE, w, h, draw) {
  const c = document.createElement("canvas");
  c.width = w;
  c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

// A small seeded random number generator, so the scene is the same on every visit.
function seeded(seed) {
  return () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };
}
