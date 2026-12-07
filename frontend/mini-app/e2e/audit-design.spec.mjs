import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

const model = {
  id: 'nano-banana-2', title: 'Nano Banana 2', family: 'nano_banana',
  media_type: 'image', operation: 'generate_or_edit', price_rox: '15.00',
  ui_schema: {
    groups: [{ id: 'prompt', title: 'Описание' }],
    fields: [{ name: 'prompt', label: 'Промпт', control: 'textarea', group: 'prompt', required: true }],
    defaults: {},
  },
};

const trendFixtures = [
  { id: 'winter-photo', title: 'Зимний портрет', media_type: 'image', cost_rox: '23.00',
    preview_url: '/site-assets/roxy-reference-hero.webp' },
  { id: 'winter-motion', title: 'Зимнее движение', media_type: 'video', cost_rox: '58.00',
    preview_url: '/mini-app/fixtures/winter-trend.mp4', preview_thumbnail_url: '/site-assets/roxy-hero-cutout.webp' },
].map((item) => ({
  ...item, description: 'Пример тренда', model: { id: model.id, title: model.title, family: model.family },
  reference_requirements: { kind: 'none', min: 0, max: 0 }, prompt_hidden: true, prompt_actions_allowed: false,
}));

async function mockDesign(page, { trends = false, balance = '150.00', telegramChatConnected = false } = {}) {
  if (trends) {
    await page.route('**/mini-app/fixtures/winter-trend.mp4', (route) => route.fulfill({
      path: fileURLToPath(new URL('../../../tests/fixtures/trend-preview-portrait.mp4', import.meta.url)),
      contentType: 'video/mp4',
    }));
  }
  await page.addInitScript((telegramChatConnected) => {
    window.Telegram = { WebApp: {
      initData: 'query_id=audit-design&hash=test',
      initDataUnsafe: { user: { id: 777, first_name: 'QA', username: 'qa_user', allows_write_to_pm: telegramChatConnected } },
      ready() {}, expand() {}, close() {}, onEvent() {}, offEvent() {}, openLink() {},
      BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
      HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
    } };
  }, telegramChatConnected);
  await page.route('**/telegram-web-app.js*', (route) => route.fulfill({ contentType: 'application/javascript', body: '' }));
  await page.route('**/api/v1/**', async (route) => {
    if (!['GET', 'HEAD', 'OPTIONS'].includes(route.request().method())) return route.abort();
    const path = new URL(route.request().url()).pathname;
    const json = (body) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/api/v1/me') return json({ id: 'user_1', telegram_id: 777, first_name: 'QA', username: 'qa_user', balance_rox: balance });
    if (path === '/api/v1/trends') return json({ items: trends ? trendFixtures : [] });
    if (path === '/api/v1/onboarding') return json({ enabled: false, completed: true });
    if (path === '/api/v1/generations/models') return json({ models: [model], families: [{
      id: 'nano_banana', family: 'nano_banana', title: 'Nano Banana', media_types: ['image'],
      variant_count: 1, price_from_rox: '15.00',
      variants: [{ id: model.id, title: model.title, version: '2', media_type: 'image', operation: 'auto', price_rox: '15.00' }],
    }] });
    if (path === '/api/v1/generations') return json({ items: [], has_more: false, next_before: null });
    if (path === '/api/v1/discovery/home') return json({ slides: [] });
    if (path === '/api/v1/promocodes/active') return json({ active: false, code: null });
    if (path === '/api/v1/me/overview') return json({ notifications: {}, support: {}, social: {}, partner: {}, payments: {} });
    if (path === '/api/v1/referrals/stats') return json({ referral_link: 'https://t.me/roxy?start=ref_777', first_line: 2, second_line: 1, partner_balance_rub: '1200' });
    return json({ items: [] });
  });
}

