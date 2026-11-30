import { expect, test } from '@playwright/test';

const model = {
  id: 'nano-banana-2',
  title: 'Nano Banana 2',
  family: 'nano_banana',
  media_type: 'image',
  operation: 'generate_or_edit',
  known_fields: ['prompt'],
  price_rox: '15.00',
  ui_schema: {
    fields: [{ name: 'prompt', label: 'Промпт', control: 'textarea', required: true }],
    defaults: {},
  },
};

const cryptoPackages = {
  starter: { credits: '100.00', bonus_credits: '0', total_credits: '100.00', prices: { RUB: '100.00' } },
};

async function mockApi(page, { paymentsFail = false, payments = [], disabledPromo = false } = {}) {
  await page.addInitScript(() => {
    window.Telegram = {
      WebApp: {
        initData: 'query_id=e2e&hash=test',
        initDataUnsafe: { user: { id: 777, first_name: 'QA', username: 'qa_user' } },
        ready() {}, expand() {}, close() {}, onEvent() {}, offEvent() {}, openLink(url) { window.__lastOpenedLink = url; }, openTelegramLink() {},
        BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
        HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
      },
    };
  });

  let promoActive = disabledPromo;

  await page.route('**/api/v1/**', (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/api/v1/me') return json({ id: 'user_1', telegram_id: 777, first_name: 'QA', username: 'qa_user', balance_rox: '150.00' });
    if (path === '/api/v1/me/overview') return json({ notifications: { unread: 0 }, support: { statuses: {} }, social: { following: 0, followers: 0 }, partner: { available_rub: '0.00', pending_rub: '0.00' }, payments: { total: 0 } });
    if (path === '/api/v1/me/transactions') return json([]);
    if (path === '/api/v1/onboarding') return json({ enabled: false, completed: true });
    if (path === '/api/v1/generations/models') return json({ models: [model], families: [] });
    if (path === '/api/v1/generations') return json({ items: [], has_more: false, next_before: null });
    if (path === '/api/v1/feed') return json({ items: [] });
    if (path === '/api/v1/trends') return json({ items: [] });
    if (/^\/api\/v1\/profiles\/[^/]+\/feed$/.test(path)) return json({ items: [] });
    if (path === '/api/v1/referrals/stats') return json({ referral_link: 'https://t.me/roxy?start=ref_777', first_line: 0, second_line: 0, partner_balance_rub: '0.00' });
    if (path === '/api/v1/referrals/rewards') return json({ items: [] });
    if (path === '/api/v1/referrals/invitations') return json({ items: [] });
    if (path === '/api/v1/references') return json({ items: [] });
    if (path === '/api/v1/discovery/home') return json({ slides: [] });
    if (path === '/api/v1/promocodes/active') return json(promoActive ? {
      active: true,
      program_active: true,
      bonus_eligible: !disabledPromo,
      code: 'KSENIA25',
      promo_id: '11111111-1111-4111-8111-111111111111',
      partner_user_id: '22222222-2222-4222-8222-222222222222',
      activated_at: '2026-09-15T12:00:00+00:00',
      welcome_rox_granted: '25.00',
      welcome_rox_current: '25.00',
      first_line_percent: '30.00',
      topup_partner_rox: '10.00',
      topup_user_rox: '50.00',
      topup_user_min_rub: '1000.00',
      package_discount_percent: '0',
    } : {
      active: false,
      program_active: true,
      code: null,
      promo_id: null,
      partner_user_id: null,
      activated_at: null,
      welcome_rox_granted: '0',
      welcome_rox_current: '0',
      first_line_percent: '30.00',
      topup_partner_rox: '10.00',
      topup_user_rox: '50.00',
      topup_user_min_rub: '1000.00',
      package_discount_percent: '0',
    });
    if (path === '/api/v1/promocodes/redeem' && request.method() === 'POST') {
      promoActive = true;
      return json({
        status: 'activated',
        code: 'KSENIA25',
        reward_rox: '0.00',
        welcome_rox: '25.00',
        first_line_percent: '30.00',
        topup_partner_rox: '10.00',
        topup_user_rox: '50.00',
        topup_user_min_rub: '1000.00',
        balance_rox: '150.00',
        message: 'Промокод активирован',
      });
    }
    if (path === '/api/v1/payments/card/packages') return json({
      provider: 'kassa',
      label: 'Оплата картой',
      configured: true,
      currencies: ['RUB'],
      packages: cryptoPackages,
    });
    if (path === '/api/v1/payments/yookassa/packages') return json({
      provider: 'yookassa',
      label: 'ЮKassa',
      configured: true,
      currencies: ['RUB'],
      packages: cryptoPackages,
    });
    if (path === '/api/v1/payments/crypto/packages') return json({
      provider: 'cryptobot',
      label: 'CryptoBot',
      configured: true,
      currencies: ['RUB'],
      packages: cryptoPackages,
    });
    if (path === '/api/v1/payments/crypto/2328/packages') return json({
      provider: '2328',
      label: '2328',
      configured: true,
      currencies: ['RUB'],
      packages: cryptoPackages,
    });
    if (path === '/api/v1/payments' && request.method() === 'GET') {
      return paymentsFail ? json({ detail: 'history unavailable' }, 503) : json({ items: payments });
    }
    if (path === '/api/v1/payments/crypto/checkout' && request.method() === 'POST') return json({
      id: 'crypto-payment-1',
      status: 'pending',
      provider: 'cryptobot',
      label: 'CryptoBot',
      payment_url: 'https://t.me/CryptoBot?start=invoice-test',
    }, 201);
    if (path === '/api/v1/payments/crypto/2328/checkout' && request.method() === 'POST') return json({
      id: 'crypto-payment-2',
      status: 'pending',
      provider: '2328',
      label: '2328',
      payment_url: 'https://go.2328.io/invoice-test',
    }, 201);
    return json({ items: [] });
  });
}

