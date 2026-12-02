// Builds web/src/assets/optimized/ from the original mascot PNGs: AVIF and WebP at several
// widths, keeping transparency. The originals are only read, never changed.
//
// Usage (from web/):  npm run optimize-assets
import { mkdir, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import sharp from "sharp";

const assetsDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../src/assets");
const outDir = path.join(assetsDir, "optimized");

/** Output base name -> original file. */
const sources = {
  "bella-human": "Britam’s Bella AI Assistant.png",
  "bella-robot": "Futuristic AI Analytics Mascot.png",
};

const widths = [160, 320, 640, 960];

const formats = {
  avif: (image) => image.avif({ quality: 55, effort: 6 }),
  webp: (image) => image.webp({ quality: 80, alphaQuality: 90, effort: 6 }),
};

await mkdir(outDir, { recursive: true });

for (const [name, file] of Object.entries(sources)) {
  const input = path.join(assetsDir, file);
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