async function openDesign(page, route) {
  await page.goto(`/mini-app/?route=${route}`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.roxy-app')).toBeVisible();
}

test('winter carousel opens on the author artwork and each promo opens its destination', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await mockDesign(page, { telegramChatConnected: true });
  await openDesign(page, 'home');
  const promo = page.locator('.promo-carousel');
  const authors = promo.getByRole('button', { name: 'Промо для авторов' });
  await expect(authors.locator('img')).toHaveAttribute('src', 'promo/roxy-promo-2.webp');
  await expect(promo.getByRole('tab', { name: 'Слайд 2' })).toHaveAttribute('aria-selected', 'true');
  await authors.click();
  await expect(page).toHaveURL(/[?&]route=create(?:&|$)/);

  await openDesign(page, 'home');
  await promo.getByRole('button', { name: 'Предыдущий слайд' }).click();
  const partners = promo.getByRole('button', { name: 'Партнёрские выплаты' });
  await expect(partners.locator('img')).toHaveAttribute('src', 'promo/roxy-promo-1.webp');
  await partners.click();
  await expect(page).toHaveURL(/[?&]route=partners(?:&|$)/);
});

test('creation shows its own instructions instead of CSS-generated generic copy', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockDesign(page);
  await openDesign(page, 'create');
  const head = page.locator('.create-screen .screen-head');
  await expect(head.locator('p')).toHaveText('Опишите идею, добавьте примеры и выберите подходящий формат.');
  await expect(head.locator('p')).toBeVisible();
  expect(await head.evaluate((node) => getComputedStyle(node, '::after').content)).not.toContain('Выберите действие');
});

async function expectCenteredCreate(nav) {
  const center = async () => nav.evaluate(node => {
    const bounds = node.getBoundingClientRect();
    const create = node.querySelector('[data-roxy-customer-route="create"]');
    const icon = create.querySelector('span').getBoundingClientRect();
    const button = create.getBoundingClientRect();
    const mid = bounds.left + bounds.width / 2;
    return { buttonOffset: Math.abs(button.left + button.width / 2 - mid),
      iconOffset: Math.abs(icon.left + icon.width / 2 - mid), x: button.x, width: button.width };
  });
  const original = await center();
  expect(original.buttonOffset).toBeLessThanOrEqual(1);
  expect(original.iconOffset).toBeLessThanOrEqual(1);
  await expect(nav.getByRole('button')).toHaveCount(6);
  for (const button of await nav.getByRole('button').all()) {
    // Overflow is intentional only in the side tracks. Prove each destination
    // becomes fully visible, stays >=44px and is actually clickable.
    await button.scrollIntoViewIfNeeded();
    await expect.poll(() => button.evaluate(control => {
      const rect = control.getBoundingClientRect();
      const frame = control.closest('.roxy-nav-track')?.getBoundingClientRect()
        || control.closest('nav').getBoundingClientRect();
      const label = control.querySelector('small');
      return rect.width >= 43.99 && rect.height >= 43.99
        && rect.left >= frame.left - 1 && rect.right <= frame.right + 1
        && label.scrollWidth <= label.clientWidth + 1
        && control.contains(document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2));
    })).toBe(true);
    expect(await center()).toEqual(original);
  }
}

test('mobile side carousel scrolls without moving Create or selecting a route', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await mockDesign(page);
  await openDesign(page, 'home');
  const nav = page.getByRole('navigation', { name: 'Основная навигация' });
  const create = nav.getByRole('button', { name: 'Создать' });
  const right = nav.locator('[data-roxy-nav-side="right"]');
  const before = await create.boundingBox();
  const url = page.url();
  expect(await right.evaluate(node => node.scrollWidth - node.clientWidth)).toBeGreaterThan(0);
  await right.evaluate(node => { node.scrollLeft = node.scrollWidth; });
  await expect.poll(() => right.evaluate(node => node.scrollLeft)).toBeGreaterThan(0);
  expect(await create.boundingBox()).toEqual(before);
  expect(page.url()).toBe(url);
  await nav.getByRole('button', { name: 'Профиль' }).click();
  await expect(page).toHaveURL(/[?&]route=profile(?:&|$)/);
  await create.click();
  await expect(page).toHaveURL(/[?&]route=create(?:&|$)/);
});

