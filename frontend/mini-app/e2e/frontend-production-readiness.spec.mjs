import { expect, test } from '@playwright/test';

test.beforeEach(async ({ page }) => {
  page.__frontendAuditErrors = [];
  page.__frontendAuditAllowResourceErrors = false;
  page.on('pageerror', (error) => page.__frontendAuditErrors.push(`pageerror: ${error.message}`));
  page.on('console', (message) => {
    if (message.type() !== 'error') return;
    const text = message.text();
    if (
      page.__frontendAuditAllowResourceErrors
      && text.includes('Failed to load resource: the server responded with a status of 503')
    ) return;
    page.__frontendAuditErrors.push(`console: ${text}`);
  });
});

test.afterEach(async ({ page }) => {
  expect(page.__frontendAuditErrors || []).toEqual([]);
});

function allowExpected503ResourceError(page) {
  // Browsers emit a console error for an intentionally mocked 503 even when
  // the application handles it correctly. Scope this exception to tests that
  // explicitly inject a 503 so unexpected console errors remain release blockers.
  page.__frontendAuditAllowResourceErrors = true;
}

function userAlert(page) {
  // Next.js owns an off-screen route announcer with role=alert. Customer error
  // assertions must target the actual visible ROXY action error instead.
  return page.locator('.action-error[role="alert"]');
}

async function installTelegram(page) {
  await page.addInitScript(() => {
    window.__supportTelegramUrl = '';
    window.Telegram = {
      WebApp: {
        initData: 'query_id=frontend-audit&hash=test',
        initDataUnsafe: { user: { id: 777, first_name: 'QA', username: 'qa_user' } },
        ready() {}, expand() {}, close() {}, onEvent() {}, offEvent() {}, openLink() {},
        openTelegramLink(url) { window.__supportTelegramUrl = url; },
        BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
        HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
      },
    };
  });
}

function json(route, body, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}


async function expectTouchTargets(page) {
  const undersized = await page.locator('button:visible').evaluateAll((buttons) => buttons
    .map((button) => {
      const rect = button.getBoundingClientRect();
      return {
        label: button.getAttribute('aria-label') || button.textContent?.trim() || button.className || 'button',
        width: Math.round(rect.width * 10) / 10,
        height: Math.round(rect.height * 10) / 10,
      };
    })
    .filter((item) => item.width < 43.5 || item.height < 43.5));
  expect(undersized).toEqual([]);

  const unnamed = await page.locator('button:visible').evaluateAll((buttons) => buttons
    .filter((button) => !(button.getAttribute('aria-label') || button.getAttribute('title') || button.textContent?.trim()))
    .map((button) => button.className || 'button'));
  expect(unnamed).toEqual([]);
}

async function mockMe(page) {
  await page.route('**/api/v1/me', (route) => json(route, {
    id: 'user_1',
    telegram_id: 777,
    first_name: 'QA',
    username: 'qa_user',
    balance_rox: '150.00',
  }));
}

test('settings never exposes editable defaults before preferences load and can retry a failed load', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  allowExpected503ResourceError(page);
  let attempts = 0;
  let releaseFirstLoad;
  const firstLoadGate = new Promise((resolve) => { releaseFirstLoad = resolve; });
  await page.route('**/api/v1/me/preferences', async (route) => {
    if (route.request().method() !== 'GET') {
      return json(route, {
        ui_language: 'en',
        notifications_enabled: false,
        marketing_notifications: false,
        profile_discoverable: true,
      });
    }
    attempts += 1;
    if (attempts === 1) {
      // Keep the first response pending until loading-state assertions finish.
      await firstLoadGate;
      return json(route, { detail: 'internal preference storage exploded' }, 503);
    }
    return json(route, {
      ui_language: 'en',
      notifications_enabled: false,
      marketing_notifications: false,
      profile_discoverable: true,
    });
  });

  try {
    await page.goto('/mini-app/settings/');
    await expect.poll(() => attempts).toBe(1);
    await expect(page.getByText('Загружаем настройки…')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Сохранить' })).toBeDisabled();
  } finally {
    releaseFirstLoad();
  }

  await expect(userAlert(page)).toContainText('Сервис временно недоступен');
  await expect(userAlert(page)).not.toContainText('internal preference storage exploded');
  await page.getByRole('button', { name: 'Повторить загрузку' }).click();

  await expect(page.getByLabel('Язык интерфейса')).toHaveValue('en');
  await expect(page.getByRole('button', { name: 'Сохранить' })).toBeEnabled();
  await expectTouchTargets(page);
});

