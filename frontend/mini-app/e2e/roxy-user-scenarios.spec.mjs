import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

const models = [
  {
    id: 'nano-banana-2',
    title: 'Nano Banana 2',
    family: 'nano-banana',
    operation: 'auto',
    media_type: 'image',
    price_rox: '25.00',
    ui_schema: {
      defaults: { prompt: '', resolution: '1K' },
      fields: [
        { name: 'prompt', label: 'Промпт', control: 'textarea', required: true },
        { name: 'reference_images', label: 'Референсы', control: 'files', accept: 'image/*', max_items: 4 },
        { name: 'resolution', label: 'Качество', control: 'select', suggestions: ['1K', '2K'] },
      ],
      groups: [{ id: 'main', title: 'Настройки' }],
    },
  },
  {
    id: 'seedance-2.5',
    title: 'Seedance 2.5',
    family: 'seedance',
    operation: 'auto',
    media_type: 'video',
    price_rox: '60.00',
    ui_schema: {
      defaults: { prompt: '' },
      fields: [{ name: 'prompt', label: 'Промпт', control: 'textarea', required: true }],
      groups: [{ id: 'main', title: 'Настройки' }],
      billing_seconds: { label: 'Длительность', min: 1, max: 10, required: true },
    },
  },
  {
    id: 'roxy-music',
    title: 'ROXY Music',
    family: 'music',
    operation: 'text_to_audio',
    media_type: 'audio',
    price_rox: '100.00',
    ui_schema: {
      defaults: { prompt: '' },
      fields: [{ name: 'prompt', label: 'Промпт', control: 'textarea', required: true }],
      groups: [{ id: 'main', title: 'Настройки' }],
    },
  },
];

const families = [
  {
    id: 'nano-banana',
    title: 'Nano Banana',
    media_types: ['image'],
    variant_count: 1,
    price_from_rox: '25.00',
    variants: [{ id: 'nano-banana-2', title: 'Nano Banana 2', version: '2', media_type: 'image', operation: 'auto', price_rox: '25.00' }],
  },
  {
    id: 'seedance',
    title: 'Seedance',
    media_types: ['video'],
    variant_count: 1,
    price_from_rox: '60.00',
    variants: [{ id: 'seedance-2.5', title: 'Seedance 2.5', version: '2.5', media_type: 'video', operation: 'auto', price_rox: '60.00' }],
  },
  {
    id: 'music',
    title: 'Музыка',
    media_types: ['audio'],
    variant_count: 1,
    price_from_rox: '100.00',
    variants: [{ id: 'roxy-music', title: 'ROXY Music', version: 'Music', media_type: 'audio', operation: 'text_to_audio', price_rox: '100.00' }],
  },
];

const resultImage = 'https://cdn.roxy.local/result.png';
const savedImage = 'https://cdn.roxy.local/saved.png';
const generation = {
  id: 'gen_1',
  status: 'succeeded',
  model: models[0],
  result_url: resultImage,
  result_urls: [resultImage],
  media: [{ url: resultImage, kind: 'image' }],
  prompt: 'Портрет в неоне',
  prompt_actions_allowed: true,
  created_at: '2026-08-21T08:30:00Z',
  is_profile_visible: false,
  publication_scope: 'private',
};
const feedCard = {
  ...generation,
  id: 'feed_1',
  preview_url: resultImage,
  model: 'Nano Banana 2',
  likes_count: 12,
  shares_count: 3,
  comments_count: 2,
  liked_by_me: false,
  is_mine: true,
  publication_scope: 'feed',
  is_profile_visible: true,
  is_public_feed: true,
  surface: 'feed',
  feed_published_at: '2026-08-21T08:40:00Z',
};
const trends = [
  { id: 'trend_portrait', title: 'Неоновый портрет', description: 'Готовая идея для яркого аватара', media_type: 'image', cost_rox: '25.00', model: { title: 'Nano Banana 2' } },
  { id: 'trend_video', title: 'Короткий клип', description: 'Видео для Reels и Shorts', media_type: 'video', cost_rox: '60.00', model: { title: 'Seedance 2.5' } },
];
const promptTools = [
  { id: 'image_analysis', title: 'Описание по фото', model: 'gemini-2.5-pro', enabled: true, cost_credits: '1.00', retail_cost_credits: '1.00', cost_rub: '1.00' },
  { id: 'prompt_builder', title: 'Описание по идее', model: 'gpt-5-5', enabled: true, cost_credits: '1.00', retail_cost_credits: '1.00', cost_rub: '1.00' },
  { id: 'video_prompt', title: 'Описание по видео', model: 'gemini-2.5-pro', enabled: true, cost_credits: '30.00', retail_cost_credits: '30.00', cost_rub: '30.00' },
];
const savedReferences = [
  {
    id: 'ref_saved_1',
    kind: 'image',
    label: 'Сохранённый портрет',
    url: savedImage,
    filename: 'saved.png',
    content_type: 'image/png',
    source: 'mini_app_upload',
    created_at: '2026-08-21T08:10:00Z',
    updated_at: '2026-08-21T08:10:00Z',
    last_used_at: '2026-08-21T08:10:00Z',
  },
];