for (const width of [320, 360, 390]) {
  test(`model names, prices and navigation remain legible at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await mockDesign(page);
    await openDesign(page, 'create');
    const title = page.locator('.family-card strong').filter({ hasText: 'Nano Banana' }).first();
    await expect(title).toBeVisible();
    const titleSize = await title.evaluate((node) => ({ scroll: node.scrollWidth, client: node.clientWidth }));
    expect(titleSize.scroll).toBeLessThanOrEqual(titleSize.client + 1);
    const price = page.locator('.family-card .price-pill').first();
    expect(await price.evaluate((node) => parseFloat(getComputedStyle(node).fontSize))).toBeGreaterThanOrEqual(11);
    await expectCenteredCreate(page.locator('.bottom-nav'));
    const labels = page.locator('.bottom-nav button small');
    await expect(labels).toHaveCount(6);
    for (const label of await labels.all()) {
      await expect(label).toBeVisible();
      expect(await label.evaluate((node) => parseFloat(getComputedStyle(node).fontSize))).toBeGreaterThanOrEqual(11);
    }
  });
}

test('secondary catalog services can be expanded with the keyboard and opened', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockDesign(page);
  await openDesign(page, 'home');
  const services = page.locator('#roxy-backend-parity-features');
  const group = services.locator('details').filter({ has: page.locator('.roxy-service-card', { hasText: 'Поддержка' }) });
  await expect(group).toHaveCount(1);
  const support = group.locator('.roxy-service-card', { hasText: 'Поддержка' });
  await expect(support).toBeHidden();
  await group.locator('summary').focus();
  await page.keyboard.press('Enter');
  await expect(support).toBeVisible();
  await support.click();
  await expect(page).toHaveURL(/\/mini-app\/support\//);
});

test('catalog tool cards use the desktop width instead of one long column', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 });
  await mockDesign(page);
  await openDesign(page, 'home');
  const cards = page.locator('#roxy-catalog-feature-hub .catalog-feature-grid').first().locator('.catalog-feature-card');
  await expect(cards).toHaveCount(3);
  // Lazy sections above the grid can move every card between protocol calls.
  // Read relative geometry in one browser task so all three boxes share a frame.
  const geometry = await cards.evaluateAll((nodes) => ({
    viewportWidth: window.innerWidth,
    desktop: window.matchMedia('(min-width: 1024px)').matches,
    columns: getComputedStyle(nodes[0].parentElement).gridTemplateColumns.split(/\s+/),
    boxes: nodes.map((node) => {
      const box = node.getBoundingClientRect();
      return { x: box.x, y: box.y, width: box.width, height: box.height };
    }),
  }));
  expect(geometry.viewportWidth).toBe(1280);
  expect(geometry.desktop).toBe(true);
  expect(geometry.columns).toHaveLength(3);
  expect(geometry.boxes).toHaveLength(3);
  for (const [index, box] of geometry.boxes.entries()) {
    expect(box.width).toBeGreaterThan(0);
    expect(box.height).toBeGreaterThan(0);
    expect(Math.abs(box.y - geometry.boxes[0].y)).toBeLessThanOrEqual(1);
    if (index > 0) expect(box.x).toBeGreaterThan(geometry.boxes[index - 1].x + geometry.boxes[index - 1].width);
  }
});

test('history uses public action names and no internal implementation copy', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockDesign(page);
  await openDesign(page, 'history');
  const panel = page.locator('[data-customer-parity-panel]');
  await expect(panel.getByRole('heading', { name: 'Управление работами' })).toBeVisible();
  await expect(panel).not.toContainText(/backend|\bedit\b|\banimate\b|\brepeat\b/i);
  await expect(panel.getByRole('button', { name: /Действия с работами/ })).toBeVisible();
});

test('partner transfer fields keep the product form styling and editable focus', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockDesign(page);
  await openDesign(page, 'partners');
  const transfer = page.locator('[data-partner-rox-transfer]');
  const recipient = transfer.getByLabel('ID пользователя', { exact: true });
  await expect(recipient).toBeVisible();
  const style = await recipient.evaluate((node) => ({ height: node.getBoundingClientRect().height, radius: parseFloat(getComputedStyle(node).borderRadius) }));
  expect(style.height).toBeGreaterThanOrEqual(44);
  expect(style.radius).toBeGreaterThanOrEqual(10);
  await recipient.fill('123456789');
  await expect(recipient).toHaveValue('123456789');
  await expect(recipient).toBeFocused();
  await expect(transfer.getByRole('button', { name: 'Перевести ROX', exact: true })).toBeDisabled();
});


for (const viewport of [{ width: 390, height: 844 }, { width: 1440, height: 900 }]) {
  test(`winter menu retains six routes at ${viewport.width}px`, async ({ page, browserName }, testInfo) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await mockDesign(page);
    await openDesign(page, 'home');
    const nav = page.locator('.bottom-nav');
    await expect(nav.locator('button')).toHaveCount(6);
    await expectCenteredCreate(nav);
    for (const [destination, route, selector] of [
      ['catalog', 'home', '#roxy-catalog-feature-hub'],
      ['create', 'create', '.create-screen'],
      ['ai-chat', 'ai-chat', '.ai-chat-screen'],
      ['partners', 'partners', '[data-partner-rox-transfer]'],
      ['profile', 'profile', '.profile-screen'],
      ['feed', 'feed', '.tiktok-feed-surface'],
    ]) {
      const button = nav.locator(`[data-roxy-customer-route="${destination}"]`);
      await expect(button).toBeVisible();
      await button.click();
      await expect(page).toHaveURL(new RegExp(`[?&]route=${route}(?:&|$)`));
      await expect(button).toHaveAttribute('aria-current', 'page');
      await expect(page.locator(selector).first()).toBeVisible();
      const bounds = await nav.evaluate((node) => {
        const rect = node.getBoundingClientRect();
        return { left: rect.left, right: rect.right, width: innerWidth };
      });
      expect(bounds.left).toBeGreaterThanOrEqual(-1);
      expect(bounds.right).toBeLessThanOrEqual(bounds.width + 1);
      if (browserName === 'chromium') {
        await testInfo.attach(`winter-${viewport.width}-${destination}`, {
          body: await page.screenshot({ animations: 'disabled' }),
          contentType: 'image/png',
        });
      }
    }
  });
}

for (const viewport of [{ width: 390, height: 844 }, { width: 1440, height: 900 }]) {
  test(`winter decorations frame media and leave controls tappable at ${viewport.width}px`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await mockDesign(page, { trends: true, balance: '25.00', telegramChatConnected: true });
    await openDesign(page, 'home');

    const card = page.locator('#roxy-home-live-trends .live-trend-card');
    const photo = card.filter({ hasText: 'Зимний портрет' });
    const video = card.filter({ hasText: 'Зимнее движение' });
    const header = page.locator('.topbar');
    const nav = page.getByRole('navigation', { name: 'Основная навигация' });
    const labels = ['Каталог', 'Лента', 'Создать', 'ИИ ЧАТ', 'Партнёры', 'Профиль'];
    await expect(nav.getByRole('button')).toHaveText(labels);
    await expect(photo).toContainText('23');
    await expect(video).toContainText('58');
    const photoMedia = photo.locator('img');
    await expect.poll(() => photoMedia.evaluate(node => node.naturalWidth)).toBeGreaterThan(0);
    const promoArt = page.locator('.promo-carousel-slide img');
    await expect.poll(() => promoArt.evaluate(node => node.naturalWidth)).toBeGreaterThan(0);
    await expect(promoArt).toHaveAttribute('src', 'promo/roxy-promo-2.webp');
    await photoMedia.evaluate(image => image.decode());
    await promoArt.evaluate(image => image.decode());
    await captureWinterView('winter-catalog-top');
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await expect(page.locator('.winter-motion-fir video')).toHaveAttribute('src', /\/winter-media\/fir\.mp4\?/);

    // Keep sticky chrome, the first card and its price in the same captured frame.
    await photo.evaluate((node) => {
      const headerBottom = document.querySelector('.topbar').getBoundingClientRect().bottom;
      window.scrollBy(0, node.getBoundingClientRect().top - headerBottom - 50);
    });

    const points = await nav.evaluate((node) => {
      const bounds = node.getBoundingClientRect();
      return {
        withinViewport: bounds.left >= 0 && bounds.right <= innerWidth && bounds.bottom <= innerHeight,
        noPageOverflow: Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) <= document.documentElement.clientWidth,
        sideTracks: node.querySelectorAll('.roxy-nav-track').length,
      };
    });
    expect(points).toEqual({ withinViewport: true, noPageOverflow: true, sideTracks: 2 });
    await expectCenteredCreate(nav);
    await header.getByRole('button', { name: 'ROXY — главная' }).click({ trial: true });
    await header.locator('#balance').click({ trial: true });

    const frame = await photoMedia.evaluate((media) => {
      const card = media.closest('article');
      const outer = card.getBoundingClientRect();
      const inner = media.getBoundingClientRect();
      return {
        top: inner.top - outer.top, bottom: outer.bottom - inner.bottom,
        left: inner.left - outer.left, right: outer.right - inner.right,
      };
    });
    for (const inset of Object.values(frame)) expect(inset).toBeGreaterThanOrEqual(4);
    await photo.getByRole('button').click({ trial: true });

    // The approved artwork must actually be loaded by its rendered layer, not
    // merely present in the repository or replaced by a gradient.
    const create = nav.getByRole('button', { name: 'Создать' });
    await expect(create).toHaveAttribute('data-winter-art', 'ready');
    await expect.poll(() => create.locator('.winter-gold-create-art').evaluate(image => image.naturalWidth)).toBeGreaterThan(0);
    // The new photographic reference replaces the compact frost direction, without restoring duplicate header bars.
    const chrome = await page.evaluate(() => {
      const header = document.querySelector('.winter-topbar');
      const nav = document.querySelector('.roxy-nav-carousel');
      return {
        oldHeader: !!header.querySelector('.winter-header-fir, .winter-motion-fir'),
        header: getComputedStyle(header).backgroundImage,
        headerArt: getComputedStyle(header, '::before').backgroundImage,
        dock: getComputedStyle(nav).backgroundImage,
        dockTop: getComputedStyle(nav, '::before').backgroundImage,
        near: getComputedStyle(document.body, '::after').backgroundImage,
        far: getComputedStyle(document.body, '::before').backgroundImage,
      };
    });
    expect(chrome.oldHeader).toBe(false);
    for (const layer of [chrome.header, chrome.headerArt, chrome.dock, chrome.dockTop, chrome.near, chrome.far]) {
      expect(layer).not.toMatch(/winter-(gold|approved)-(fir|garland|nav|snow-field)/);
    }
    expect(chrome.near).not.toBe(chrome.far);
    const approvedArt = [
      [page.locator('.roxy-app'), '::before', viewport.width < 700 ? 'winter-night-portrait' : 'winter-night-landscape'],
      [page.locator('body'), '::before', 'winter-premium-snow-far'],
      [page.locator('body'), '::after', 'winter-reference-snow'],
      [header, '::before', 'winter-header-garland'],
      [header.locator('.roxy-mark'), null, 'winter-reference-logo'],
      [nav, '::before', 'winter-reference-dock'],
      [photo, '::before', 'winter-trend-frost', 'borderImageSource'],
      [photo, '::after', 'winter-trend-sprig'],
      [page.locator('.promo-carousel'), '::after', 'winter-reference-hero'],
      [page.locator('#roxy-home-live-trends .section-title h2'), '::after', 'winter-premium-crystal'],
    ];
    for (const [layer, pseudo, name, property = 'backgroundImage'] of approvedArt) {
      const loaded = await layer.evaluate(async (node, { pseudo, name, property }) => {
        const art = getComputedStyle(node, pseudo)[property];
        const urls = Array.from(art.matchAll(/url\((?:"([^"]+)"|'([^']+)'|([^)]*))\)/g),
          match => match[1] || match[2] || match[3]);
        const url = urls.find(candidate => candidate.includes(name));
        if (!url) return false;
        const image = new Image();
        image.src = url;
        try { await image.decode(); } catch { return false; }
        return image.naturalWidth > 0 && image.naturalHeight > 0;
      }, { pseudo, name, property });
      expect(loaded, 'approved artwork must decode: ' + name).toBe(true);
    }

    const headerLights = header.locator('.winter-header-lights');
    const lightPhases = await headerLights.evaluate(node =>
      ['::before', '::after'].map(pseudo => {
        const { animationDuration, animationDelay } = getComputedStyle(node, pseudo);
        return { animationDuration, animationDelay };
      })
    );
    expect(lightPhases[0].animationDuration).not.toBe(lightPhases[1].animationDuration);
    expect(lightPhases[0].animationDelay).not.toBe(lightPhases[1].animationDelay);
    const layers = [
      [page.locator('body'), '::before'],
      [page.locator('body'), '::after'],
      [headerLights, '::before'],
      [headerLights, '::after'],
      [nav, '::before'],
      [photo, '::before'],
      [page.locator('.promo-carousel'), '::after'],
    ];
    const layerStyle = (node, pseudo) => {
      const style = getComputedStyle(node, pseudo);
      return { animation: style.animationName, pointerEvents: style.pointerEvents };
    };
    expect(await photo.evaluate(layerStyle, '::after')).toEqual({ animation: 'none', pointerEvents: 'none' });
    for (const [layer, pseudo] of layers) {
      const style = await layer.evaluate(layerStyle, pseudo);
      expect(style.pointerEvents).toBe('none');
      expect(style.animation).not.toBe('none');
    }
    await page.emulateMedia({ reducedMotion: 'reduce' });
    for (const [layer, pseudo] of layers) {
      await expect.poll(() => layer.evaluate(layerStyle, pseudo)).toEqual({ animation: 'none', pointerEvents: 'none' });
    }

    await expect(page.locator('.winter-motion video')).toHaveCount(0);

    await captureWinterView('winter-catalog-trends');

    async function captureWinterView(name) {
      const screenshot = testInfo.outputPath(`${name}-${viewport.width}.png`);
      await page.screenshot({ path: screenshot, animations: 'disabled', scale: 'css' });
      await testInfo.attach(name, { path: screenshot, contentType: 'image/png' });
    }

    const videoMedia = video.locator('video.winter-trend-media');
    await videoMedia.scrollIntoViewIfNeeded();
    await expect(videoMedia).toHaveAttribute('src', '/mini-app/fixtures/winter-trend.mp4');
    await expect(videoMedia).toHaveAttribute('poster', '/site-assets/roxy-hero-cutout.webp');
    await expect(videoMedia).toHaveJSProperty('playsInline', true);
    await video.getByRole('button').click({ trial: true });
  });
}


for (const viewport of [{ width: 320, height: 740 }, { width: 390, height: 844 }, { width: 414, height: 896 }, { width: 1440, height: 900 }]) {
  test(`winter header uses the single photographic top strip and clear controls at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await mockDesign(page, { balance: '123456789.00' });
    await openDesign(page, 'home');
    const header = page.locator('.winter-topbar');
    await expect(header.locator('.winter-header-fir')).toHaveCount(0);
    expect(await header.evaluate(node => {
      const brand = node.querySelector('.brand').getBoundingClientRect();
      const balance = node.querySelector('#balance').getBoundingClientRect();
      const bounds = node.getBoundingClientRect();
      const topArt = getComputedStyle(node, '::before');
      const lower = getComputedStyle(node, '::after');
      return {
        separate: brand.right <= balance.left + 1,
        contained: brand.left >= bounds.left - 1 && balance.right <= bounds.right + 1,
        upperFrost: topArt.backgroundImage.includes('winter-header-garland') && topArt.pointerEvents === 'none',
        noLowerGarland: !lower.backgroundImage.includes('garland') && lower.pointerEvents === 'none',
      };
    })).toEqual({ separate: true, contained: true, upperFrost: true, noLowerGarland: true });
    await header.getByRole('button', { name: 'ROXY — главная' }).click({ trial: true });
    await header.locator('#balance').click({ trial: true });
  });
}

