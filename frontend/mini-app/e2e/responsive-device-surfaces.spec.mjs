import { expect, test } from '@playwright/test';

const model = {
  id: 'nano-banana-2',
  title: 'Nano Banana 2',
  family: 'nanobanana',
  media_type: 'image',
  operation: 'generate_or_edit',
  price_rox: '15.00',
  ui_schema: {
    groups: [{ id: 'prompt', title: 'Описание' }],
    fields: [{ name: 'prompt', label: 'Промпт', control: 'textarea', group: 'prompt', required: true }],
    defaults: {},
  },
};

const family = {
  id: 'nano_banana',
  family: 'nano_banana',
  title: 'Nano Banana',
  media_types: ['image'],
  variant_count: 1,
  price_from_rox: '15.00',
  variants: [{ id: model.id, title: model.title, version: '2', media_type: 'image', operation: 'auto', price_rox: '15.00' }],
};

const generation = {
  id: 'gen_1',
  status: 'succeeded',
  model,
  prompt: 'Неоновый портрет',
  result_url: null,
  result_urls: [],
  media: [],
  prompt_actions_allowed: true,
  publication_scope: 'private',
  is_profile_visible: false,
  is_public_feed: false,
  created_at: '2026-08-22T10:00:00Z',
};

const feedCard = {
  ...generation,
  id: 'feed_1',
  model: model.title,
  likes_count: 12,
  shares_count: 2,
  comments_count: 1,
  liked_by_me: false,
  is_mine: true,
  publication_scope: 'feed',
  is_profile_visible: true,
  is_public_feed: true,
  surface: 'feed',
  feed_published_at: generation.created_at,
};

const trend = {
  id: 'trend_1',
  title: 'Неоновый портрет',
  description: 'Быстрый старт',
  media_type: 'image',
  model: { id: model.id, title: model.title, family: model.family },
  cost_rox: '15.00',
  reference_requirements: { kind: 'none', min: 0, max: 0 },
  prompt_hidden: true,
  prompt_actions_allowed: false,
};

async function mockRoxy(page, { safeArea = { top: 0, bottom: 0, left: 0, right: 0 }, onboardingReady } = {}) {
  const ready = Promise.all(['/api/v1/onboarding', '/api/v1/me'].map(async (path) => {
    const response = await page.waitForResponse((candidate) => (
      new URL(candidate.url()).pathname === path && candidate.request().method() === 'GET'
    ));
    expect(response.status()).toBe(200);
    expect(await response.finished()).toBeNull();
  }));
  // The caller awaits this promise before asserting surface readiness. Keep
  // teardown of a deliberately failing held-response regression handled too.
  void ready.catch(() => {});

  await page.addInitScript((insets) => {
    window.Telegram = {
      WebApp: {
        initData: 'query_id=responsive&hash=test',
        initDataUnsafe: { user: { id: 777, first_name: 'QA', username: 'qa_user' } },
        contentSafeAreaInset: insets,
        viewportStableHeight: window.innerHeight,
        ready() {}, expand() {}, close() {}, onEvent() {}, offEvent() {},
        openLink(url) { (window.__qaExternalLinks ||= []).push(url); },
        BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
        HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
      },
    };
  }, safeArea);

  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/api/v1/me') return json({ id: 'user_1', telegram_id: 777, first_name: 'QA', username: 'qa_user', balance_rox: '150.00' });
    if (path === '/api/v1/onboarding') {
      await onboardingReady;
      return json({ enabled: false, completed: true });
    }
    if (path === '/api/v1/generations/models') return json({ models: [model], families: [family] });
    if (path === '/api/v1/generations/quote') return json({ cost_rox: '15.00', cost_rub: '150.00', balance_rox: '150.00', enough_balance: true });
    if (path === '/api/v1/generations' && method === 'POST') return json({ id: 'gen_new', status: 'queued', cost_rox: '15.00' }, 202);
    if (path === '/api/v1/generations') return json({ items: [generation], has_more: false, next_before: null });
    if (path === '/api/v1/generations/gen_1/action-context') return json({
      generation: { id: generation.id, status: generation.status, media_type: 'image', model_id: model.id, model_title: model.title, prompt: generation.prompt },
      action: { id: 'remix', label: 'Повторить', derivative: true },
      candidate_models: [model],
      defaults: { model_id: model.id, prompt: generation.prompt, parameters: {}, billing_seconds: null },
      source_url: null,
      source_references: { images: [] },
      edit_presets: [],
    });
    if (path.startsWith('/api/v1/generations/')) return json(generation);
    if (path === '/api/v1/feed') return json({ items: [feedCard] });
    if (/^\/api\/v1\/profiles\/[^/]+\/feed$/.test(path)) return json({ items: [feedCard] });
    if (path === '/api/v1/trends') return json({ items: [trend] });
    if (path === '/api/v1/trends/trend_1') return json(trend);
    if (path.startsWith('/api/v1/prompt-tools')) return json(path === '/api/v1/prompt-tools' ? { items: [] } : { id: 'prompt_task', status: 'succeeded', result: {} });
    if (path === '/api/v1/references') return json({ items: [] });
    if (path === '/api/v1/references/touch') return json({ touched: 0 });
    if (path === '/api/v1/referrals/stats') return json({ referral_link: 'https://t.me/roxy?start=ref_777', first_line: 2, second_line: 1, partner_balance_rub: '1200' });
    if (path === '/api/v1/referrals/rewards') return json({ items: [] });
    if (path === '/api/v1/referrals/invitations') return json({ items: [] });
    if (path === '/api/v1/me/transactions') return json([]);
    if (path === '/api/v1/payments/card/packages') return json({ configured: true, packages: { starter: { credits: '100', prices: { RUB: '100' } } } });
    if (path === '/api/v1/payments/yookassa/packages') return json({ provider: 'yookassa', label: 'ЮKassa', configured: true, currencies: ['RUB'], packages: { starter: { credits: '100', bonus_credits: '0', total_credits: '100', prices: { RUB: '100' } } } });
    if (path === '/api/v1/batch-generations') return json({ items: [] });
    if (path === '/api/v1/batch-generations/quote') return json({ input_count: 1, per_item_cost_credits: '15.00', total_cost_credits: '15.00' });
    return json({ items: [] });
  });
  return { ready };
}


