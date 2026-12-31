# Lumida website

The public landing page (what Lumida is, how to install it, early-access sign-up): plain HTML, CSS and JavaScript, with no build step and no dependencies. The Lumida *app* is different: it runs on each customer's own machines. The page loads nothing from other sites: its fonts are served from `fonts/`. The web app (`src/lumida/web/`) uses the same colours, type and fonts, from the same `tokens.css`.

| File | What it is |
|---|---|
| `index.html` | the page |
| `tokens.css` | the design tokens (colours, type scale, spacing, radii, motion) and the font faces. **Shared:** `src/lumida/web/tokens.css` must stay identical, and a test checks it |
| `fonts/` | Geist and JetBrains Mono (variable, latin and latin-ext), with their SIL Open Font Licence files; also copied to `src/lumida/web/fonts/` |
| `styles.css` | the page's layout and components, built on `tokens.css`; colours only the website uses (the lamp orange, the paper) are set at the top of it |
| `hero3d.js` | the hero, in 3D (WebGL through three.js in `vendor/`): a lighthouse on a rock in a sea of data values; its beam turns and the values it passes glow and fade; it slows on each of three wrong values, which burn amber and lift out of their row into a finding card, and the cards fly into the morning report on the right. On phones the cards fade where they appear. One still frame under reduced motion; pauses off screen; `#hero-debug` in the address steps the story by hand for checks |
| `vendor/` | three.js (MIT), the part the hero uses, bundled into one file we serve ourselves; how to regenerate it is in `vendor/README.md` |
| `beacon.js` | the flat hero, drawn when WebGL2 isn't available: a lighthouse below the headline (tower, gallery, lit lantern, dome, rock) turns a soft beam over a table of real-looking values; the values it passes glow and fade, it slows on one wrong email, and the caption says what Lumida found there. A 2D canvas, no libraries, still under reduced motion |
| `main.js` | starts the flat hero when the 3D one can't run, the full-page menu, the sheet that turns from dark to paper and back (`data-tone` on each section), titles whose words cool from ember to ink (`.ink`), pictures flooded with light before they show (`.wash`), the four steps of *How it works* and the picture beside them, the question you can answer, the install steps and the sign-up form |
| `assets/app/` | real screens of the web app showing the test lab's made-up shop (WebP). Retake them when the app's look changes |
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

The pictures in *The app* (`#app`) are real screens of a test-lab run; the page says so. The finding, the steps and the install walkthrough are drawn in HTML from test-lab numbers.

The hero animation pauses when it is off screen or the tab is hidden, and shows a still frame (the beam resting on the bright cell) when the visitor asks for reduced motion.

To change a colour or a font, change `tokens.css`, copy it to `src/lumida/web/tokens.css`, and run `pytest tests/unit/test_design_tokens_logic.py`.

## Look (since 2026-12-31)
Modelled on an editorial case-study page Rohan chose (melon.studio, the oneDynamics project): its rhythm and calm, with Lumida's own words, pictures and code.
- **The sheet:** the lighthouse opens the page at night. Under it lies one big sheet with the night showing at its edges. It starts dark with orange type, turns to paper while you read, and goes dark again for the sign-up.
- **Grid:** twelve columns. A small numbered label on the left (`01 — The problem`), the title from the fourth column, the text from the fifth, thin rules between sections, a lot of space.
- **Colours:** night `#09090B`, dark sheet `#1C1B18`, paper `#F3F2EF`, ink `#1C1B18`, lamp orange `#FF9D2E`, ember `#F0440F` (`#C8360A` for small text on paper).
- **Type:** Geist at regular weight, large and tight; no bold headings, no italics or serifs. JetBrains Mono only for the small labels and code.
- **Pictures:** dark plates with nearly square corners and a caption underneath.
- **Motion:** light floods a picture and drains away; titles arrive in ember and cool to ink. Each happens once, and never under reduced motion.
- **Severity** is a dot in its colour and a word, never a filled pill.
- **Tone:** calm and precise, everyday words. Real numbers, no hype, no robots or brains.

The web app keeps its own darker look (champagne `#F5D0A9`) from the shared `tokens.css`.
