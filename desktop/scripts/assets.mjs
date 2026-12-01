import { copyFile, mkdir, readdir } from 'node:fs/promises';
const out = new URL('../dist/ui/', import.meta.url);
const ui = new URL('../ui/', import.meta.url);
await mkdir(out, { recursive: true });
for (const name of await readdir(ui)) {
  if (/\.(html|css|cjs)$/.test(name)) await copyFile(new URL(name, ui), new URL(name, out));
}
