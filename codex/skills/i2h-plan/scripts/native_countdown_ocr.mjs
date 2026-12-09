import { readFileSync } from 'node:fs';
import { gunzipSync } from 'node:zlib';
import { createOCREngine } from './countdown_ocr_vendor/tesseract.mjs';

function image(path) {
    const data = readFileSync(path);
    const header = /^P5\n([1-9][0-9]*) ([1-9][0-9]*)\n255\n/.exec(data.toString('ascii', 0, 40));
    if (!header) throw new Error('Expected normalized grayscale PGM');
    const width = Number(header[1]);
    const height = Number(header[2]);
    const pixels = data.subarray(header[0].length);
    if (pixels.length !== width * height) throw new Error('Unexpected grayscale image dimensions');
    const rgba = new Uint8ClampedArray(pixels.length * 4);
    for (let i = 0; i < pixels.length; i++) {
        const offset = i * 4;
        rgba[offset] = pixels[i];
        rgba[offset + 1] = pixels[i];
        rgba[offset + 2] = pixels[i];
        rgba[offset + 3] = 255;
    }
    return { width, height, data: rgba };
}

const assets = new URL('./countdown_ocr_vendor/', import.meta.url);
const frames = JSON.parse(readFileSync(0, 'utf8'));
const engine = await createOCREngine({ wasmBinary: readFileSync(new URL('tesseract-core.wasm', assets)) });
try {
    engine.loadModel(gunzipSync(readFileSync(new URL('eng.traineddata.gz', assets))));
    engine.setVariable('tessedit_pageseg_mode', '7');
    for (const frame of frames) {
        engine.loadImage(image(frame));
        console.log(JSON.stringify([engine.getText().trim()]));
        engine.clearImage();
    }
} finally {
    engine.destroy();
}