test('notification loading does not flash empty state and one notification cannot double-submit read', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  let readRequests = 0;
  let releaseList;
  const listGate = new Promise(resolve => { releaseList = resolve; });
  let releaseRead;
  const readGate = new Promise(resolve => { releaseRead = resolve; });
  await page.route('**/api/v1/notifications?limit=100', async (route) => {
    await listGate;
    return json(route, {
      unread_count: 1,
      items: [{
        id: 'notice_1',
        kind: 'generation',
        title: 'Готово',
        body: 'Генерация завершена',
        is_read: false,
        created_at: '2026-09-16T06:00:00Z',
      }],
    });
  });
  await page.route('**/api/v1/notifications/notice_1/read', async (route) => {
    readRequests += 1;
    await readGate;
    return json(route, { ok: true });
  });

  try {
    await page.goto('/mini-app/notifications/');
    await expect(page.getByText('Загружаем уведомления…')).toBeVisible();
    await expect(page.getByText('Уведомлений пока нет.')).toHaveCount(0);
  } finally { releaseList(); }

  const notice = page.getByRole('button', { name: /Готово/ });
  await expect(notice).toBeVisible();
  try {
    await notice.click();
    await expect(notice).toBeDisabled();
    await notice.click({ force: true });
    await expect.poll(() => readRequests).toBe(1);
  } finally { releaseRead(); }
  await expectTouchTargets(page);
});

test('subscriptions distinguish loading from empty and media cards have an accessible name', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  let releaseSubscriptions;
  const subscriptionsGate = new Promise(resolve => { releaseSubscriptions = resolve; });
  let authorRequests = 0;
  let feedRequests = 0;
  await page.route('**/api/v1/social/subscriptions?limit=100', async (route) => {
    authorRequests += 1;
    await subscriptionsGate;
    return json(route, {
      items: [{
        id: 'author_1',
        display_name: 'Анна',
        username: 'anna',
        referral_code: 'anna',
        profile_discoverable: true,
        subscribed_by_me: true,
        subscribed_at: '2026-09-16T06:00:00Z',
      }],
    });
  });
  await page.route('**/api/v1/social/subscriptions/feed?limit=50&offset=0', async (route) => {
    feedRequests += 1;
    await subscriptionsGate;
    return json(route, {
      items: [{
        id: 'feed_1',
        preview_url: 'https://cdn.roxy.test/feed.jpg',
        result_url: null,
        result_urls: [],
        media: [],
        author: { display_name: 'Анна', telegram_id: 777 },
      }],
    });
  });
  await page.route('https://cdn.roxy.test/**', (route) => route.fulfill({
    status: 200,
    contentType: 'image/png',
    body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9WlVfFsAAAAASUVORK5CYII=', 'base64'),
  }));

  try {
    await page.goto('/mini-app/subscriptions/');
    await expect.poll(() => [authorRequests, feedRequests]).toEqual([1, 1]);
    await expect(page.getByText('Загружаем подписки…')).toBeVisible();
    await expect(page.getByText('Здесь появятся публикации авторов, на которых вы подпишетесь.')).toHaveCount(0);
  } finally {
    releaseSubscriptions();
  }

  await expect(page.getByRole('button', { name: /Открыть работу Анна/ })).toBeVisible();
  await expect(page.getByText('Загружаем подписки…')).toHaveCount(0);
  await expectTouchTargets(page);
});

