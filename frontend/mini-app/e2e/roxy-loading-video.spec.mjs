import { expect, test } from '@playwright/test';

async function installTelegram(page) {
  await page.addInitScript(() => {
    window.Telegram = { WebApp: {
      initData: 'query_id=roxy-loader&hash=test',
      initDataUnsafe: { user: { id: 777, first_name: 'QA' } },
      ready() {}, expand() {}, onEvent() {}, offEvent() {},
      BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
      HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
    } };
  });
}

test('loading video selects responsive codecs and disappears as soon as app data is ready', async ({ page }) => {
  await installTelegram(page);
  let releaseMe;
  const meGate = new Promise((resolve) => { releaseMe = resolve; });
  await page.route('**/api/v1/me', async (route) => {
    await meGate;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ telegram_id: 777, first_name: 'QA', balance_rox: '100' }),
    });
  });
  await page.route('**/api/v1/generations/models', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: JSON.stringify({ models: [], families: [] }),
  }));
  await page.goto('/mini-app/', { waitUntil: 'domcontentloaded' });

  const splash = page.locator('.splash-video');
  await expect(splash).toBeVisible();
  const video = splash.locator('video');
  await expect(video).toHaveJSProperty('autoplay', true);
  await expect(video).toHaveJSProperty('muted', true);
  await expect(video).toHaveJSProperty('playsInline', true);
  await expect(video).toHaveJSProperty('loop', true);
  await expect(video).toHaveJSProperty('controls', false);
  await expect(video).toHaveJSProperty('preload', 'auto');
  const sources = await video.locator('source').evaluateAll((nodes) => nodes.map((item) => ({
    src: item.getAttribute('src'),
    media: item.getAttribute('media'),
    type: item.getAttribute('type'),
  })));
  expect(sources).toEqual([
    { src: '/mini-app/loading/roxy-loading-mobile-9x16.mp4?v=winter-2026', media: '(max-width: 767px) and (orientation: portrait)', type: 'video/mp4' },
    { src: '/mini-app/loading/roxy-loading-mobile-9x16.webm?v=winter-2026', media: '(max-width: 767px) and (orientation: portrait)', type: 'video/webm' },
    { src: '/mini-app/loading/roxy-loading-web-16x9.webm?v=winter-2026', media: null, type: 'video/webm' },
    { src: '/mini-app/loading/roxy-loading-web-16x9.mp4?v=winter-2026', media: null, type: 'video/mp4' },
  ]);

  releaseMe();
  await expect(splash).toHaveCount(0);
  await expect(page.locator('.roxy-app')).toBeVisible();
});

test('media autoplay failure uses the approved winter poster', async ({ page }) => {
  await installTelegram(page);
  await page.addInitScript(() => {
    HTMLMediaElement.prototype.play = () => Promise.reject(new Error('autoplay blocked'));
  });
  await page.route('**/api/v1/me', async () => new Promise(() => {}));
  await page.goto('/mini-app/', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.splash-video.splash-video-fallback')).toBeVisible();
  await expect(page.locator('.splash-video-poster img')).toBeVisible();
});
test('native phone shows winter poster immediately while the media is buffering', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installTelegram(page);
  let resolveMe;
  const waiting = new Promise((resolve) => { resolveMe = resolve; });
  await page.route('**/api/v1/me', async (route) => {
    await waiting;
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ telegram_id: 777, first_name: 'QA', balance_rox: '100' }),
    });
  });
  await page.route('**/api/v1/onboarding', (route) => route.fulfill({
    status: 200, contentType: 'application/json',
    body: '{"enabled":true,"completed":false,"version":"qa"}',
  }));
  await page.route(/\/mini-app\/loading\/.*\.(mp4|webm)(\?.*)?$/, (route) => route.abort());
  await page.route('**/api/v1/generations/models', (route) => route.fulfill({
    status: 200, contentType: 'application/json', body: '{"models":[],"families":[]}',
  }));
  await page.goto('/mini-app/', { waitUntil: 'domcontentloaded' });
  const splash = page.locator('.splash-video');
  await expect(splash).toBeVisible();
  await expect(splash.locator('.splash-video-poster img')).toBeVisible();
  const onboardingOverlay = page.locator('.onboarding-overlay.roxy-onboarding-v2');
  await expect(onboardingOverlay).toBeVisible();
  // Auth-to-app handoff can replace the splash DOM node during WebKit hydration.
  // Read both live layers and their hit-test order in one browser task. Retry
  // only the observation, not the expected layering or the actual app behavior.
  await expect.poll(() => page.evaluate(() => {
    const splash = document.querySelector('.splash-video');
    const onboarding = document.querySelector('.onboarding-overlay.roxy-onboarding-v2');
    if (!splash?.isConnected || !onboarding?.isConnected) return false;
    const splashLayer = Number.parseInt(getComputedStyle(splash).zIndex, 10);
    const onboardingLayer = Number.parseInt(getComputedStyle(onboarding).zIndex, 10);
    const top = document.elementFromPoint(window.innerWidth / 2, window.innerHeight / 2);
    return splashLayer > onboardingLayer && !!top && splash.contains(top);
  }), { message: 'winter splash must be the actual topmost layer above onboarding' }).toBe(true);

  await expect.poll(() => splash.locator('.splash-video-poster img').evaluate((element) => element.complete && element.naturalWidth > 0)).toBe(true);
  expect(await splash.locator('.splash-video-poster img').evaluate((element) => element.currentSrc)).toContain('roxy-winter-poster-mobile-9x16.svg');
  await expect(page.locator('.splash-video-fallback-mark, .splash-orbit, .splash-progress, .splash:not(.splash-video)[role="status"]')).toHaveCount(0);
  expect(await splash.locator('video').locator('source').first().getAttribute('type')).toBe('video/mp4');
  resolveMe();
  await expect(splash).toHaveCount(0);
});