test('quick wallet shows exact package ROX without automatic bonuses', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page);
  await page.goto('/mini-app/?route=profile');
  await expect(page.locator('.profile-screen')).toBeVisible();

  const sourceUrl = page.url();
  await page.locator('button.balance-button').click();
  await expect.poll(() => page.evaluate(() => window.__lastOpenedLink)).toBe(new URL('/login?section=payments', sourceUrl).href);
  await expect(page).toHaveURL(sourceUrl);
  // Verify the payment surface independently of the mocked native handoff.
  await page.goto('/mini-app/payments/');
  await expect(page).toHaveURL(/\/mini-app\/payments\//);
  await expect(page.getByRole('button', { name: 'Lava Top · резерв', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toHaveClass(/active/);
  await expect(page.getByRole('button', { name: /100 ROX/ })).toBeVisible();
  await expect(page.getByText(/\+10 бонус/)).toHaveCount(0);
  await expect(page.getByRole('textbox', { name: 'Есть промокод?' })).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});


test('quick wallet keeps YooKassa primary with Lava reserve and CryptoBot available', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const providerCatalogRequests = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path === '/api/v1/payments/card/packages' || path === '/api/v1/payments/crypto/packages' || path === '/api/v1/payments/crypto/2328/packages') {
      providerCatalogRequests.push(path);
    }
  });
  await mockApi(page);
  await page.goto('/mini-app/?route=profile');
  const sourceUrl = page.url();
  await page.locator('button.balance-button').click();
  await expect.poll(() => page.evaluate(() => window.__lastOpenedLink)).toBe(new URL('/login?section=payments', sourceUrl).href);
  await expect(page).toHaveURL(sourceUrl);
  // Verify the payment surface independently of the mocked native handoff.
  await page.goto('/mini-app/payments/');
  await expect(page).toHaveURL(/\/mini-app\/payments\//);

  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toHaveClass(/active/);
  await expect(page.getByRole('button', { name: 'Lava Top · резерв', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'CryptoBot', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '2328', exact: true })).toHaveCount(0);
  await expect(page.getByRole('textbox', { name: 'Есть промокод?' })).toBeVisible();
  // Only the payment screen discovers providers; Profile no longer preloads them.
  expect(providerCatalogRequests.filter((path) => path === '/api/v1/payments/card/packages')).toHaveLength(1);
  expect(providerCatalogRequests.filter((path) => path === '/api/v1/payments/crypto/packages')).toHaveLength(1);
  expect(providerCatalogRequests).not.toContain('/api/v1/payments/crypto/2328/packages');
});


test('partner promo activates separately and checkout package stays exact', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let checkoutBody = null;
  await mockApi(page);
  await page.route('**/api/v1/payments', async (route) => {
    const request = route.request();
    if (request.method() === 'POST') {
      checkoutBody = request.postDataJSON();
      return route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify({
          id: 'yoo-promo-payment',
          status: 'pending',
          provider: 'yookassa',
          label: 'ЮKassa',
          package_id: 'starter',
          amount: '100.00',
          currency: 'RUB',
          credits: '100.00',
          base_credits: '100.00',
          bonus_credits: '0',
          promo_code: checkoutBody?.promo_code ?? null,
          promo_bonus_status: checkoutBody?.promo_code === 'KSENIA25' ? 'activated' : null,
          payment_url: 'https://pay.example/promo',
        }),
      });
    }
    return route.fallback();
  });
  await page.goto('/mini-app/payments/');
  await page.getByRole('textbox', { name: 'Есть промокод?' }).fill('KSENIA25');
  await page.getByRole('button', { name: 'Активировать промокод' }).click();

  await expect(page.getByText('Промокод активирован', { exact: true })).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Есть промокод?' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Промокод KSENIA25 выбран' })).toBeVisible();
  const selectedPackage = page.locator('.package-grid .package.active');
  await expect(selectedPackage).toContainText('100 ROX');
  await expect(selectedPackage).toContainText('Итого 100 ROX');
  await expect(page.getByText(/Обычный бонус выбранного пакета сохраняется/)).toHaveCount(0);
  await page.getByRole('button', { name: /Оплатить .* RUB через ЮKassa/ }).click();
  await expect.poll(() => checkoutBody).toEqual({
    provider: 'yookassa',
    package_id: 'starter',
    promo_code: 'KSENIA25',
  });
});

