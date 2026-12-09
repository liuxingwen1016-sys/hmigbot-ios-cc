# Countdown OCR assets

`tesseract.mjs` and `tesseract-core.wasm` are unmodified contents from the `tesseract-wasm` 0.10.0 npm package. Upstream source is pinned to commit `d8432797965ebfc98052f6b1a9ffe4311c432246`. The package includes its BSD license. The embedded Tesseract, Leptonica and Emscripten versions and notices accompany the distribution. Comlink is bundled in the upstream JavaScript and retains its Apache header.

`eng.traineddata.gz` is the `4.0.0_best_int` English model from `@tesseract.js-data/eng` 1.0.0, sourced from the integerized variant of Tesseract's `tessdata_best` English model. The Apache 2.0 license accompanies the model.

Upstream sources [tesseract-wasm build](https://github.com/robertknight/tesseract-wasm/tree/d8432797965ebfc98052f6b1a9ffe4311c432246) · [Tesseract.js trained data variants](https://github.com/naptha/tessdata/blob/gh-pages/README.md#language-data)
