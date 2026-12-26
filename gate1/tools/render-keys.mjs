// Renders gate1/keys/*.abc and the one-page recording list to a Letter PDF.
// Run from the repo root after `npm install`: node gate1/tools/render-keys.mjs <out.pdf>
// Set CHROMIUM_PATH to use a browser other than Playwright's own.
import { readFileSync, readdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');
const here = dirname(fileURLToPath(import.meta.url));
const keysDir = join(here, '..', 'keys');
const out = process.argv[2] ?? 'gate1-recording-pack.pdf';
const abcjsFile = require.resolve('abcjs/dist/abcjs-basic-min.js');

const tunes = readdirSync(keysDir)
  .filter((f) => f.endsWith('.abc'))
  .sort()
  .map((f) => ({ name: f.replace('.abc', ''), abc: readFileSync(join(keysDir, f), 'utf8') }));

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH });
const page = await browser.newPage({ viewport: { width: 816, height: 1056 } });
await page.setContent(readFileSync(join(here, 'recording-list.html'), 'utf8'));
await page.addScriptTag({ path: abcjsFile });
const problems = await page.evaluate((items) => {
  const host = document.querySelector('#notation');
  const found = [];
  for (const { name, abc } of items) {
    const box = document.createElement('section');
    box.className = 'tune';
    const label = document.createElement('p');
    label.className = 'file';
    label.textContent = `${name}.wav`;
    const staff = document.createElement('div');
    box.append(label, staff);
    host.append(box);
    const [tune] = window.ABCJS.renderAbc(staff, `%%barnumbers 0\n${abc}`, {
      staffwidth: 700,
      paddingtop: 0,
      paddingbottom: 12,
      paddingleft: 0,
      paddingright: 0,
      responsive: 'resize',
      format: {
        gchordfont: 'Helvetica 15 bold',
        titlefont: 'Helvetica 16 bold',
        tempofont: 'Helvetica 12',
      },
    });
    if (tune.warnings) found.push(name, ...tune.warnings);
  }
  return found;
}, tunes);
if (problems.length) {
  console.error(problems.join('\n'));
  process.exitCode = 1;
}
await page.pdf({ path: out, format: 'Letter', printBackground: true, preferCSSPageSize: true });
await browser.close();
console.log(`wrote ${out} (${tunes.length} clips)`);