test('winter startup holds for seven seconds even when data is ready and video fails', async ({ page }) => {
  await installTelegram(page);
  await page.addInitScript(() => {
    HTMLMediaElement.prototype.play = () => Promise.reject(new Error('autoplay blocked'));
  });
  await page.route('**/api/v1/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = path === '/api/v1/me'
      ? { telegram_id: 777, first_name: 'QA', balance_rox: '100' }
      : path === '/api/v1/generations/models' ? { models: [], families: [] }
      : path === '/api/v1/onboarding' ? { enabled: false, completed: true }
      : { items: [] };
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  });
  await page.goto('/mini-app/?__roxy_e2e_splash=1', { waitUntil: 'domcontentloaded' });
  const splash = page.locator('.splash-video');
  await expect(splash).toBeVisible();
  await expect(splash).toHaveClass(/splash-video-fallback/);
  const started = Date.now();
  await expect(splash).toHaveCount(0, { timeout: 12_000 });
  await expect(page.locator('.roxy-app')).toBeVisible();
  // Allow the small gap between initial mount and first Playwright observation.
  expect(Date.now() - started).toBeGreaterThanOrEqual(6000);
  await page.locator('.bottom-nav button[data-roxy-customer-route="create"]').click();
  await expect(splash).toHaveCount(0);
});

test('winter startup still waits for slow app data after the minimum duration', async ({ page }) => {
  await installTelegram(page);
  let releaseMe;
  const gate = new Promise(resolve => { releaseMe = resolve; });
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/v1/me') await gate;
    const body = path === '/api/v1/me'
      ? { telegram_id: 777, first_name: 'QA', balance_rox: '100' }
      : path === '/api/v1/generations/models' ? { models: [], families: [] }
      : path === '/api/v1/onboarding' ? { enabled: false, completed: true }
      : { items: [] };
    return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  });
  await page.goto('/mini-app/?__roxy_e2e_splash=1', { waitUntil: 'domcontentloaded' });
  const splash = page.locator('.splash-video');
  await expect(splash).toBeVisible();
  await page.waitForTimeout(7300);
  await expect(splash).toBeVisible();
  releaseMe();
  await expect(splash).toHaveCount(0);
});

for (const [width, height, poster] of [[390, 844, 'mobile-9x16'], [1440, 900, 'web-16x9']]) {
  test(`reduced-motion uses only winter artwork at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await installTelegram(page);
    await page.route('**/api/v1/me', async () => new Promise(() => {}));
    await page.goto('/mini-app/', { waitUntil: 'domcontentloaded' });
    const splash = page.locator('.splash-video');
    await expect(splash).toHaveClass(/splash-video-fallback/);
    const image = splash.locator('.splash-video-poster img');
    await expect(image).toBeVisible();
    await expect.poll(() => image.evaluate(node => node.complete && node.naturalWidth > 0)).toBe(true);
    expect(await image.evaluate(node => node.currentSrc)).toContain(`roxy-winter-poster-${poster}.svg`);
    await expect(page.locator('.splash-video-fallback-mark, .splash-orbit, .splash-progress')).toHaveCount(0);
  });
}
