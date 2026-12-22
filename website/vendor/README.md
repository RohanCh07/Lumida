# Vendored libraries

The website serves every file itself (the security policy allows scripts from our own address
only), so libraries are copied here instead of loaded from a CDN.

## three.js (MIT)

`three.min.js` is the part of [three.js](https://threejs.org) r187 that the hero
(`../hero3d.js`) uses, listed in `three-subset.js`, bundled and minified into one ES module.
The licence is in `three-LICENSE.txt`.

It isn't built when the site is published; regenerate it only when you change the list or
upgrade three.js:

```bash
npm i three@0.187.0 esbuild
npx esbuild website/vendor/three-subset.js --bundle --format=esm --minify \
  --legal-comments=none --target=es2020 --outfile=website/vendor/three.min.js
```

Then put the one-line licence comment back at the top of `three.min.js`.
