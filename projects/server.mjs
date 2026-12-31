// Loopback preview for a dedicated test branch. Only fixed static assets are served.
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export function settings(auth, providers = 'google') {
  const url = new URL(auth);
  const names = providers.split(',');
  if (url.protocol !== 'https:' || !/^[a-z0-9-]+\.neonauth\.[a-z0-9.-]+\.aws\.neon\.tech$/.test(url.hostname) ||
      url.username || url.password || url.port || url.search || url.hash ||
      !/^\/[a-zA-Z0-9_-]+\/auth$/.test(url.pathname) || names.some(id => !['google','github'].includes(id))) {
    throw new Error('Use the preview branch’s public Neon Auth URL and enabled provider names.');
  }
  const data = new URL(url);
  data.hostname = url.hostname.replace('.neonauth.', '.apirest.');
  data.pathname = url.pathname.replace(/\/auth$/, '/rest/v1');
  return { auth: url.href, data: data.href, providers: [...new Set(names)] };
}

export function preview(config, js) {
  const get = name => readFileSync(new URL(name, import.meta.url));
  const files = new Map([
    ['/', ['text/html', get('index.html')]],
    ['/style.css', ['text/css', get('style.css')]],
    ['/app.js', ['text/javascript', js]],
    ['/settings.json', ['application/json', JSON.stringify(config)]],
  ]);
  const endpoints = [config.auth, config.data].map(v => new URL(v).origin).join(' ');
  return createServer((req, res) => {
    if (req.headers.host !== 'localhost:5173' || req.method !== 'GET' || req.url.length > 4096) {
      res.writeHead(403).end();
      return;
    }
    const file = files.get(req.url.split('?')[0]);
    if (!file) { res.writeHead(404).end(); return; }
    res.writeHead(200, {
      'Content-Type': file[0] + '; charset=utf-8',
      'Cache-Control': 'no-store',
      'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self' " +
        endpoints + "; frame-ancestors 'none'; form-action 'none'; base-uri 'none'",
      'Referrer-Policy': 'no-referrer',
      'X-Content-Type-Options': 'nosniff',
    });
    res.end(file[1]);
  });
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const auth = process.env.CREATE_AUTH_URL;
  if (!auth) throw new Error('Set CREATE_AUTH_URL to the public preview Auth URL.');
  preview(settings(auth, process.env.CREATE_PROVIDERS), readFileSync(new URL('dist/app.js', import.meta.url)))
    .listen(5173, 'localhost', () => console.log('Open http://localhost:5173/ to sign in.'));
}
