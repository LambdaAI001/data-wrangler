// Builds web/src/assets/optimized/ from the original mascot PNGs: AVIF and WebP at several
// widths, keeping transparency. The originals are only read, never changed.
//
// Usage (from web/):  npm run optimize-assets [name ...]   e.g. npm run optimize-assets bella-face
import { mkdir, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import sharp from "sharp";

const assetsDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../src/assets");
const outDir = path.join(assetsDir, "optimized");

/** Output base name -> original file. */
const sources = {
  "bella-human": "Britam’s Bella AI Assistant.png",
  "bella-face": "Britam’s Bella AI Assistant.png",
};

/**
 * Images derived from an original before resizing. "bella-face" is the human Bella's head and
 * shoulders for small spots (avatar, logo mark, empty states): the full artwork carries a
 * speech bubble and the Britam wordmark, unreadable below ~100 px.
 */
const derive = {
  "bella-face": async (input) => {
    const left = 150, top = 10, size = 500; // in the 1254 px original
    const { data, info } = await sharp(input)
      .ensureAlpha()
      .extract({ left, top, width: size, height: size })
      .raw()
      .toBuffer({ resolveWithObject: true });
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) {
        const i = (y * size + x) * 4;
        const [r, g, b] = [data[i], data[i + 1], data[i + 2]];
        const ox = x + left, oy = y + top;
        if (ox >= 612 && oy <= 360) data[i + 3] = 0; // the speech bubble's edge
        else if (oy < 455 && b > r + 50 && b > g + 25) data[i + 3] = 0; // blue swoosh behind the head
      }
    }
    return sharp(data, { raw: info }).png().toBuffer();
  },
};

const only = process.argv.slice(2);

const widths = [160, 320, 640, 960];

const formats = {
  avif: (image) => image.avif({ quality: 55, effort: 6 }),
  webp: (image) => image.webp({ quality: 80, alphaQuality: 90, effort: 6 }),
};

await mkdir(outDir, { recursive: true });

for (const [name, file] of Object.entries(sources)) {
  if (only.length > 0 && !only.includes(name)) continue;
  const original = path.join(assetsDir, file);
  const input = derive[name] ? await derive[name](original) : original;
  const { width: originalWidth } = await sharp(input).metadata();
  for (const width of widths) {
    if (originalWidth !== undefined && width > originalWidth) continue;
    for (const [ext, encode] of Object.entries(formats)) {
      const output = path.join(outDir, `${name}-${width}.${ext}`);
      await encode(sharp(input).resize({ width, withoutEnlargement: true })).toFile(output);
      const { size } = await stat(output);
      console.log(`${path.basename(output).padEnd(26)} ${(size / 1024).toFixed(1).padStart(7)} KB`);
    }
  }
}