test('released promo is not rendered as credited bonus in payment history', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page, {
    payments: [{
      id: 'released-promo-payment',
      status: 'failed',
      provider: 'yookassa',
      label: 'ЮKassa',
      package_id: 'starter',
      amount: '100.00',
      currency: 'RUB',
      credits: '100.00',
      base_credits: '100.00',
      package_bonus_credits: '0',
      promo_bonus_credits: '0',
      bonus_credits: '0',
      promo_code: 'KSENIA25',
      promo_bonus_status: 'released',
      created_at: '2026-09-13T10:00:00Z',
    }],
  });
  await page.goto('/mini-app/payments/');

  const row = page.locator('.transaction').filter({ hasText: 'failed' }).first();
  await expect(row).toContainText('100 ROX');
  await expect(row).not.toContainText('125 ROX');
  await expect(row).not.toContainText('+25');
});

test('disabled attributed promo does not advertise a package bonus', async ({ page }) => {
  await mockApi(page, { disabledPromo: true });
  let checkoutBody = null;
  await page.route('**/api/v1/payments', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    checkoutBody = route.request().postDataJSON();
    return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({
      id: 'disabled-promo-payment', status: 'pending', provider: 'yookassa',
      package_id: 'starter', amount: '1000', currency: 'RUB', credits: '1000',
      payment_url: 'https://pay.example/disabled-promo',
    }) });
  });
  await page.route('**/api/v1/payments/yookassa/packages', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({
      provider: 'yookassa', label: 'ЮKassa', configured: true, currencies: ['RUB'],
      packages: { starter: { credits: '1000', bonus_credits: '150', total_credits: '1150', prices: { RUB: '1000' } } },
    }),
  }));
  await page.goto('/mini-app/payments/');
  const selectedPackage = page.locator('.package-grid .package.active');
  await expect(selectedPackage).toContainText('Итого 1 000 ROX');
  await expect(selectedPackage).not.toContainText('🎁');
  await expect(page.getByRole('textbox', { name: 'Есть промокод?' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Оплатить 1 000 RUB через ЮKassa' }).click();
  await expect.poll(() => checkoutBody).toEqual({ provider: 'yookassa', package_id: 'starter', promo_code: null });
});


test('payment history failure is surfaced without disabling checkout', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page, { paymentsFail: true });
  await page.goto('/mini-app/payments/');

  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toHaveClass(/active/);
  await expect(page.getByText('Не удалось загрузить историю пополнений. Обновите экран или попробуйте позже.', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: /Оплатить .* RUB через ЮKassa/ })).toBeVisible();
});


test('reserve Lava deep link selects card checkout while CryptoBot remains available', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page);
  await page.goto('/mini-app/payments/?provider=card');

  await expect(page.getByRole('button', { name: 'Lava Top · резерв', exact: true })).toHaveClass(/active/);
  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).not.toHaveClass(/active/);
  await expect(page.getByRole('button', { name: 'CryptoBot', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '2328', exact: true })).toHaveCount(0);
  await expect(page.getByRole('textbox', { name: /Email для чека/ })).toBeVisible();
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});

test('CryptoBot deep link selects crypto checkout while 2328 stays hidden', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page);
  await page.goto('/mini-app/payments/?provider=cryptobot');

  await expect(page.getByRole('button', { name: 'CryptoBot', exact: true })).toHaveClass(/active/);
  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).not.toHaveClass(/active/);
  await expect(page.getByRole('button', { name: '2328', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: /Оплатить .* RUB через CryptoBot/ })).toBeVisible();
});

test('Lava automatically becomes active when YooKassa is unavailable', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockApi(page);
  await page.route('**/api/v1/payments/yookassa/packages', (route) => route.fulfill({
    status: 200,
    contentType: 'application/json',
    body: JSON.stringify({ provider: 'yookassa', label: 'ЮKassa', configured: false, currencies: ['RUB'], packages: {} }),
  }));
  await page.goto('/mini-app/payments/');

  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Lava Top · резерв', exact: true })).toHaveClass(/active/);
  await expect(page.getByText('ЮKassa сейчас недоступна — включён резервный способ Lava Top.')).toBeVisible();
});