const routes = ['home', 'feed', 'catalog', 'create', 'partners', 'profile'];
const viewports = [
  { width: 320, height: 568 },
  { width: 360, height: 740 },
  { width: 390, height: 844 },
  { width: 430, height: 932 },
  { width: 768, height: 1024 },
];
const checksByRoute = {
  home: ['shell', 'create-image', 'create-video', 'create-audio', 'catalog', 'history', 'partners', 'wallet', 'profile', 'feed'],
  feed: ['shell', 'top-day', 'top', 'refresh', 'preview', 'like', 'share', 'comments', 'remix', 'create'],
  catalog: ['shell', 'image-filter', 'video-filter', 'audio-filter', 'nano-family', 'seedance-family', 'image-trend', 'video-trend', 'create-nano', 'create'],
  create: ['fresh', 'prompt', 'image-family', 'video-family', 'audio-family', 'validation', 'submit', 'fresh-after-return', 'reuse', 'saved-reference'],
  partners: ['shell', 'referral-link', 'copy-referral', 'stats', 'rewards', 'invitations', 'refresh', 'copy-profile', 'profile', 'create'],
  profile: ['shell', 'counts', 'publications', 'work-preview', 'publication-preview', 'publish', 'reuse', 'wallet', 'profile-link', 'create'],
};

const scenarios = routes.flatMap((route) =>
  viewports.flatMap((viewport) =>
    checksByRoute[route].map((check) => ({ route, viewport, check })),
  ),
);

