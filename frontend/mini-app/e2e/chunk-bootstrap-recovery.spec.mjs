import { expect, test } from '@playwright/test';

const oldSha = 'a'.repeat(40);
const liveSha = 'b'.repeat(40);

async function brokenBuild(page, { persist = false, releaseSha = liveSha, releaseOffline = false, unrelated = false } = {}) {
  const seen = { documents: 0, brokenScripts: 0, releases: [] };
  await page.route(/\/mini-app\/\?qa_chunk_recovery=/, async (route) => {
    if (!route.request().isNavigationRequest()) return route.continue();
    const response = await route.fetch();
    const oldDocument = ++seen.documents === 1 || persist;
    let html = await response.text();
    expect(html).toMatch(/id="roxy-early-chunk-recovery"[^>]+data-release-sha="[^"]+"/);
    html = html.replace(/(id="roxy-early-chunk-recovery"[^>]+data-release-sha=")[^"]+"/,
      (_, prefix) => prefix + (oldDocument ? oldSha : liveSha) + '"');
    if (oldDocument) {
      let scripts = 0;
      html = html.replace(/(<script\b[^>]*\bsrc=")\/mini-app\/_next\/static\/chunks\/[^"]+(")/g,
        (_, before, after) => before + (unrelated ? '/test/' : '/mini-app/_next/static/chunks/')
          + 'qa-missing-bootstrap-' + ++scripts + '.js' + after);
      expect(scripts).toBeGreaterThan(0);
    }
    await route.fulfill({ response, body: html });
  });
  await page.route(/\/qa-missing-bootstrap-[0-9]+\.js$/, async (route) => {
    seen.brokenScripts++;
    await route.fulfill({ status: 404, body: 'old release chunk no longer exists' });
  });
  await page.route('**/mini-app/release.json', async (route) => {
    seen.releases.push(route.request().headers());
    if (releaseOffline) return route.abort('internetdisconnected');
    await route.fulfill({ json: { sha: releaseSha } });
  });
  return seen;
}

test('stale hashed script before hydration reloads exactly once and the new Mini App hydrates', async ({ page }) => {
  const seen = await brokenBuild(page);
  await page.goto('/mini-app/?qa_chunk_recovery=fresh', { waitUntil: 'commit' });
  // Only a booted React auth boundary can send the anonymous browser to login.
  await expect(page).toHaveURL(/\/login(?:\?|$)/);
  expect(seen.documents).toBe(2);
  expect(seen.brokenScripts).toBeGreaterThan(0);
  expect(seen.releases).toHaveLength(1);
});

test('second broken bootstrap is fenced in the same session and cannot loop', async ({ page }) => {
  const seen = await brokenBuild(page, { persist: true });
  await page.goto('/mini-app/?qa_chunk_recovery=repeat', { waitUntil: 'commit' });
  await expect.poll(() => seen.documents).toBe(2);
  await page.waitForLoadState('networkidle');
  expect(seen.documents).toBe(2);
  expect(seen.releases).toHaveLength(1);
  expect(await page.evaluate(() => sessionStorage.getItem('roxy.chunk-recovery.last-reload'))).toMatch(/^[0-9]+$/);
});

for (const [label, options] of [
  ['same release', { releaseSha: oldSha }],
  ['offline marker', { releaseOffline: true }],
  ['unrelated script', { unrelated: true }],
]) {
  test('does not reload when the failure is ' + label, async ({ page }) => {
    const seen = await brokenBuild(page, options);
    await page.goto('/mini-app/?qa_chunk_recovery=noop', { waitUntil: 'load' });
    await page.waitForLoadState('networkidle');
    expect(seen.documents).toBe(1);
    expect(seen.brokenScripts).toBeGreaterThan(0);
    expect(seen.releases).toHaveLength(options.unrelated ? 0 : 1);
    expect(await page.evaluate(() => sessionStorage.getItem('roxy.chunk-recovery.last-reload'))).toBeNull();
  });
}
