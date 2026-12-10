import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { runInNewContext } from 'node:vm';
import katex from 'katex';
import { markdownHTML } from '../dist/ui/markdown.js';

test('notes render local Markdown and LaTeX without running embedded HTML or loading remote images', async () => {
  const window = {};
  runInNewContext(await readFile(new URL('../dist/ui/marked.min.js', import.meta.url), 'utf8'), window);
  const html = markdownHTML('## 笔记\n\n- **重点** $x_1$\n\n$$\n\\frac{a}{b}\n$$\n\n`$plain$`\n\n<script>test()</script>\n\n![图](https://example.invalid/img)', window.marked, katex);
  for (const pattern of [/<h2>笔记/, /<li>/, /<strong>重点/, /class="katex"/, /katex-display/, /<code>\$plain\$<\/code>/]) assert.match(html, pattern);
  assert.doesNotMatch(html, /<script|<img/);
});