async function expectApplicationSurfaceReady(page, fixture) {
  await fixture.ready;
  await expect(page.locator('.roxy-onboarding-v2')).toHaveCount(0);
  await expect(page.locator('.roxy-app')).toBeVisible();
  const main = page.locator('.roxy-app > main.main-shell');
  await expect(main).toHaveCount(1);
  await expect(main).toBeVisible();
  await expect(main).not.toBeEmpty();
  return main;
}

async function expectNoHorizontalOverflow(page) {
  await expect.poll(() => page.evaluate(() => {
    const viewport = window.innerWidth;
    return document.documentElement.scrollWidth <= viewport + 1 && document.body.scrollWidth <= viewport + 1;
  })).toBe(true);
}

const devices = [
  { name: '320 phone', viewport: { width: 320, height: 568 } },
  { name: '360 phone', viewport: { width: 360, height: 740 } },
  { name: '375 phone', viewport: { width: 375, height: 812 } },
  { name: '390 phone', viewport: { width: 390, height: 844 } },
  { name: '414 phone', viewport: { width: 414, height: 896 } },
  { name: 'phone landscape', viewport: { width: 852, height: 393 } },
  { name: '768 tablet', viewport: { width: 768, height: 1024 } },
  { name: '1024 landscape tablet', viewport: { width: 1024, height: 768 } },
  { name: '1280 desktop', viewport: { width: 1280, height: 800 } },
  { name: '1440 desktop', viewport: { width: 1440, height: 900 } },
  { name: '1920 desktop', viewport: { width: 1920, height: 1080 } },
];

const rootRoutes = ['home', 'feed', 'catalog', 'create', 'ai-chat', 'history', 'profile', 'partners'];

for (const device of devices) {
  for (const route of rootRoutes) {
    test(`${route} fits ${device.name}`, async ({ page }) => {
      await page.setViewportSize(device.viewport);
      const fixture = await mockRoxy(page);
      await page.goto(`/mini-app/?route=${route}`);
      const main = await expectApplicationSurfaceReady(page, fixture);
      if (route === 'catalog') {
        await expect(main.getByRole('heading', { name: 'Тренды и модели', exact: true })).toBeVisible();
      }
      await expectNoHorizontalOverflow(page);

      const nav = page.locator('.bottom-nav');
      await expect(nav).toBeVisible();
      const navBox = await nav.boundingBox();
      expect(navBox).not.toBeNull();
      expect(navBox.x).toBeGreaterThanOrEqual(0);
      expect(navBox.x + navBox.width).toBeLessThanOrEqual(device.viewport.width + 1);

      const topbar = page.locator('.topbar');
      const topbarBox = await topbar.boundingBox();
      expect(topbarBox).not.toBeNull();
      expect(topbarBox.x).toBeGreaterThanOrEqual(0);
      expect(topbarBox.x + topbarBox.width).toBeLessThanOrEqual(device.viewport.width + 1);

      if (route === 'home' && [320, 390].includes(device.viewport.width)) {
        const topUpLabel = topbar.locator('.balance-button > span');
        await expect(topUpLabel).toHaveText('Пополнить баланс');
        await expect(topUpLabel).toBeVisible();
        const textFits = await topUpLabel.evaluate((label) => {
          const range = document.createRange();
          range.selectNodeContents(label);
          const text = range.getBoundingClientRect();
          const button = label.parentElement.getBoundingClientRect();
          return text.left >= button.left && text.right <= button.right
            && text.top >= button.top && text.bottom <= button.bottom
            && range.getClientRects().length === 1;
        });
        expect(textFits).toBe(true);
      }
    });
  }
}