function json(route, body, status = 200) {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

async function mockRoxy(page) {
  await page.addInitScript(() => {
    window.Telegram = {
      WebApp: {
        initData: 'query_id=e2e&hash=test',
        initDataUnsafe: { user: { id: 777, first_name: 'QA', username: 'qa_user' } },
        ready() {},
        expand() {},
        onEvent() {},
        offEvent() {},
        openLink(url) { window.__lastOpenedLink = url; },
        BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
        HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
      },
    };
  });

  await page.route('https://cdn.roxy.local/**', (route) => route.fulfill({
    status: 200,
    contentType: 'image/png',
    body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9WlVfFsAAAAASUVORK5CYII=', 'base64'),
  }));

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const method = route.request().method();

    if (path === '/api/v1/me') return json(route, { id: 'user_1', telegram_id: 777, first_name: 'QA', username: 'qa_user', balance_rox: '150.00' });
    if (path === '/api/v1/onboarding') return json(route, { enabled: false, completed: true });
    if (path === '/api/v1/onboarding/complete') return json(route, { enabled: false, completed: true });
    if (path === '/api/v1/generations/models') return json(route, { models, families });
    if (path === '/api/v1/generations/quote') return json(route, { cost_rox: '25.00', cost_rub: '25.00', balance_rox: '150.00', enough_balance: true });
    if (path === '/api/v1/generations' && method === 'POST') return json(route, { id: 'gen_new', status: 'queued', cost_rox: '25.00' });
    if (path === '/api/v1/generations') return json(route, { items: [generation], has_more: false, next_before: null });
    if (path.endsWith('/recreate')) return json(route, { model_id: 'nano-banana-2', prompt: 'Портрет в неоне', input_url: null, billing_seconds: null, parameters: { resolution: '1K', reference_images: [savedImage] } });
    if (path.includes('/remix')) return json(route, { id: 'gen_remix', status: 'queued' });
    if (path.startsWith('/api/v1/generations/')) return json(route, path.endsWith('/gen_new') ? { ...generation, id: 'gen_new', status: 'queued', result_url: null, result_urls: [], media: [] } : generation);

    if (path === '/api/v1/feed') return json(route, { items: [feedCard] });
    if (/^\/api\/v1\/profiles\/[^/]+\/feed$/.test(path)) return json(route, { author: { display_name: 'QA' }, items: [feedCard] });
    if (path.includes('/publish')) return json(route, { publication_scope: 'feed', downgraded_to_profile: false, item: feedCard });
    if (path.includes('/remove')) return json(route, { id: 'feed_1', publication_scope: 'private', is_public_feed: false, is_profile_visible: false });
    if (path.includes('/like')) return json(route, { id: 'feed_1', surface: 'feed', liked_by_me: method !== 'DELETE', likes_count: method === 'DELETE' ? 12 : 13 });
    if (path.includes('/share')) return json(route, { id: 'feed_1', shares_count: 4, link: 'https://t.me/roxy_aicreativebot?start=feed_1' });
    if (path.includes('/comments') && method === 'POST') return json(route, { id: 'comment_new', generation_id: 'feed_1', surface: 'feed', text: 'Круто', created_at: '2026-08-21T09:00:00Z', author: { display_name: 'QA' } });
    if (path.includes('/comments')) return json(route, { items: [{ id: 'comment_1', generation_id: 'feed_1', surface: 'feed', text: 'Отличная работа', created_at: '2026-08-21T08:50:00Z', author: { display_name: 'User' } }] });

    if (path === '/api/v1/trends') return json(route, { items: trends });
    if (path.includes('/api/v1/trends/') && path.endsWith('/run')) return json(route, { id: 'trend_run', status: 'queued', cost_rox: '25.00' });
    if (path === '/api/v1/prompt-tools') return json(route, { admin_free: false, items: promptTools });

    if (path === '/api/v1/references') return json(route, { items: savedReferences });
    if (path === '/api/v1/references/touch') return json(route, { touched: 1 });
    if (path.startsWith('/api/v1/references/') && method === 'DELETE') return route.fulfill({ status: 204, body: '' });
    if (path === '/api/v1/uploads/kie') return json(route, { url: savedImage, name: 'saved.png', mime_type: 'image/png', size: 68, replayed: true, reference: savedReferences[0] }, 201);

    if (path === '/api/v1/referrals/stats') return json(route, {
      referral_link: 'https://t.me/roxy_aicreativebot/app?startapp=ref_777',
      profile_link: 'https://t.me/roxy_aicreativebot/app?startapp=profile_777_ref_777',
      first_line: 2,
      second_line: 1,
      partner_balance_rub: '1200.00',
      available: '1200.00',
    });
    if (path === '/api/v1/referrals/invitations') return json(route, { items: [{ user_id: 'invite_1', first_name: 'Анна', username: 'anna', line: 1, joined_at: '2026-08-20T10:00:00Z' }] });
    if (path === '/api/v1/referrals/rewards') return json(route, { items: [{ id: 'reward_1', line: 1, status: 'completed', amount: '75.00', amount_rox: '75.00', net_amount_rox: '75.00', created_at: '2026-08-20T11:00:00Z', source_user: { first_name: 'Анна', username: 'anna' } }] });

    if (path === '/api/v1/me/transactions') return json(route, []);
    if (path === '/api/v1/payments/card/packages') return json(route, { provider: 'card', label: 'Оплата картой', configured: true, currencies: ['RUB'], packages: { starter: { credits: '100', prices: { RUB: '100' } } } });
    if (path === '/api/v1/payments/yookassa/packages') return json(route, { provider: 'yookassa', label: 'ЮKassa', configured: true, currencies: ['RUB'], packages: { starter: { credits: '100', bonus_credits: '0', total_credits: '100', prices: { RUB: '100' } } } });
    if (path === '/api/v1/payments' && route.request().method() === 'GET') return json(route, { items: [] });
    if (path === '/api/v1/payments' && route.request().method() === 'POST') return json(route, { id: 'pay_1', status: 'pending', provider: 'yookassa', label: 'ЮKassa', package_id: 'starter', amount: '100', currency: 'RUB', credits: '100', payment_url: 'https://pay.roxy.local/checkout' }, 201);

    return json(route, { items: [] });
  });
}

async function boot(page, scenario) {
  await page.setViewportSize(scenario.viewport);
  await mockRoxy(page);
  await page.goto(`/mini-app/?route=${scenario.route}`, { waitUntil: 'domcontentloaded' });
  await expect(page.getByText('ROXY').first()).toBeVisible({ timeout: 6_000 });
  const nav = page.getByRole('navigation', { name: 'Основная навигация' });
  await expect(nav).toBeVisible();
  const visibleButtons = nav.locator('button:visible');
  await expect(visibleButtons).toHaveCount(6);
  await expect(visibleButtons.locator('small')).toHaveText(['Каталог', 'Лента', 'Создать', 'ИИ ЧАТ', 'Партнёры', 'Профиль']);
  await expect(page.locator('.bottom-nav button.central small')).toHaveText('Создать');
}

function bottomButton(page, label) {
  return page.locator('.bottom-nav button:visible').filter({ hasText: label }).first();
}

async function openFeedPreview(page) {
  await page.locator('.media-tile').first().click();
  await expect(page.locator('.preview-card')).toBeVisible();
}

async function openTikTokDetails(page) {
  const surface = page.locator('.tiktok-feed-surface');
  await expect(surface).toBeVisible();
  await surface.getByRole('button', { name: 'Ещё', exact: true }).click();
  const details = page.getByRole('dialog', { name: 'Действия с работой' });
  await expect(details).toBeVisible();
  return details;
}

