# Lumida website

The public landing page (what Lumida is, how to install it, early-access sign-up): plain HTML, CSS and JavaScript, with no build step and no dependencies. The Lumida *app* is different: it runs on each customer's own machines. The page loads nothing from other sites: its fonts are served from `fonts/`. The web app (`src/lumida/web/`) uses the same colours, type and fonts, from the same `tokens.css`.

| File | What it is |
|---|---|
| `index.html` | the page |
| `tokens.css` | the design tokens (colours, type scale, spacing, radii, motion) and the font faces. **Shared:** `src/lumida/web/tokens.css` must stay identical, and a test checks it |
| `fonts/` | Geist and JetBrains Mono (variable, latin and latin-ext) and Instrument Serif (italic accents; latin), with their SIL Open Font Licence files; also copied to `src/lumida/web/fonts/` |
| `styles.css` | the page's layout and components, built on `tokens.css` |
| `hero3d.js` | the hero, in 3D (WebGL through three.js in `vendor/`): a lighthouse on a rock in a sea of data values; its beam turns and the values it passes glow and fade; it slows on each of three wrong values, which burn amber and lift out of their row into a finding card, and the cards fly into the morning report on the right. On phones the cards fade where they appear. One still frame under reduced motion; pauses off screen; `#hero-debug` in the address steps the story by hand for checks |
| `vendor/` | three.js (MIT), the part the hero uses, bundled into one file we serve ourselves; how to regenerate it is in `vendor/README.md` |
| `beacon.js` | the flat hero, drawn when WebGL2 isn't available: a lighthouse below the headline (tower, gallery, lit lantern, dome, rock) turns a soft beam over a table of real-looking values; the values it passes glow and fade, it slows on one wrong email, and the caption says what Lumida found there. A 2D canvas, no libraries, still under reduced motion |
| `main.js` | starts the flat hero when the 3D one can't run, the statement that lights up word by word, the light that runs beside the four chapters of *How it works* and the picture that changes with them, the question you can answer, the install tabs and terminal, scroll reveal and the sign-up form |
| `assets/mark.svg` | the logo mark: a lighthouse whose beam is made of small data cells that fade with distance, one of them burning white (the problem Lumida found) |
| `assets/logo.svg`, `assets/logo-on-light.svg` | mark + wordmark, for dark and light backgrounds (the letters are outlines, so no font is needed) |
| `assets/favicon.svg`, `favicon.ico`, `assets/apple-touch-icon.png` | a simpler drawing of the mark, tuned for browser tabs and phone home screens |
| `assets/brand/` | the full set for slides, print and press: one-colour black and white versions, the wordmark alone, the mark without its tile, and PNGs (512 and 1024 px mark, 1600 px wide logos) |

## View it locally
```bash
python -m http.server 8765 --directory website
```
Then open http://localhost:8765.

## Going live (Netlify, free)
`netlify.toml` at the repository root has everything needed: it publishes `website/` with no build step, and sets the security headers.
1. Sign up at https://netlify.com with GitHub, then *Add new site → Import an existing project → GitHub → RohanCh07/Lumida*. The settings come from `netlify.toml`, so just press **Deploy**.
2. The site is live at `https://<name>.netlify.app`, and every push to `main` updates it.
3. **Sign-ups:** in Netlify, go to *Site configuration → Forms → Enable form detection*, then redeploy. "Request early access" emails then appear under **Forms → early-access**; you can get an email per sign-up under *Form notifications*. A hidden honeypot field keeps most spam out.
4. **Domain (optional):** buy one (check `lumida.dev`, `lumida.io` or `getlumida.com`), then *Domain management → Add a domain*. Netlify sets up HTTPS by itself.

Previewed locally, the form doesn't collect anything; it says so.

## Keeping it honest
Every number on the page comes from the test lab and says so (15/15 relationships, 13/13 planted problems, 12 of 13 rules, 0 false alarms on quiet nights). Don't add:
- compliance claims (SOC 2, HIPAA, …) before they're true
- a company name ("Inc.") before one exists
- integrations that aren't built (only Slack is)
- demo, docs or pricing links before those pages exist

The *Semantic layer* section (`#semantic`) shows real output from the test lab (seed 23, tiny, relationships confirmed), shortened; its caption says so. Update it if the draft's rules change.

The *Every database on one screen* section (`#app`) is a picture of the web app built in HTML and CSS, with **illustrative** numbers; its caption says so. Keep it close to the real app when the app changes.

The hero animation pauses when it is off screen or the tab is hidden, and shows a still frame (the beam resting on the bright cell) when the visitor asks for reduced motion.

To change a colour or a font, change `tokens.css`, copy it to `src/lumida/web/tokens.css`, and run `pytest tests/unit/test_design_tokens_logic.py`.

## Brand
- **Colours:**
  - canvas `#09090B`; surfaces `#131316` / `#1A1A1E` / `#232328`
  - hairlines `rgba(255,255,255,0.075)`, stronger `0.13` and `0.22`
  - text `#FAFAFA`, zinc `#E4E4E7` / `#A1A1AA` / `#71717A`
  - security sits in the night like everything else; the daylight tokens (`--day*`) are kept for the web app
  - **champagne `#F5D0A9`**, the one warm accent, used sparingly for labels and "found it" moments
  - **lumen amber `#F59E0B`**, only for the point of light (logo, live dots)
- **Type:** Geist for everything people read, set large and tight in headings (sentence case, no all-caps labels); JetBrains Mono only for code, the terminal and SQL.
- **Layout:** one idea per section with generous space; the product shown as it really looks, in plain dark frames (no fake window buttons); type instead of card grids (the eight checks are an index with an example finding each, the lab results one sentence); *How it works* keeps one picture in view on wide screens while its four chapters scroll past; security stays in the night, with a picture of where data goes; below the hero the page continues its scene: frosted night-glass panels, each section lit from above as it scrolls in, a sweep of light across each product picture, and the eight checks read one row at a time by a passing beam. Light is the only motion: the beam in the hero, the statement lighting up, the point of light beside the chapters.
- **Severity** is a point of light in its colour and a word, never a filled pill.
- **Tone:** calm and precise. Real numbers, no hype, no robots or brains.
