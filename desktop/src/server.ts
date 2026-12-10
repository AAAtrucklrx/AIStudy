import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import { open, realpath, stat } from 'node:fs/promises';
import { extname, join } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { once } from 'node:events';

const mime: Record<string, string> = {
  '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8', '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8', '.vtt': 'text/vtt; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png',
  '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp',
  '.mp4': 'video/mp4', '.webm': 'video/webm', '.mp3': 'audio/mpeg', '.ogg': 'audio/ogg',
  '.wav': 'audio/wav', '.m4a': 'audio/mp4', '.pdf': 'application/pdf', '.wasm': 'application/wasm',
  '.woff': 'font/woff', '.woff2': 'font/woff2', '.ttf': 'font/ttf', '.otf': 'font/otf'
};

function byteRange(header: string, size: number): [number, number] | undefined {
  const match = /^bytes=(\d*)-(\d*)$/i.exec(header);
  if (!match || !(match[1] || match[2]) || !size) return undefined;
  const start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]));
  const end = match[1] && match[2] ? Math.min(Number(match[2]), size - 1) : size - 1;
  return start <= end ? [start, end] : undefined;
}

async function serve(req: IncomingMessage, res: ServerResponse, home: string, web: string) {
  if (req.headers.host !== '127.0.0.1:' + req.socket.localPort) return res.writeHead(403).end();
  if (req.method !== 'GET' && req.method !== 'HEAD') return res.writeHead(405, { Allow: 'GET, HEAD' }).end();

  const raw = (req.url ?? '').split('?')[0];
  let path: string;
  try { path = decodeURIComponent(raw); } catch { return res.writeHead(404).end(); }
  let file: string;
  if (path === '/reader.html' || path === '/reader.js' || path === '/reader-actions.js') {
    file = join(web, path.slice(1));
  } else {
    if (!path.startsWith('/library/')) return res.writeHead(404).end();
    const parts = path.slice('/library/'.length).split('/');
    if (parts.at(-1) === '') parts[parts.length - 1] = 'index.html';
    if (parts.length < 4 || parts.some(part => !part || part.startsWith('.') || /[\\:\x00-\x1f]/.test(part))) {
      return res.writeHead(404).end();
    }
    file = join(home, 'library', 'books', ...parts);
  }
  // home/web are canonical paths. Reject linked assets and linked parent directories.
  if (await realpath(file) !== file || !(await stat(file)).isFile()) return res.writeHead(404).end();
  const handle = await open(file);
  try {
    const { size } = await handle.stat();
    const headers: Record<string, string | number> = {
      'Content-Type': mime[extname(file).toLowerCase()] ?? 'application/octet-stream',
      'Accept-Ranges': 'bytes', 'Cache-Control': 'no-cache', 'X-Content-Type-Options': 'nosniff'
    };
    if (extname(file).toLowerCase() === '.html') {
      // Exported readers execute their own scripts for MathBox and notes. Their network stays on the book server.
      headers['Content-Security-Policy'] = "default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; form-action 'none'; base-uri 'self'";
    }
    let start = 0, end = size - 1, status = 200;
    const range = req.headers.range;
    if (range && /^bytes=/i.test(range)) {
      const span = byteRange(range, size);
      if (!span) return res.writeHead(416, { ...headers, 'Content-Range': 'bytes */' + size, 'Content-Length': 0 }).end();
      [start, end] = span;
      status = 206;
      headers['Content-Range'] = 'bytes ' + start + '-' + end + '/' + size;
    }
    res.writeHead(status, { ...headers, 'Content-Length': end - start + 1 });
    if (req.method === 'HEAD' || !size) return res.end();
    await pipeline(handle.createReadStream({ start, end }), res);
  } finally { await handle.close(); }
}

export async function startReaderServer(userData: string, webDirectory: string, preferredPort = 47891) {
  if (!Number.isInteger(preferredPort) || preferredPort < 1 || preferredPort > 65535) {
    throw new Error('阅读服务需要 1 至 65535 的固定端口。');
  }
  const [home, web] = await Promise.all([realpath(userData), realpath(webDirectory)]);
  const server = createServer((req, res) => {
    serve(req, res, home, web).catch((error: NodeJS.ErrnoException) => {
      if (res.destroyed || res.headersSent) return res.destroy();
      const missing = error.code === 'ENOENT' || error.code === 'ENOTDIR' || error.code === 'ELOOP';
      if (!missing) console.error('读取本地阅读资源失败', error.message);
      res.writeHead(missing ? 404 : 500).end();
    });
  });
  for (let port = preferredPort; port <= 65535; port++) {
    try {
      server.listen(port, '127.0.0.1');
      await once(server, 'listening');
      return {
        origin: 'http://127.0.0.1:' + port,
        async close() {
          if (!server.listening) return;
          const closed = once(server, 'close');
          server.close();
          server.closeAllConnections();
          await closed;
        }
      };
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== 'EADDRINUSE') throw error;
      console.warn('阅读服务端口 ' + port + ' 已被占用，正在尝试下一个端口。此时笔记使用另一存储来源。');
    }
  }
  throw new Error('阅读服务没有可用的本地端口。');
}
