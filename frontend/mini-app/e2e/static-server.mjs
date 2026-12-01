import { createServer } from 'node:http';
import { extname, join, normalize, resolve, sep } from 'node:path';
import { createReadStream, existsSync, statSync } from 'node:fs';

const root = resolve(process.argv[2] || 'out');
const port = Number(process.argv[3] || process.env.PORT || 3017);
const host = '127.0.0.1';
const publicSite = resolve('../../app/web/site');

const types = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.png', 'image/png'],
  ['.jpg', 'image/jpeg'],
  ['.jpeg', 'image/jpeg'],
  ['.webp', 'image/webp'],
  ['.mp4', 'video/mp4'],
  ['.webm', 'video/webm'],
  ['.ico', 'image/x-icon'],
  ['.woff2', 'font/woff2'],
]);

function safeFile(urlPath) {
  let pathname = decodeURIComponent(urlPath.split('?')[0] || '/');
  const publicPages = new Map([['/', 'index.html'], ['/features', 'features.html'], ['/gallery', 'gallery.html'], ['/process', 'process.html'], ['/faq', 'faq.html'], ['/features/photo', 'feature-photo.html'], ['/features/video', 'feature-video.html'], ['/features/text', 'feature-text.html'], ['/features/own-photo', 'feature-own-photo.html'], ['/features/reference', 'feature-reference.html'], ['/login', 'login.html'], ['/pricing', 'pricing.html'], ['/partners', 'partners.html']]);
  const publicPage = publicPages.get(pathname.replace(/\/$/, '') || '/');
  if (publicPage) {
    const file = join(publicSite, publicPage);
    return existsSync(file) ? file : null;
  }
  if (pathname.startsWith('/site-assets/')) {
    const assetRoot = join(publicSite, 'assets');
    const file = normalize(join(assetRoot, pathname.slice('/site-assets/'.length)));
    return file.startsWith(assetRoot + sep) && existsSync(file) && statSync(file).isFile() ? file : null;
  }
  if (pathname === '/' || pathname === '/mini-app' || pathname === '/mini-app/') pathname = '/index.html';
  if (pathname.startsWith('/mini-app/')) pathname = pathname.slice('/mini-app'.length);
  if (pathname === '/') pathname = '/index.html';
  const candidate = normalize(join(root, pathname));
  if (!candidate.startsWith(root + sep) && candidate !== root) return null;
  if (existsSync(candidate)) {
    const stat = statSync(candidate);
    if (stat.isFile()) return candidate;
    if (stat.isDirectory()) {
      const index = join(candidate, 'index.html');
      if (existsSync(index) && statSync(index).isFile()) return index;
    }
  }
  const htmlCandidate = `${candidate}.html`;
  if (existsSync(htmlCandidate) && statSync(htmlCandidate).isFile()) return htmlCandidate;
  return join(root, 'index.html');
}

const server = createServer((req, res) => {
  // Unmocked web-auth endpoints represent an older API, not an HTML app page.
  if ((req.url || '').startsWith('/api/v1/web-auth/')) {
    res.writeHead(404, { 'content-type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify({detail:'Not found'}));
    return;
  }
  const file = safeFile(req.url || '/');
  if (!file || !existsSync(file)) {
    res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' });
    res.end('Not found');
    return;
  }
  res.writeHead(200, {
    'content-type': types.get(extname(file)) || 'application/octet-stream',
    'cache-control': 'no-store',
  });
  createReadStream(file).pipe(res);
});

server.listen(port, host, () => {
  console.log(`ROXY static server listening on http://${host}:${port}/mini-app/ from ${root}`);
});