test('support contact is server-owned and disappears when direct contact is not configured', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  let configured = true;

  await page.route('**/api/v1/support/contact', (route) => json(route, configured
    ? { configured: true, url: 'https://t.me/roxy_support', handle: '@roxy_support' }
    : { configured: false, url: null, handle: null }));
  await page.route('**/api/v1/support/tickets?limit=100', (route) => json(route, { items: [] }));

  await page.goto('/mini-app/support/');
  const contact = page.getByRole('button', { name: 'Написать @roxy_support' });
  await expect(contact).toBeVisible();
  await contact.click();
  await expect.poll(() => page.evaluate(() => window.__supportTelegramUrl)).toBe('https://t.me/roxy_support');

  configured = false;
  await page.reload();
  await expect(page.getByRole('button', { name: /Написать @/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Создать обращение' })).toBeVisible();
  await expectTouchTargets(page);
});


test('promo bootstrap failure is an error with retry, never a fake inactive promo', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  allowExpected503ResourceError(page);
  let attempts = 0;
  await page.route('**/api/v1/promocodes/active', (route) => {
    attempts += 1;
    if (attempts === 1) return json(route, { detail: 'database stack trace should stay private' }, 503);
    return json(route, { active: false, program_active: true });
  });

  await page.goto('/mini-app/promocodes/');
  await expect(userAlert(page)).toContainText('Сервис временно недоступен');
  await expect(page.getByLabel('Промокод')).toHaveCount(0);
  await page.getByRole('button', { name: 'Повторить загрузку' }).click();
  await expect(page.getByLabel('Промокод')).toBeVisible();
});

test('creator application is unavailable until authoritative partnership status loads', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  // Hold the actual response until assertions have observed the pending
  // state; a fixed 250 ms delay races slow WebKit hydration and navigation.
  let releaseStatus;
  const statusGate = new Promise((resolve) => { releaseStatus = resolve; });
  let markStatusRequested;
  const statusRequested = new Promise((resolve) => { markStatusRequested = resolve; });
  await page.route('**/api/v1/creator-partnership', async (route) => {
    markStatusRequested();
    await statusGate;
    return json(route, { application: null, agreement: null, grants: [], total_granted_rox: '0' });
  });

  try {
    await page.goto('/mini-app/creator-partnership/', { waitUntil: 'domcontentloaded' });
    await statusRequested;
    await expect(page.getByText('Загружаем статус партнёрства…')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Отправить заявку' })).toHaveCount(0);
  } finally {
    releaseStatus();
  }
  await expect(page.getByRole('button', { name: 'Отправить заявку' })).toBeVisible();
});

test('partner withdrawal honors the server minimum before allowing submit', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  // Hold the authoritative response until the loading-state assertion has
  // actually run. A 200 ms wall-clock delay races WebKit navigation/hydration.
  let releaseStats;
  const statsGate = new Promise((resolve) => { releaseStats = resolve; });
  await page.route('**/api/v1/referrals/stats', async (route) => {
    await statsGate;
    return json(route, {
      withdrawable_rub: '1500',
      pending_referral_rub: '0',
      partner_total_earned_rub: '1500',
      transferred_to_rox: '0',
      pending_withdrawals: '0',
      minimum_withdrawal_rub: '500',
      rub_per_rox: '1',
    });
  });
  await page.route('**/api/v1/referrals/withdrawals?limit=50', (route) => json(route, { items: [] }));
  await page.route('**/api/v1/referrals/wallet-transfers?limit=50', (route) => json(route, { items: [] }));

  try {
    await page.goto('/mini-app/partner-wallet/', { waitUntil: 'domcontentloaded' });
    await expect(page.getByText('Загружаем партнёрский баланс…')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Создать заявку' })).toHaveCount(0);
  } finally {
    releaseStats();
  }

  const amount = page.getByLabel('Сумма, ₽').nth(1);
  const requisites = page.getByLabel('Реквизиты');
  const submit = page.getByRole('button', { name: 'Создать заявку' });
  await amount.fill('100');
  await requisites.fill('СБП');
  await expect(submit).toBeDisabled();
  await amount.fill('500');
  await expect(submit).toBeEnabled();
});

test('payments show bootstrap progress instead of a false unavailable state', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  const packages = {
    provider: 'yookassa',
    label: 'ЮKassa',
    configured: true,
    currencies: ['RUB'],
    packages: {
      starter: { credits: '300', bonus_credits: '30', total_credits: '330', prices: { RUB: '300' } },
    },
  };
  // Synchronize with the pending provider request rather than elapsed time.
  let releasePackages;
  const packagesGate = new Promise((resolve) => { releasePackages = resolve; });
  let markPackagesRequested;
  const packagesRequested = new Promise((resolve) => { markPackagesRequested = resolve; });
  await page.route('**/api/v1/payments/yookassa/packages', async (route) => {
    markPackagesRequested();
    await packagesGate;
    return json(route, packages);
  });
  await page.route('**/api/v1/payments/card/packages', (route) => json(route, { ...packages, provider: 'card', label: 'Lava Top', configured: false, packages: {} }));
  await page.route('**/api/v1/payments/crypto/packages', (route) => json(route, { ...packages, provider: 'cryptobot', label: 'CryptoBot', configured: false, packages: {} }));
  await page.route('**/api/v1/payments?limit=50', (route) => json(route, { items: [] }));
  await page.route('**/api/v1/promocodes/active', (route) => json(route, { active: false, program_active: true }));

  try {
    await page.goto('/mini-app/payments/', { waitUntil: 'domcontentloaded' });
    await packagesRequested;
    await expect(page.getByText('Загружаем способы оплаты и историю…')).toBeVisible();
    await expect(page.getByText('Пополнение сейчас недоступно.')).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toHaveCount(0);
  } finally {
    releasePackages();
  }
  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toBeVisible();
});