// Verify MP4 delivery and fallback rather than pretending source clips are 4K.
test('winter video layers load independently and never block navigation', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  await page.route('**/winter-media/*.mp4*', route => route.abort());
  await mockDesign(page, { trends: true });
  await openDesign(page, 'home');
  const nav = page.getByRole('navigation', { name: 'Основная навигация' });
  const create = nav.getByRole('button', { name: 'Создать' });
  await expect(create.locator('video')).toHaveAttribute('src', /winter-media\/crystal\.mp4/);
  await expect(create.locator('video')).toHaveJSProperty('muted', true);
  await expect(create.locator('video')).toHaveJSProperty('loop', true);
  await expect(create.locator('video')).toHaveJSProperty('playsInline', true);
  await expect(create).toHaveAttribute('data-winter-art', 'ready');
  await create.click();
  await expect(page).toHaveURL(/[?&]route=create(?:&|$)/);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(page.locator('.winter-motion video')).toHaveCount(0);
  await expect(create.locator('.winter-motion')).toHaveAttribute('data-playing', 'false');
});


// A portrait decorative clip must never replace the approved horizontal CTA.
// Drive media events deterministically even in browsers without H.264 playback.
for (const viewport of [{ width: 320, height: 740 }, { width: 390, height: 844 }, { width: 430, height: 932 }, { width: 1440, height: 900 }]) {
  test(`winter Create retains violet crystal and stable geometry at ${viewport.width}px`, async ({ page, browserName }, testInfo) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await page.route('**/winter-media/*.mp4*', route => route.abort());
    await mockDesign(page);
    await openDesign(page, 'home');
    const nav = page.getByRole('navigation', { name: 'Основная навигация' });
    const create = nav.getByRole('button', { name: 'Создать' });
    const art = create.locator('.winter-gold-create-art');
    const clip = create.locator('.winter-motion-crystal');
    const clipVideo = clip.locator('video');
    await expect(create).toHaveAttribute('data-winter-art', 'ready');
    await expect.poll(() => art.evaluate(node => node.naturalWidth)).toBeGreaterThan(0);
    await expect(clipVideo).toHaveAttribute('src', /\/winter-media\/crystal\.mp4\?/);
    // Native WebKit media can bypass request interception. Freeze the element
    // before driving events so playback cannot race the assertions below.
    await clipVideo.evaluate(video => {
      video.autoplay = false;
      video.pause();
      video.removeAttribute('src');
      video.load();
    });
    await clipVideo.dispatchEvent('pause');
    await expect(clip).toHaveAttribute('data-playing', 'false');
    const getState = () => create.evaluate(node => ({
      bounds: node.getBoundingClientRect().toJSON(),
      art: getComputedStyle(node.querySelector('img')).opacity,
      label: getComputedStyle(node.querySelector('small')).opacity,
    }));
    const baseline = await getState();
    expect(baseline.art).toBe('1');
    expect(baseline.label).toBe('1');
    await expect(art).toHaveAttribute('src', '/mini-app/winter-media/reference-create.webp');
    const purple = await nav.evaluate(node => getComputedStyle(node.querySelector('button.active') || node.querySelector('.roxy-nav-track button')).color);
    expect(purple).not.toBe('rgb(255, 218, 132)');
    await clipVideo.dispatchEvent('playing');
    await expect(clip).toHaveAttribute('data-playing', 'true');
    expect(await getState()).toEqual(baseline);
    expect(await clip.evaluate(node => {
      const area = node.getBoundingClientRect();
      const button = node.closest('button').getBoundingClientRect();
      const style = getComputedStyle(node);
      return area.width < button.width && area.height < button.height / 2 &&
        style.pointerEvents === 'none' && style.backgroundImage === 'none' &&
        style.clipPath !== 'none';
    })).toBe(true);
    await clipVideo.dispatchEvent('pause');
    await expect(clip).toHaveAttribute('data-playing', 'false');
    expect(await getState()).toEqual(baseline);
    await clipVideo.dispatchEvent('playing');
    await expect(clip).toHaveAttribute('data-playing', 'true');
    await clipVideo.dispatchEvent('error');
    await expect(clip).toHaveAttribute('data-playing', 'false');
    expect(await getState()).toEqual(baseline);
    await expectCenteredCreate(nav);
    if (browserName === 'chromium') {
      const screenshot = testInfo.outputPath(`violet-create-${viewport.width}.png`);
      await page.screenshot({ path: screenshot, animations: 'disabled', scale: 'css' });
      await testInfo.attach(`violet-create-${viewport.width}`, { path: screenshot, contentType: 'image/png' });
    }
    await create.click();
    await expect(page).toHaveURL(/[?&]route=create(?:&|$)/);
  });
}

test('all five winter loops are valid MP4 with at least 150 encoded frames', () => {
  for (const clip of ['snow', 'fir', 'crystal', 'frame1', 'frame2']) {
    const data = readFileSync(new URL('../public/winter-media/' + clip + '.mp4', import.meta.url));
    expect(data.toString('ascii', 4, 8)).toBe('ftyp');
    expect(data.byteLength).toBeGreaterThan(10000);
    // These are fast-start, single-video-track files. stsz stores sample count.
    const stsz = data.indexOf(Buffer.from('stsz'));
    expect(stsz, `${clip} sample table`).toBeGreaterThanOrEqual(4);
    const boxSize = data.readUInt32BE(stsz - 4);
    expect(boxSize).toBeGreaterThanOrEqual(20);
    expect(stsz + boxSize - 4).toBeLessThanOrEqual(data.byteLength);
    expect(data.readUInt32BE(stsz + 12), `${clip} encoded frames`).toBeGreaterThanOrEqual(150);
  }
});