async function openPrivatePreview(page) {
  await page.locator('.media-tile').first().click();
  await expect(page.locator('.preview-card')).toBeVisible();
}

async function chooseFamily(page, name) {
  await page.locator('.family-card').filter({ hasText: name }).first().click();
  await expect(page.locator('.bottom-sheet')).toBeVisible();
  await page.locator('.variant-row').first().click();
}

async function runHome(page, check) {
  if (check === 'shell') {
    await expect(page.getByRole('heading', { name: 'Создавайте с ROXY', exact: true })).toBeVisible();
    await expect(page.locator('[data-catalog-feature]')).toHaveCount(7);
  } else if (check === 'create-image') {
    await page.locator('[data-catalog-feature="create-image"]').click();
    await expect(page.getByText('Новая работа')).toBeVisible();
  } else if (check === 'create-video') {
    await page.locator('[data-catalog-feature="create-video"]').click();
    await expect(page.getByText('Новая работа')).toBeVisible();
    await expect(page.getByText('Seedance').first()).toBeVisible();
  } else if (check === 'create-audio') {
    await page.locator('[data-catalog-feature="create-audio"]').click();
    await expect(page.getByText('Новая работа')).toBeVisible();
  } else if (check === 'catalog') {
    await expect(page.getByText('Готовые сценарии')).toBeVisible();
  } else if (check === 'history') {
    await page.locator('.catalog-disclosure > summary').filter({ hasText: 'Работы, сообщество и профиль' }).click();
    await page.locator('[data-catalog-feature="history"]').click();
    await expect(page.getByText('Все работы')).toBeVisible();
  } else if (check === 'partners') {
    await page.locator('.catalog-disclosure > summary').filter({ hasText: 'Работы, сообщество и профиль' }).click();
    await page.locator('[data-catalog-feature="partners"]').click();
    await expect(page.getByText('Кабинет автора')).toBeVisible();
  } else if (check === 'wallet') {
    const sourceUrl = page.url();
    await page.locator('.balance-button').click();
    await expect.poll(() => page.evaluate(() => window.__lastOpenedLink)).toBe(new URL('/login?section=payments', sourceUrl).href);
    await expect(page).toHaveURL(sourceUrl);
    // Verify the payment surface independently of the mocked native handoff.
    await page.goto('/mini-app/payments/');
    await expect(page).toHaveURL(/\/mini-app\/payments\//);
    await expect(page.getByRole('button', { name: 'Lava Top · резерв', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toHaveClass(/active/);
  } else if (check === 'profile') {
    await bottomButton(page, 'Профиль').click();
    await expect(page.getByText('QA').first()).toBeVisible();
  } else if (check === 'feed') {
    await bottomButton(page, 'Лента').click();
    await expect(page.locator('.tiktok-feed-surface')).toBeVisible();
    await expect(page.locator('.tiktok-feed-card')).toHaveCount(1);
  }
}

async function runFeed(page, check) {
  const surface = page.locator('.tiktok-feed-surface');
  if (check === 'shell') {
    await expect(surface).toBeVisible();
    await expect(surface.locator('.tiktok-feed-card')).toHaveCount(1);
    await expect(surface.getByRole('tab', { name: 'Для вас' })).toHaveAttribute('aria-selected', 'true');
    await expect(surface.getByRole('tab', { name: 'Подписки' })).toBeVisible();
  } else if (check === 'top-day') {
    const button = surface.locator('.tiktok-feed-sort').getByRole('button', { name: 'Топ дня' });
    await button.click();
    await expect(button).toHaveClass(/active/);
  } else if (check === 'top') {
    const button = surface.locator('.tiktok-feed-sort').getByRole('button', { name: 'Топ', exact: true });
    await button.click();
    await expect(button).toHaveClass(/active/);
  } else if (check === 'refresh') {
    await surface.getByRole('button', { name: 'Обновить ленту' }).click();
    await expect(surface.locator('.tiktok-feed-card')).toHaveCount(1);
  } else if (check === 'preview') {
    const details = await openTikTokDetails(page);
    await expect(details.getByText('Портрет в неоне')).toBeVisible();
    await expect(details.getByRole('button', { name: 'Открыть результат' })).toBeVisible();
  } else if (check === 'like') {
    const button = surface.getByRole('button', { name: 'Лайк' });
    await expect(button.locator('small')).toHaveText('12');
    await button.click();
    await expect(button).toHaveClass(/liked/);
    await expect(button.locator('small')).toHaveText('13');
  } else if (check === 'share') {
    const button = surface.getByRole('button', { name: 'Поделиться' });
    await expect(button.locator('small')).toHaveText('3');
    await button.click();
    await expect(button.locator('small')).toHaveText('4');
  } else if (check === 'comments') {
    await surface.getByRole('button', { name: 'Комментарии' }).click();
    const dialog = page.getByRole('dialog', { name: 'Комментарии' });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText('Отличная работа')).toBeVisible();
  } else if (check === 'remix') {
    await surface.getByRole('button', { name: 'Повторить' }).click();
    await expect(page.getByText(/Повтор запущен/)).toBeVisible();
  } else if (check === 'create') {
    await bottomButton(page, 'Создать').click();
    await expect(page.getByText('Новая работа')).toBeVisible();
    await expect(surface).toHaveCount(0);
  }
}

async function runCatalog(page, check) {
  if (check === 'shell') {
    await expect(page.getByRole('heading', { name: 'Создавайте с ROXY', exact: true })).toBeVisible();
    await expect(page.locator('[data-catalog-feature]')).toHaveCount(7);
    await expect(page.locator('[data-catalog-feature="prompt-image"]')).toHaveCount(0);
    await expect(page.locator('[data-catalog-feature="pinterest-repeat"]')).toHaveCount(0);
    await expect(page.getByText('Готовые сценарии')).toBeVisible();
    await expect(page.getByText('Полный каталог')).toBeVisible();
  } else if (check === 'image-filter') {
    await page.getByRole('button', { name: 'Фото', exact: true }).click();
    await expect(page.getByText('Nano Banana').first()).toBeVisible();
  } else if (check === 'video-filter') {
    await page.getByRole('button', { name: 'Видео', exact: true }).click();
    await expect(page.getByText('Seedance').first()).toBeVisible();
  } else if (check === 'audio-filter') {
    await page.getByRole('button', { name: 'Музыка', exact: true }).click();
    await expect(page.getByText('Музыка').first()).toBeVisible();
  } else if (check === 'nano-family') {
    await page.locator('.model-card').filter({ hasText: 'Nano Banana' }).last().click();
    await expect(page.locator('.bottom-sheet')).toBeVisible();
    await expect(page.getByText('Nano Banana 2')).toBeVisible();
  } else if (check === 'seedance-family') {
    await page.locator('.model-card').filter({ hasText: 'Seedance' }).last().click();
    await expect(page.locator('.bottom-sheet')).toBeVisible();
    await expect(page.getByText('Seedance 2.5')).toBeVisible();
  } else if (check === 'image-trend') {
    await page.locator("[data-trend-launch='true']", { hasText: 'Неоновый портрет' }).click();
    await expect(page).toHaveURL(/\/mini-app\/trend\/\?id=trend_portrait/);
    await expect(page.getByRole('button', { name: /Сгенерировать/ })).toBeVisible();
  } else if (check === 'video-trend') {
    await page.locator("[data-trend-launch='true']", { hasText: 'Короткий клип' }).click();
    await expect(page).toHaveURL(/\/mini-app\/trend\/\?id=trend_video/);
    await expect(page.getByRole('button', { name: /Сгенерировать/ })).toBeVisible();
  } else if (check === 'create-nano') {
    await page.locator('.model-card').filter({ hasText: 'Nano Banana' }).last().click();
    await page.locator('.variant-row').first().click();
    await expect(page.getByText('Новая работа')).toBeVisible();
    await expect(page.getByText('Nano Banana 2').first()).toBeVisible();
  } else if (check === 'create') {
    await bottomButton(page, 'Создать').click();
    await expect(page.getByText('Новая работа')).toBeVisible();
  }
}

async function runCreate(page, check) {
  const prompt = page.locator('textarea.control').first();
  if (check === 'fresh') {
    await expect(page.getByText('Новая работа')).toBeVisible();
    await expect(prompt).toHaveValue('');
  } else if (check === 'prompt') {
    await prompt.fill('Лис в неоновом городе');
    await expect(prompt).toHaveValue('Лис в неоновом городе');
    await expect(page.getByText('25 ROX')).toBeVisible();
  } else if (check === 'image-family') {
    await chooseFamily(page, 'Nano Banana');
    await expect(page.getByText('Nano Banana 2').first()).toBeVisible();
  } else if (check === 'video-family') {
    await page.getByRole('button', { name: 'Видео', exact: true }).click();
    await chooseFamily(page, 'Seedance');
    await expect(page.getByText('Длительность')).toBeVisible();
  } else if (check === 'audio-family') {
    await page.getByRole('button', { name: 'Музыка', exact: true }).click();
    await chooseFamily(page, 'Музыка');
    await expect(page.getByText('ROXY Music').first()).toBeVisible();
  } else if (check === 'validation') {
    await expect(page.locator('.create-summary button.primary')).toBeDisabled();
    await expect(page.getByText(/Заполните «Описание»/)).toBeVisible();
  } else if (check === 'submit') {
    await prompt.fill('Портрет для обложки');
    const submit = page.getByRole('button', { name: /Создать · 25 ROX/ });
    await expect(submit).toBeEnabled();
    await submit.click();
    await expect(page.locator('.preview-card')).toBeVisible();
    await expect(page.getByText(/ROXY можно закрыть/)).toBeVisible();
  } else if (check === 'fresh-after-return') {
    await prompt.fill('Этот текст не должен пережить новый запуск');
    await bottomButton(page, 'Каталог').click();
    await expect(page.getByText('Готовые сценарии')).toBeVisible();
    await bottomButton(page, 'Создать').click();
    await expect(page.locator('textarea.control').first()).toHaveValue('');
  } else if (check === 'reuse') {
    await page.goto('/mini-app/?route=history', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('.history-card')).toHaveCount(1);
    await page.locator('.history-card').first().click();
    await page.getByRole('button', { name: 'Использовать настройки' }).click();
    await expect(page.getByText('Использовать настройки').first()).toBeVisible();
    await expect(page.locator('textarea.control').first()).toHaveValue('Портрет в неоне');
  } else if (check === 'saved-reference') {
    await expect(page.getByText('Сохранённые референсы')).toBeVisible();
    await page.locator('.saved-reference-pick').first().click();
    await expect(page.locator('.upload-list')).toContainText('saved.png');
  }
}

async function runPartners(page, check) {
  if (check === 'shell') {
    await expect(page.getByText('Кабинет автора')).toBeVisible();
  } else if (check === 'referral-link') {
    await expect(page.getByText('https://t.me/roxy_aicreativebot/app?startapp=profile_777_ref_777')).toBeVisible();
  } else if (check === 'copy-referral') {
    await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.getByRole('button', { name: 'Скопировать обычную реферальную ссылку', exact: true }).click();
    await expect(page.getByText('Ссылка скопирована')).toBeVisible();
  } else if (check === 'stats') {
    await expect(page.getByText('2').first()).toBeVisible();
    await expect(page.getByText('1').first()).toBeVisible();
    await expect(page.getByText(/1[\s ]?200 ₽/)).toBeVisible();
  } else if (check === 'rewards') {
    await expect(page.getByText('Последние начисления')).toBeVisible();
    await expect(page.getByText('+75 ROX')).toBeVisible();
  } else if (check === 'invitations') {
    await expect(page.getByText('Новые приглашения')).toBeVisible();
    await expect(page.getByText('@anna')).toBeVisible();
  } else if (check === 'refresh') {
    await page.getByRole('button', { name: 'Обновить' }).click();
    await expect(page.getByText('Кабинет автора')).toBeVisible();
  } else if (check === 'copy-profile') {
    await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.getByRole('button', { name: 'Скопировать профиль' }).click();
    await expect(page.getByText('Ссылка скопирована')).toBeVisible();
  } else if (check === 'profile') {
    await bottomButton(page, 'Профиль').click();
    await expect(page.getByText('QA').first()).toBeVisible();
  } else if (check === 'create') {
    await bottomButton(page, 'Создать').click();
    await expect(page.getByText('Новая работа')).toBeVisible();
  }
}

async function runProfile(page, check) {
  if (check === 'shell') {
    await expect(page.getByText('QA').first()).toBeVisible();
  } else if (check === 'counts') {
    await expect(page.locator('.profile-stats')).toContainText('1');
    await expect(page.locator('.profile-stats')).toContainText('12');
  } else if (check === 'publications') {
    await page.getByRole('button', { name: 'Публикации' }).click();
    await expect(page.locator('.media-tile')).toHaveCount(1);
  } else if (check === 'work-preview') {
    await openPrivatePreview(page);
    await expect(page.getByRole('button', { name: 'Использовать настройки' })).toBeVisible();
  } else if (check === 'publication-preview') {
    await page.getByRole('button', { name: 'Публикации' }).click();
    await openFeedPreview(page);
    await expect(page.getByRole('button', { name: /Лайк/ })).toBeVisible();
  } else if (check === 'publish') {
    await openPrivatePreview(page);
    await page.getByRole('button', { name: 'В ленту + профиль' }).click();
    await expect(page.getByText('Работа опубликована в ленте и профиле')).toBeVisible();
  } else if (check === 'reuse') {
    await openPrivatePreview(page);
    await page.getByRole('button', { name: 'Использовать настройки' }).click();
    await expect(page.getByText('Использовать настройки').first()).toBeVisible();
    await expect(page.locator('textarea.control').first()).toHaveValue('Портрет в неоне');
  } else if (check === 'wallet') {
    const sourceUrl = page.url();
    await page.locator('.balance-button').click();
    await expect.poll(() => page.evaluate(() => window.__lastOpenedLink)).toBe(new URL('/login?section=payments', sourceUrl).href);
    await expect(page).toHaveURL(sourceUrl);
    // Verify the payment surface independently of the mocked native handoff.
    await page.goto('/mini-app/payments/');
    await expect(page).toHaveURL(/\/mini-app\/payments\//);
    await expect(page.getByRole('button', { name: 'Lava Top · резерв', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'ЮKassa', exact: true })).toHaveClass(/active/);
  } else if (check === 'profile-link') {
    await bottomButton(page, 'Партнёры').click();
    await expect(page.getByRole('button', { name: 'Скопировать профиль' })).toBeVisible();
  } else if (check === 'create') {
    await bottomButton(page, 'Создать').click();
    await expect(page.getByText('Новая работа')).toBeVisible();
  }
}

const routeRunners = {
  home: runHome,
  feed: runFeed,
  catalog: runCatalog,
  create: runCreate,
  partners: runPartners,
  profile: runProfile,
};

test.describe('ROXY Mini App — 300 isolated user scenarios', () => {
  test.describe.configure({ mode: 'parallel' });

  test('scenario matrix is exactly 300 cases', async () => {
    expect(routes).toHaveLength(6);
    expect(viewports).toHaveLength(5);
    for (const route of routes) expect(checksByRoute[route]).toHaveLength(10);
    expect(scenarios).toHaveLength(300);
  });

  for (const [index, scenario] of scenarios.entries()) {
    test(`${String(index + 1).padStart(3, '0')} ${scenario.route}/${scenario.check} @ ${scenario.viewport.width}x${scenario.viewport.height}`, async ({ page }) => {
      await boot(page, scenario);
      await routeRunners[scenario.route](page, scenario.check);
    });
  }
});

test('feed shows a thumbnail after a temporary error and keeps the original for details', async ({ page }) => {
  await mockRoxy(page);
  await page.route('**/api/v1/feed?*', (route) => json(route, {
    items: [{ ...feedCard, preview_url: '/uploads/feed/thumbs/sample.jpg' }],
  }));
  let requests = 0;
  await page.route('**/uploads/feed/thumbs/sample.jpg*', (route) => {
    requests += 1;
    if (requests <= 2) return route.fulfill({ status: 503, body: '' });
    return route.fulfill({ status: 200, contentType: 'image/png', body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9WlVfFsAAAAASUVORK5CYII=', 'base64') });
  });
  await page.goto('/mini-app/?route=feed', { waitUntil: 'domcontentloaded' });
  const card = page.locator('.tiktok-feed-card').first();
  await expect(card).toBeVisible();
  const image = card.locator('.tiktok-feed-main-image');
  await expect(image).toHaveAttribute('src', /\/uploads\/feed\/thumbs\/sample.jpg/);
  await expect.poll(() => image.evaluate((node) => node.naturalWidth)).toBeGreaterThan(0);
  expect(requests).toBeGreaterThan(2);
});

test('feed shows a video poster and defers distant video downloads', async ({ page }) => {
  await mockRoxy(page);
  const videos = [0, 1, 2].map((index) => ({
    ...feedCard,
    id: `video_${index}`,
    result_url: `https://cdn.roxy.local/clip-${index}.mp4`,
    preview_url: 'https://cdn.roxy.local/poster.jpg',
    media: [{ url: `https://cdn.roxy.local/clip-${index}.mp4`, kind: 'video' }],
  }));
  await page.route('**/api/v1/feed?*', (route) => json(route, { items: videos }));
  await page.goto('/mini-app/?route=feed', { waitUntil: 'domcontentloaded' });
  const cards = page.locator('.tiktok-feed-card');
  await expect(cards).toHaveCount(3);
  await expect(cards.nth(0).locator('video')).toHaveAttribute('poster', 'https://cdn.roxy.local/poster.jpg');
  await expect(cards.nth(0).locator('video')).toHaveAttribute('src', /clip-0\.mp4/);
  await expect(cards.nth(2).locator('video')).not.toHaveAttribute('src');
});

test('feed explains a permanently missing image and offers recovery', async ({ page }) => {
  await mockRoxy(page);
  await page.route('**/api/v1/feed?*', (route) => json(route, {
    items: [{ ...feedCard, preview_url: '/uploads/feed/thumbs/missing.jpg', result_url: '/uploads/feed/missing.png' }],
  }));
  await page.route('**/uploads/feed/thumbs/missing.jpg*', (route) => route.fulfill({ status: 404 }));
  await page.route('**/uploads/feed/missing.png*', (route) => route.fulfill({ status: 404 }));
  await page.goto('/mini-app/?route=feed', { waitUntil: 'domcontentloaded' });
  const card = page.locator('.tiktok-feed-card').first();
  await expect(card.getByText('Не удалось загрузить работу')).toBeVisible({ timeout: 10000 });
  const mediaError = card.locator('.tiktok-feed-media-error');
  await expect(mediaError.getByRole('button', { name: 'Повторить' })).toBeVisible();
  await expect(mediaError.getByRole('button', { name: 'Открыть файл' })).toBeVisible();
});

test('feed actually plays the active video and resumes after scrolling', async ({ page }) => {
  await mockRoxy(page);
  const video = readFileSync(new URL('./fixtures/feed-playback.webm', import.meta.url));
  const cards = [0, 1].map((index) => ({
    ...feedCard,
    id: `playable_video_${index}`,
    result_url: `/uploads/feed/clip-${index}.webm`,
    preview_url: null,
    media: [{ url: `/uploads/feed/clip-${index}.webm`, kind: 'video' }],
  }));
  await page.route('**/api/v1/feed?*', (route) => json(route, { items: cards }));
  await page.route('**/uploads/feed/clip-*.webm', (route) => route.fulfill({
    status: 200, contentType: 'video/webm', body: video,
  }));
  await page.goto('/mini-app/?route=feed', { waitUntil: 'domcontentloaded' });
  const slides = page.locator('.tiktok-feed-card');
  await expect(slides).toHaveCount(2);
  await expect.poll(() => slides.nth(0).locator('video').evaluate((node) => node.currentTime)).toBeGreaterThan(0);
  await slides.nth(1).scrollIntoViewIfNeeded();
  await expect.poll(() => slides.nth(1).locator('video').evaluate((node) => node.currentTime)).toBeGreaterThan(0);
});


test('ИИ ЧАТ moves all assistants out of catalog and preserves standalone navigation', async ({ page }) => {
  await boot(page, { route: 'catalog', viewport: { width: 320, height: 740 } });
  await expect(page.locator('#roxy-catalog-feature-hub')).toBeVisible();
  await expect(page.locator('[data-catalog-feature="pinterest-repeat"]')).toHaveCount(0);
  const nav = page.locator('.bottom-nav');
  await nav.getByRole('button', { name: 'ИИ ЧАТ', exact: true }).click();
  await expect(page).toHaveURL(/route=ai-chat/);
  await expect(nav.getByRole('button', { name: 'ИИ ЧАТ', exact: true })).toHaveAttribute('aria-current', 'page');
  const screen = page.locator('.ai-chat-screen');
  await expect(screen.getByRole('heading', { name: 'ИИ ЧАТ', exact: true })).toBeVisible();
  await expect(screen.locator('[data-catalog-feature] strong')).toHaveText(['PINTEREST AI', 'Описание по фото', 'Описание по видео', 'Сценарий для видео', 'Пакетная обработка']);
  await expect(screen.getByText('Повтори любое фото с Pinterest — с твоей внешностью')).toBeVisible();
  await expect(page.locator('#roxy-catalog-feature-hub')).toHaveCount(0);
  // The approved six-route side carousel intentionally overflows at 320px.
  // Validate every real destination after revealing it, rather than requiring
  // all six to be simultaneously visible with an enlarged fixed middle button.
  await expect(nav.getByRole('button')).toHaveCount(6);
  const create = nav.getByRole('button', { name: 'Создать', exact: true });
  const initialCreate = await create.boundingBox();
  expect(initialCreate).not.toBeNull();
  for (const button of await nav.getByRole('button').all()) {
    await button.scrollIntoViewIfNeeded();
    await expect.poll(() => button.evaluate(node => {
      const rect = node.getBoundingClientRect();
      const frame = (node.closest('.roxy-nav-track') || node.closest('nav')).getBoundingClientRect();
      const label = node.querySelector('small');
      return rect.width >= 44 && rect.height >= 44 && rect.left >= 0 && rect.right <= innerWidth + 1
        && rect.left >= frame.left - 1 && rect.right <= frame.right + 1
        && getComputedStyle(label).whiteSpace === 'nowrap'
        && parseFloat(getComputedStyle(label).fontSize) >= 11
        && label.scrollWidth <= label.clientWidth + 1
        && node.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
    })).toBe(true);
    await button.click({ trial: true });
    expect(await create.boundingBox()).toEqual(initialCreate);
  }
  await expect(page).toHaveURL(/route=ai-chat/);
  await page.reload();
  await expect(screen.getByText('PINTEREST AI', { exact: true })).toBeVisible();
  await screen.locator('[data-catalog-feature="pinterest-repeat"]').click();
  await expect(page).toHaveURL(/\/mini-app\/pinterest-repeat\//);
  await page.goBack();
  await expect(page).toHaveURL(/route=ai-chat/);
  await expect(screen.getByText('PINTEREST AI', { exact: true })).toBeVisible();
  await nav.getByRole('button', { name: 'Каталог', exact: true }).click();
  await expect(page.locator('#roxy-catalog-feature-hub')).toBeVisible();
  await expect(screen).toHaveCount(0);
});