test('support ticket load failure never masquerades as an empty inbox and can recover', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  allowExpected503ResourceError(page);
  let attempts = 0;
  await page.route('**/api/v1/support/contact', (route) => json(route, { configured: false, url: null, handle: null }));
  await page.route('**/api/v1/support/tickets?limit=100', (route) => {
    attempts += 1;
    if (attempts === 1) return json(route, { detail: 'private support storage failure' }, 503);
    return json(route, { items: [] });
  });

  await page.goto('/mini-app/support/');
  await expect(userAlert(page)).toContainText('Сервис временно недоступен');
  await expect(page.getByText('Обращений пока нет.')).toHaveCount(0);
  await page.getByRole('button', { name: 'Обновить' }).click();
  await expect(page.getByText('Обращений пока нет.')).toBeVisible();
  await expect(userAlert(page)).toHaveCount(0);
});

test('payment bootstrap failure exposes an explicit retry that restores providers', async ({ page }) => {
  await installTelegram(page);
  await mockMe(page);
  allowExpected503ResourceError(page);
  let attempt = 0;
  const available = {
    provider: 'yookassa',
    label: 'ЮKassa',
    configured: true,
    currencies: ['RUB'],
    packages: {
      starter: { credits: '300', bonus_credits: '30', total_credits: '330', prices: { RUB: '300' } },
    },
  };
  await page.route('**/api/v1/payments/yookassa/packages', (route) => {
    attempt += 1;
    return attempt === 1 ? json(route, { detail: 'provider config unavailable' }, 503) : json(route, available);
  });
  await page.route('**/api/v1/payments/card/packages', (route) => json(route, { configured: false, provider: 'card', label: 'Lava Top', currencies: ['RUB'], packages: {} }));
  await page.route('**/api/v1/payments/crypto/packages', (route) => json(route, { configured: false, provider: 'cryptobot', label: 'CryptoBot', currencies: ['RUB'], packages: {} }));
  await page.route('**/api/v1/payments?limit=50', (route) => json(route, { items: [] }));
  await page.route('**/api/v1/promocodes/active', (route) => json(route, { active: false, program_active: true }));

  await page.goto('/mini-app/payments/');
  await expect(page.getByText('Пополнение сейчас недоступно. Попробуйте ещё раз позже.')).toBeVisible();
  const retry = page.getByRole('button', { name: 'Повторить загрузку' });
  await expect(retry).toBeVisible();
  await retry.click();
  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toBeVisible();
});
