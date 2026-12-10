type MathRenderer = { renderToString(tex: string, options: Record<string, unknown>): string };
type Token = { type: string; raw: string; text: string };
interface MarkedLibrary {
  Marked: new (...extensions: object[]) => { parse(source: string): string };
}
declare global { interface Window { marked: MarkedLibrary } }
const escape = (text: string) => text.replaceAll('&', '&amp;').replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;').replaceAll('"', '&quot;').replaceAll("'", '&#39;');

function mathExtension(name: string, level: string, start: RegExp, formula: RegExp, katex: MathRenderer) {
  return {
    name, level,
    start(src: string) { const index = src.search(start); return index < 0 ? undefined : index; },
    tokenizer(src: string) {
      const match = formula.exec(src);
      if (match) return { type: name, raw: match[0], text: match[1] ?? match[2] };
    },
    renderer(token: Token) {
      return katex.renderToString(token.text, { displayMode: level === 'block' || token.raw.startsWith('$$') || token.raw.startsWith('\\['),
        trust: false, throwOnError: false, output: 'htmlAndMathml' });
    }
  };
}

export function markdownHTML(source: string, marked: MarkedLibrary, katex: MathRenderer): string {
  const parser = new marked.Marked({
    gfm: true,
    renderer: {
      html: (raw: string) => escape(raw),
      image: (_url: string, _title: string, alt: string) => escape(alt),
      link: (href: string, _title: string, label: string) => /^aifs:\/\/(?:unit|concept|slide)\//.test(href)
        ? '<button type="button" class="citation" data-citation="' + escape(href) + '">' + label + '</button>' : label
    },
    extensions: [
      mathExtension('displayMath', 'block', /(?:^|\n)(?:\$\$|\\\[)/, /^(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])(?:[ \t]*\n|$)/, katex),
      mathExtension('inlineMath', 'inline', /\$|\\[([]/, /^(?:\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$)/, katex),
      mathExtension('delimitedMath', 'inline', /\\[([]/, /^(?:\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\])/, katex)
    ]
  });
  return parser.parse(source);
}

export function renderMarkdown(node: HTMLElement, markdown: string, followCitation?: (href: string) => void) {
  node.innerHTML = markdownHTML(markdown, window.marked, window.katex);
  for (const link of node.querySelectorAll<HTMLButtonElement>('button[data-citation]')) {
    link.disabled = !followCitation;
    link.onclick = () => followCitation?.(link.dataset.citation!);
  }
}
