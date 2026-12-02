import { expect, test } from '@playwright/test';

const TREND_ID = '12345678-1234-4234-8234-123456789abc';
const SHARE_LINK = `https://t.me/RoxyExampleBot?start=trend_${TREND_ID}_ref_777`;
const WEB_REF = 'refw_abc12378abcd4234abcd123456789abc';
const WEB_LINK = `https://roxyaistudio.online/mini-app/trend/?id=${TREND_ID}&ref=${WEB_REF}`;
const SHARE_URL = `https://t.me/share/url?url=${encodeURIComponent(SHARE_LINK)}&text=${encodeURIComponent('Попробуй тренд «Плёночный портрет» в ROXY ✨')}`;

async function installTelegram(page) {
  await page.addInitScript(() => {
    window.__trendShareUrl = '';
    window.Telegram = {
      WebApp: {
        initData: 'query_id=e2e&hash=test',
        initDataUnsafe: { user: { id: 777, first_name: 'QA', username: 'qa_user' } },
        ready() {},
        expand() {},
        close() {},
        onEvent() {},
        offEvent() {},
        openLink() {},
        openTelegramLink(url) { window.__trendShareUrl = url; },
        BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
        HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
      },
    };
  });
}

async function mockTrendApi(page, { webOnly = false } = {}) {
  await page.route('**/api/v1/trends/**', (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const json = (body, status = 200) => route.fulfill({
      status,
      contentType: 'application/json',
      body: JSON.stringify(body),
    });

    if (path === `/api/v1/trends/${TREND_ID}` && request.method() === 'GET') {
      return json({
        id: TREND_ID,
        title: 'Плёночный портрет',
        description: 'Мягкий плёночный портрет',
        media_type: 'image',
        preview_url: null,
        model: { id: 'nano-banana-pro', title: 'Nano Banana Pro' },
        cost_rox: '25.00',
        admin_free: false,
        usage_count: 128,
        reference_requirements: { min: 0, max: 0 },
      });
    }
    if (path === `/api/v1/trends/${TREND_ID}/share` && request.method() === 'POST') {
      const link = webOnly ? WEB_LINK : SHARE_LINK;
      return json({
        id: TREND_ID,
        channel: webOnly ? 'web' : 'telegram',
        link,
        copy_link: link,
        share_text: 'Попробуй тренд «Плёночный портрет» в ROXY ✨',
        share_url: webOnly ? `https://t.me/share/url?url=${encodeURIComponent(link)}` : SHARE_URL,
      });
    }
    return json({ detail: 'Not found' }, 404);
  });
}

test('trend detail shows usage count and offers native Telegram sharing', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installTelegram(page);
  await mockTrendApi(page);

  await page.goto(`/mini-app/trend/?id=${TREND_ID}`);
  await expect(page.getByRole('heading', { name: 'Плёночный портрет' })).toBeVisible();
  await expect(page.getByText('🔥 128 запусков', { exact: true })).toBeVisible();
  const shareRequest = page.waitForRequest((request) =>
    new URL(request.url()).pathname === `/api/v1/trends/${TREND_ID}/share`
      && request.method() === 'POST'
  );
  await page.getByRole('button', { name: 'Поделиться трендом', exact: true }).click();
  await shareRequest;

  const dialog = page.getByRole('dialog', { name: 'Поделиться трендом' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('button', { name: /Скопировать ссылку/ })).toBeVisible();
  await dialog.getByRole('button', { name: /Поделиться в Telegram/ }).click();
  await expect.poll(() => page.evaluate(() => window.__trendShareUrl)).toBe(SHARE_URL);
});

test('shared trend opens exactly once per navigation and can be reopened', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await installTelegram(page);
  await mockTrendApi(page);

  const sharedUrl = `/mini-app/?startapp=trend_${TREND_ID}`;
  await page.goto(sharedUrl);
  await expect(page).toHaveURL(new RegExp(`/mini-app/trend/\\?id=${TREND_ID}$`));
  await expect(page.getByRole('heading', { name: 'Плёночный портрет' })).toBeVisible();

  await page.getByRole('button', { name: 'ROXY — главная' }).click();
  await expect(page).toHaveURL(/\/mini-app\/\?route=home$/);
  await page.waitForTimeout(500);
  await expect(page).toHaveURL(/\/mini-app\/\?route=home$/);

  await page.goto(sharedUrl);
  await expect(page).toHaveURL(new RegExp(`/mini-app/trend/\\?id=${TREND_ID}$`));
  await expect(page.getByRole('heading', { name: 'Плёночный портрет' })).toBeVisible();
});

test('web-only account shares and copies the direct trend link without Telegram', async ({ page }) => {
  await page.addInitScript(() => {
    window.__copiedTrendLinks = [];
    window.__trendWebPopup = '';
    window.open = (url) => { window.__trendWebPopup = url; return null; };
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: async value => { window.__copiedTrendLinks.push(value); } },
    });
  });
  await page.route('**/api/v1/web-auth/me', route =>
    route.fulfill({ json: { authenticated: true } }));
  await mockTrendApi(page, { webOnly: true });

  await page.goto(`/mini-app/trend/?id=${TREND_ID}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByRole('heading', { name: 'Плёночный портрет' })).toBeVisible();
  await page.getByRole('button', { name: 'Поделиться трендом', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Поделиться трендом' });
  await expect(dialog).toBeVisible();
  await dialog.getByRole('button', { name: /Скопировать ссылку/ }).click();
  await expect(dialog).toBeHidden();
  await page.getByRole('button', { name: 'Скопировать ссылку тренда', exact: true }).click();
  await expect.poll(() => page.evaluate(() => window.__copiedTrendLinks)).toEqual([WEB_LINK, WEB_LINK]);
  await expect(page.getByRole('alert').filter({ hasText: /Telegram/ })).toHaveCount(0);
  expect(await page.evaluate(() => window.__trendWebPopup)).toBe('');
  await page.getByRole('button', { name: 'Поделиться трендом', exact: true }).click();
  await dialog.getByRole('button', { name: /Поделиться в Telegram/ }).click();
  const telegramShare = new URL(await page.evaluate(() => window.__trendWebPopup));
  expect(telegramShare.origin).toBe('https://t.me');
  expect(telegramShare.searchParams.get('url')).toBe(WEB_LINK);
});

test('a guest opening a web trend link keeps its Google destination without tab storage', async ({ page }) => {
  await page.addInitScript(() => {
    const setItem = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === '__roxy_browser_resume_v1') throw new DOMException('Storage disabled', 'SecurityError');
      setItem.call(this, key, value);
    };
  });
  await page.route('**/api/v1/web-auth/me', route =>
    route.fulfill({ json: { authenticated: false } }));
  await page.route('**/api/v1/web-auth/config', route =>
    route.fulfill({ json: { providers: { google: true } } }));

  const original = new URL(WEB_LINK);
  await page.goto(original.pathname + original.search, { waitUntil: 'domcontentloaded' });
  await expect(page).toHaveURL(url => url.pathname === '/login' && url.searchParams.get('trend') === TREND_ID && url.searchParams.get('ref') === WEB_REF);
  const google = page.getByRole('link', { name: /Войти через Google/ });
  await expect(google).toBeVisible();
  expect(new URL(await google.getAttribute('href'), page.url()).searchParams.get('next'))
    .toBe(original.pathname + original.search);
});