test('Telegram safe area keeps native iPhone env fallback', async ({ page }) => {
  await page.setViewportSize({ width: 393, height: 852 });
  const fixture = await mockRoxy(page, { safeArea: { top: 24, bottom: 34, left: 0, right: 0 } });
  await page.goto('/mini-app/?route=home');
  await expectApplicationSurfaceReady(page, fixture);
  await expect.poll(() => page.evaluate(() => ({
    top: document.documentElement.style.getPropertyValue('--tg-safe-top'),
    bottom: document.documentElement.style.getPropertyValue('--tg-safe-bottom'),
  }))).toEqual({
    top: 'max(24px, env(safe-area-inset-top, 0px))',
    bottom: 'max(34px, env(safe-area-inset-bottom, 0px))',
  });
});

test('tablet home uses tablet grid instead of phone carousel', async ({ page }) => {
  await page.setViewportSize({ width: 834, height: 1194 });
  const fixture = await mockRoxy(page);
  await page.goto('/mini-app/?route=home');
  await expectApplicationSurfaceReady(page, fixture);
  await expect(page.locator('.home-screen')).toBeVisible();
  const features = page.locator('.catalog-feature-grid').first();
  await expect(features).toBeVisible();
  expect(await features.evaluate((node) => getComputedStyle(node).display)).toBe('grid');
  const shellWidth = await page.locator('.main-shell').evaluate((node) => node.getBoundingClientRect().width);
  expect(shellWidth).toBeGreaterThan(780);
});

test('landscape iPhone keeps navigation compact', async ({ page }) => {
  await page.setViewportSize({ width: 852, height: 393 });
  const fixture = await mockRoxy(page);
  await page.goto('/mini-app/?route=home');
  await expectApplicationSurfaceReady(page, fixture);
  const navBox = await page.locator('.bottom-nav').boundingBox();
  expect(navBox).not.toBeNull();
  expect(navBox.height).toBeLessThanOrEqual(68);
});

test('tablet balance button hands off to browser and payments page fits viewport', async ({ page }) => {
  await page.setViewportSize({ width: 834, height: 1194 });
  const fixture = await mockRoxy(page);
  await page.goto('/mini-app/?route=home');
  await expectApplicationSurfaceReady(page, fixture);
  const home = page.url();
  await expect(page.locator('.balance-button > span')).toHaveText('Пополнить баланс');
  await page.locator('.balance-button').click();
  await expect.poll(() => page.evaluate(() => window.__qaExternalLinks || [])).toEqual([
    new URL('/login?section=payments', home).href,
  ]);
  await expect(page).toHaveURL(home);
  // The browser approval and post-auth redirect are exercised separately in
  // public-site-entrypoints.spec.mjs; retain the payment layout assertions here.
  await page.goto('/mini-app/payments/');
  await expect(page).toHaveURL(/\/mini-app\/payments\//);
  await expect(page.getByRole('button', { name: 'Lava Top · резерв', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toHaveClass(/active/);
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});

test('catalog 360 readiness waits for completed onboarding status', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  let releaseOnboarding;
  const onboardingReady = new Promise((resolve) => { releaseOnboarding = resolve; });
  const fixture = await mockRoxy(page, { onboardingReady });
  await page.goto('/mini-app/?route=catalog');

  const gate = page.locator('.roxy-onboarding-v2');
  await expect(gate).toBeVisible();
  await expect(page.locator('.roxy-app > main.main-shell')).toBeVisible();
  const readiness = expectApplicationSurfaceReady(page, fixture);
  const settled = readiness.then(
    () => ({ state: 'ready' }),
    (error) => ({ state: 'failed', message: error.message }),
  );
  let deadline;
  try {
    // This bounded negative assertion tests a deliberately held server response;
    // it is not a delay used to make rendering assertions pass.
    const outcome = await Promise.race([
      settled,
      new Promise((resolve) => {
        deadline = setTimeout(() => resolve({ state: 'blocked' }), 250);
      }),
    ]);
    expect(outcome).toEqual({ state: 'blocked' });
    await expect(gate).toBeVisible();
  } finally {
    clearTimeout(deadline);
    releaseOnboarding();
  }
  await readiness;
  await expect(gate).toHaveCount(0);
  await expect(page.locator('.roxy-app > main.main-shell').getByRole('heading', {
    name: 'Тренды и модели', exact: true,
  })).toBeVisible();
  await expectNoHorizontalOverflow(page);
});
