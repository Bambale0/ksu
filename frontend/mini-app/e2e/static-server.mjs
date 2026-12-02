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
  // Opt-in browser test fixture. Real HTTP Set-Cookie and Cookie handling avoids
  // engine-specific interception metadata (WebKit may omit Cookie in route headers).
  // This server is only used by Playwright, never by the production API.
  const cookies = new Set((req.headers.cookie || '').split(/;\s*/));
  const fixture = cookies.has('roxy_e2e_cookie_fixture=1');
  const pathname = (req.url || '').split('?')[0];
  const cancelledProvider = /^\/api\/v1\/web-auth\/(google|yandex)\/start$/.exec(pathname)?.[1];
  if (cancelledProvider && req.method === 'GET' && cookies.has('roxy_e2e_oauth_cancel=1')) {
    const next = new URL(req.url, 'http://127.0.0.1').searchParams.get('next') || '';
    const target = new URL(next, 'http://127.0.0.1');
    const params = new URLSearchParams({error:cancelledProvider,resume:'1'});
    if (target.pathname === '/mini-app/trend/' && target.searchParams.has('id')) {
      params.set('trend', target.searchParams.get('id'));
    }
    for (const name of ['startapp','ref']) {
      const code = target.searchParams.get(name);
      if (code && /^(?:ref_[0-9]+|refw_[0-9a-f]{32})$/.test(code)) params.set(name, code);
    }
    res.writeHead(303, {
      location: '/login?' + params,
      'cache-control': 'no-store',
    });
    res.end();
    return;
  }
  const sessionValid = cookies.has('roxy_web_session=fixture-cookie') || cookies.has('roxy_web_session=test-cookie');
  const fixtureJson = (body, status = 200, headers = {}) => {
    res.writeHead(status, {'content-type':'application/json; charset=utf-8','cache-control':'no-store',...headers});
    res.end(JSON.stringify(body));
  };
  if (fixture && pathname === '/api/v1/web-auth/telegram' && req.method === 'POST') {
    req.resume();
    fixtureJson({ok:true,user_id:'11111111-1111-4111-8111-111111111111'},200,
      {'set-cookie':'roxy_web_session=fixture-cookie; Path=/; HttpOnly; SameSite=Lax'});
    return;
  }
  if (fixture && pathname === '/api/v1/web-auth/me' && req.method === 'GET') {
    fixtureJson({authenticated:sessionValid,user_id:sessionValid?'11111111-1111-4111-8111-111111111111':null});
    return;
  }
  if (fixture && pathname === '/api/v1/generations/gen_source/actions/remix' && req.method === 'POST') {
    req.resume();
    if (!sessionValid || req.headers['x-telegram-init-data']) {
      fixtureJson({detail:'Cookie-only authentication required'},401);
    } else {
      fixtureJson({id:'gen_child',status:'queued',parent_generation_id:'gen_source',action_type:'remix',cost_rox:'25.00'},202);
    }
    return;
  }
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