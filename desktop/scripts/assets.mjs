import { copyFile, mkdir, readdir } from 'node:fs/promises';
const out = new URL('../dist/ui/', import.meta.url);
const ui = new URL('../ui/', import.meta.url);
await mkdir(out, { recursive: true });
for (const name of await readdir(ui)) {
  if (/\.(html|css|cjs)$/.test(name)) await copyFile(new URL(name, ui), new URL(name, out));
}
// Ship the same offline Markdown parser and license as the textbook reader.
await copyFile(new URL('../../blocks/render/vendor/marked.min.js', import.meta.url), new URL('marked.min.js', out));
await copyFile(new URL('../../THIRD_PARTY_NOTICES/Marked-12.0.2.md', import.meta.url), new URL('Marked-LICENSE.md', out));
