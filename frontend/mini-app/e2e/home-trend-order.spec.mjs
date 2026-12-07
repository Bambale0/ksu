import { expect, test } from '@playwright/test';

const model = {
  id: 'nano-banana-2',
  title: 'Nano Banana 2',
  family: 'nanobanana',
  media_type: 'image',
  operation: 'generate_or_edit',
  price_rox: '15.00',
  ui_schema: { groups: [], fields: [], defaults: {} },
};

const trend = {
  id: 'trend_home_order',
  title: 'Актуальный тренд',
  description: 'Проверка верхней ленты',
  media_type: 'image',
  model: { id: model.id, title: model.title, family: model.family },
  cost_rox: '15.00',
  reference_requirements: { kind: 'none', min: 0, max: 0 },
  prompt_hidden: true,
  prompt_actions_allowed: false,
};

const birthdayTrend = {
  ...trend,
  id: 'trend_birthday',
  title: 'Поздравление с днём рождения',
  description: 'Шаблон из папки',
};

const birthdayPhotoTrend = {
  ...birthdayTrend,
  id: 'trend_birthday_photo_2',
  title: 'Праздничный портрет',
};

const birthdayVideoTrend = {
  ...birthdayTrend,
  id: 'trend_birthday_video',
  title: 'Видео-поздравление',
  media_type: 'video',
};

async function mockHome(page, { delayedFolderTabs = false, mediaPreviews = false, slowRecent = false, coldThumbnail = false } = {}) {
  const thumbnailAttempts = new Map();
  await page.addInitScript(() => {
    window.Telegram = {
      WebApp: {
        initData: 'query_id=e2e&hash=test',
        initDataUnsafe: { user: { id: 777, first_name: 'QA', username: 'qa_user' } },
        ready() {}, expand() {}, close() {}, onEvent() {}, offEvent() {}, openLink() {},
        BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
        HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
      },
    };
  });

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/api/v1/generations/models') return json({ models: [model], families: [] });
    if (path === '/api/v1/me') return json({ id: 'user_1', telegram_id: 777, first_name: 'QA', username: 'qa_user', balance_rox: '150.00', is_admin: false });
    if (path === '/api/v1/generations') {
      if (slowRecent && url.searchParams.get('limit') === '12') await new Promise((resolve) => setTimeout(resolve, 2500));
      return json({ items: [], has_more: false, next_before: null });
    }
    if (path === '/api/v1/feed') return json({ items: [] });
    if (path === '/api/v1/trends') return json({ items: mediaPreviews ? [
      { ...trend, preview_url: '/uploads/refs/image/full.png', preview_thumbnail_url: '/api/v1/trends/trend_home_order/preview-thumbnail' },
      ...Array.from({ length: 4 }, (_, index) => ({ ...birthdayVideoTrend, id: `video_${index}`, title: `Видео ${index}`, preview_url: `/uploads/refs/video/${index}.mp4`, preview_thumbnail_url: `/api/v1/trends/video_${index}/preview-thumbnail` })),
    ] : [trend] });
    if (mediaPreviews && path.endsWith('/preview-thumbnail')) {
      const attempts = (thumbnailAttempts.get(path) || 0) + 1;
      thumbnailAttempts.set(path, attempts);
      if (coldThumbnail && attempts <= 2) return route.fulfill({ status: 202, headers: { 'Cache-Control': 'no-store', 'Retry-After': '1' }, body: '' });
      return route.fulfill({ status: 200, contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"><rect width="32" height="32" fill="purple"/></svg>' });
    }
    if (path === '/api/v1/trend-collections') return json({ items: [
      { id: 'trends', system_key: 'trends', title: 'Тренды', description: 'Instagram', sort_order: 0, is_active: true, item_count: 1, photo_count: 1, video_count: 0 },
      { id: 'birthday', system_key: 'birthday', title: 'День рождения', description: 'Праздничные идеи', sort_order: 10, is_active: true, item_count: 3, photo_count: 2, video_count: 1 },
      { id: 'autumn', title: 'Осень', description: 'Осенние идеи', sort_order: 20, is_active: true, item_count: 1, photo_count: 1, video_count: 0 },
    ] });
    if (path === '/api/v1/trend-collections/birthday/items') {
      const mediaType = url.searchParams.get('media_type');
      if (delayedFolderTabs) await new Promise((resolve) => setTimeout(resolve, mediaType === 'image' ? 180 : 20));
      return json({
        collection: { id: 'birthday', title: 'День рождения' },
        items: mediaType === 'video' ? [birthdayVideoTrend] : mediaType === 'image' ? [birthdayTrend, birthdayPhotoTrend] : [birthdayTrend, birthdayPhotoTrend, birthdayVideoTrend],
      });
    }
    if (path === '/api/v1/trend-collections/autumn/items') return json({
      collection: { id: 'autumn', title: 'Осень' },
      items: [{ ...birthdayTrend, id: 'trend_autumn', title: 'Осенний портрет' }],
    });
    if (path === '/api/v1/onboarding') return json({ enabled: false, completed: true });
    if (path === '/api/v1/referrals/stats') return json({});
    if (path === '/api/v1/referrals/rewards' || path === '/api/v1/referrals/invitations') return json({ items: [] });
    return json({ items: [] });
  });
}

test('canonical Home does not request obsolete recent work during startup', async ({ page }) => {
  const recentRequests = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/v1/generations?limit=12')) recentRequests.push(request.url());
  });
  await mockHome(page, { slowRecent: true });
  await page.goto('/mini-app/?route=home');
  await expect(page.locator('.home-screen')).toBeVisible();
  await expect(page.locator('#roxy-home-live-trends .live-trend-card')).toBeVisible();
  expect(recentRequests).toEqual([]);
});

test('trend cards load thumbnails and only fetch video near the viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockHome(page, { mediaPreviews: true, coldThumbnail: true });
  const fullImages = [];
  page.on('request', (request) => {
    if (request.url().includes('/uploads/refs/image/full.png')) fullImages.push(request.url());
  });
  await page.goto('/mini-app/?route=home');

  const rail = page.locator('.live-trend-rail');
  const image = rail.locator('.live-trend-card').first().locator('img');
  await expect(image).toHaveAttribute('src', '/api/v1/trends/trend_home_order/preview-thumbnail');
  await expect.poll(() => image.evaluate((node) => node.naturalWidth)).toBeGreaterThan(0);
  expect(fullImages).toHaveLength(0);

  const distantVideo = rail.locator('.live-trend-card').last().locator('video.winter-trend-media');
  await expect(distantVideo).not.toHaveAttribute('poster');
  await expect(distantVideo).not.toHaveAttribute('src');
  await distantVideo.scrollIntoViewIfNeeded();
  await expect(distantVideo).toHaveAttribute('src', '/uploads/refs/video/3.mp4');
  await expect(distantVideo).toHaveAttribute('poster', '/api/v1/trends/video_3/preview-thumbnail');
});

test('home shows live trends and then category cards without an extra section heading', async ({ page }) => {
  await mockHome(page);
  await page.goto('/mini-app/?route=home');

  const home = page.locator('.home-screen');
  const promo = home.locator(':scope > .promo-carousel');
  const trends = home.locator(':scope > #roxy-home-live-trends');
  const folders = home.locator(':scope > #roxy-home-trend-folders');

  await expect(home).toBeVisible();
  await expect(promo).toBeVisible();
  await expect(trends.locator('.live-trend-card', { hasText: trend.title })).toBeVisible();
  await expect(folders.getByRole('button', { name: /День рождения/ })).toBeVisible();
  await expect(folders.locator('.home-trend-folders-head')).toHaveCount(0);
  await expect(folders.getByRole('heading', { name: 'Папки трендов' })).toHaveCount(0);

  await expect.poll(() => home.evaluate((node) => {
    const promo = node.querySelector(':scope > .promo-carousel');
    const trends = node.querySelector(':scope > #roxy-home-live-trends');
    const folders = node.querySelector(':scope > #roxy-home-trend-folders');
    return {
      trendsAfterPromo: Boolean(promo && trends && promo.nextElementSibling === trends),
      foldersAfterTrends: Boolean(trends && folders && trends.nextElementSibling === folders),
    };
  })).toEqual({ trendsAfterPromo: true, foldersAfterTrends: true });

  await folders.getByRole('button', { name: /День рождения/ }).click();
  await expect(folders.getByRole('heading', { name: 'День рождения' })).toBeVisible();
  const back = folders.getByRole('button', { name: /Назад/ });
  await expect(back).toBeVisible();
  await expect(folders.getByRole('tab', { name: /Фото/ })).toBeVisible();
  await expect(folders.getByRole('tab', { name: /Видео/ })).toBeVisible();
  await expect(folders.locator('.home-trend-folder-item', { hasText: birthdayTrend.title })).toBeVisible();

  await expect.poll(() => folders.locator('.home-trend-folders').evaluate((node) => {
    const style = getComputedStyle(node);
    return {
      position: style.position,
      zIndex: style.zIndex,
      overflowY: style.overflowY,
    };
  })).toEqual({ position: 'fixed', zIndex: '70', overflowY: 'auto' });
  await expect(page.locator('.bottom-nav')).toBeVisible();

  await back.click();
  await expect(folders.getByRole('button', { name: /День рождения/ })).toBeVisible();
});

test('opened template category is a two-column vertical gallery on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockHome(page);
  await page.goto('/mini-app/?route=home');

  const folders = page.locator('#roxy-home-trend-folders');
  await folders.getByRole('button', { name: /День рождения/ }).click();

  const gallery = folders.locator('.home-trend-folder-items');
  await expect(gallery.locator('.home-trend-folder-item')).toHaveCount(2);
  await expect(gallery.locator('.home-trend-folder-item', { hasText: birthdayTrend.title })).toBeVisible();
  await expect(gallery.locator('.home-trend-folder-item', { hasText: birthdayPhotoTrend.title })).toBeVisible();

  for (const width of [320, 375, 390, 430]) {
    await page.setViewportSize({ width, height: 844 });
    await expect.poll(() => gallery.evaluate((node) => {
      const style = getComputedStyle(node);
      const columns = style.gridTemplateColumns.split(' ').filter(Boolean);
      return {
        display: style.display,
        columnCount: columns.length,
        gridAutoFlow: style.gridAutoFlow,
        overflowX: style.overflowX,
        fitsViewport: node.scrollWidth <= node.clientWidth + 1,
      };
    })).toEqual({
      display: 'grid',
      columnCount: 2,
      gridAutoFlow: 'row',
      overflowX: 'visible',
      fitsViewport: true,
    });
  }
});

test('opened template category owns scrolling and bottom navigation remains usable', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockHome(page);
  await page.goto('/mini-app/?route=home');

  const folders = page.locator('#roxy-home-trend-folders');
  await folders.getByRole('button', { name: /День рождения/ }).click();
  await expect.poll(() => folders.locator('.home-trend-folders').evaluate((node) => getComputedStyle(node).overflowY)).toBe('auto');

  await page.locator('.bottom-nav').getByRole('button', { name: 'Лента' }).click();
  await expect(page).toHaveURL(/route=feed/);
  await expect(folders).toHaveCount(0);
  await expect(page.locator('.tiktok-feed-surface')).toBeVisible();
});

test('catalog keeps live trends and category cards directly below promo before feature catalog', async ({ page }) => {
  await mockHome(page);
  await page.goto('/mini-app/?route=catalog');

  const catalog = page.locator('.roxy-catalog-feature-mode');
  const trends = catalog.locator(':scope > #roxy-home-live-trends');
  const folders = catalog.locator(':scope > #roxy-home-trend-folders');
  await expect(catalog).toBeVisible();
  await expect(trends.locator('.live-trend-card', { hasText: trend.title })).toBeVisible();
  await expect(folders.getByRole('button', { name: /День рождения/ })).toBeVisible();
  await expect(folders.locator('.home-trend-folders-head')).toHaveCount(0);
  await expect(folders.getByRole('heading', { name: 'Папки трендов' })).toHaveCount(0);

  await expect.poll(() => catalog.evaluate((screen) => {
    const children = Array.from(screen.children);
    const promo = screen.querySelector(':scope > .promo-carousel');
    const trends = screen.querySelector(':scope > #roxy-home-live-trends');
    const folders = screen.querySelector(':scope > #roxy-home-trend-folders');
    const foldersIndex = folders ? children.indexOf(folders) : -1;
    const featureHub = screen.querySelector(':scope > #roxy-catalog-feature-hub');
    const featureHubIndex = featureHub ? children.indexOf(featureHub) : -1;
    return {
      trendsDirectlyAfterPromo: Boolean(promo && trends && promo.nextElementSibling === trends),
      foldersDirectlyAfterTrends: Boolean(trends && folders && trends.nextElementSibling === folders),
      featureCatalogAfterFolders: foldersIndex >= 0 && featureHubIndex > foldersIndex,
    };
  })).toEqual({
    trendsDirectlyAfterPromo: true,
    foldersDirectlyAfterTrends: true,
    featureCatalogAfterFolders: true,
  });

  await folders.getByRole('button', { name: /День рождения/ }).click();
  const back = folders.getByRole('button', { name: /Назад/ });
  await expect(folders.getByRole('heading', { name: 'День рождения' })).toBeVisible();
  await expect(back).toBeVisible();
  await expect.poll(() => back.evaluate((node) => getComputedStyle(node).borderRadius)).toBe('999px');
  await expect(folders.locator('.home-trend-folder-item', { hasText: birthdayTrend.title })).toBeVisible();

  const gallery = folders.locator('.home-trend-folder-items');
  await expect.poll(() => gallery.evaluate((node) => {
    const style = getComputedStyle(node);
    return {
      columnCount: style.gridTemplateColumns.split(' ').filter(Boolean).length,
      gridAutoFlow: style.gridAutoFlow,
      overflowX: style.overflowX,
      fitsViewport: node.scrollWidth <= node.clientWidth + 1,
    };
  })).toEqual({
    columnCount: 2,
    gridAutoFlow: 'row',
    overflowX: 'visible',
    fitsViewport: true,
  });
});

test('catalog ignores stale folder responses when switching photo and video tabs quickly', async ({ page }) => {
  await mockHome(page, { delayedFolderTabs: true });
  await page.goto('/mini-app/?route=catalog');

  const folders = page.locator('#roxy-home-trend-folders');
  await folders.getByRole('button', { name: /День рождения/ }).click();
  await folders.getByRole('tab', { name: /Видео/ }).click();

  await expect(folders.locator('.home-trend-folder-item', { hasText: birthdayVideoTrend.title })).toBeVisible();
  await page.waitForTimeout(220);
  await expect(folders.locator('.home-trend-folder-item', { hasText: birthdayVideoTrend.title })).toBeVisible();
  await expect(folders.locator('.home-trend-folder-item', { hasText: birthdayTrend.title })).toHaveCount(0);
});

test('home ignores stale folder responses when switching photo and video tabs quickly', async ({ page }) => {
  await mockHome(page, { delayedFolderTabs: true });
  await page.goto('/mini-app/?route=home');

  const folders = page.locator('#roxy-home-trend-folders');
  await folders.getByRole('button', { name: /День рождения/ }).click();
  await folders.getByRole('tab', { name: /Видео/ }).click();

  await expect(folders.locator('.home-trend-folder-item', { hasText: birthdayVideoTrend.title })).toBeVisible();
  await page.waitForTimeout(220);
  await expect(folders.locator('.home-trend-folder-item', { hasText: birthdayVideoTrend.title })).toBeVisible();
  await expect(folders.locator('.home-trend-folder-item', { hasText: birthdayTrend.title })).toHaveCount(0);
});


for (const route of ['home', 'catalog']) {
  test(`${route} category cards each occupy their own full-width row`, async ({ page }) => {
    await mockHome(page);
    await page.goto(`/mini-app/?route=${route}`);
    const grid = page.locator('#roxy-home-trend-folders .home-trend-folder-grid');
    const cards = grid.locator('.home-trend-folder');
    await expect(cards).toHaveCount(2);
    for (const width of [320, 390, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await expect.poll(() => grid.evaluate(node => {
        const [first, second] = Array.from(node.querySelectorAll('.home-trend-folder')).map(card => card.getBoundingClientRect());
        const bounds = node.getBoundingClientRect();
        return {
          fullWidth: Math.abs(first.width - bounds.width) <= 1 && Math.abs(second.width - bounds.width) <= 1,
          aligned: Math.abs(first.left - second.left) <= 1,
          stacked: second.top >= first.bottom,
          fits: node.scrollWidth <= node.clientWidth + 1,
        };
      })).toEqual({ fullWidth: true, aligned: true, stacked: true, fits: true });
    }
  });
}

for (const route of ['home', 'catalog']) {
  test(`${route} category rows expose horizontal mixed-media template previews and full gallery`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await mockHome(page);
    await page.goto(`/mini-app/?route=${route}`);
    const grid = page.locator('#roxy-home-trend-folders .home-trend-folder-grid');
    const birthday = grid.getByRole('region', { name: 'День рождения', exact: true });
    const autumn = grid.getByRole('region', { name: 'Осень', exact: true });
    const track = birthday.locator('.trend-collection-preview-track');
    await track.scrollIntoViewIfNeeded();
    await expect(track.getByRole('link')).toHaveCount(3);
    await expect(track.getByRole('link', { name: /Видео-поздравление/ })).toHaveAttribute('href', '/mini-app/trend/?id=trend_birthday_video');
    await expect.poll(() => track.evaluate(node => ({ scroll: getComputedStyle(node).overflowX, overflows: node.scrollWidth > node.clientWidth })))
      .toEqual({ scroll: 'auto', overflows: true });
    await expect(autumn).toBeAttached();
    await autumn.locator('.trend-collection-preview-track').scrollIntoViewIfNeeded();
    await expect(autumn.getByRole('link', { name: /Осенний портрет/ })).toHaveAttribute('href', '/mini-app/trend/?id=trend_autumn');
    await birthday.getByRole('button', { name: /День рождения/ }).click();
    await expect(grid).toHaveCount(0);
    await expect(page.locator('#roxy-home-trend-folders').getByRole('tab', { name: /Видео/ })).toBeVisible();
  });
}


test('trend carousels hide browser scrollbars and expose working next/previous controls', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.setViewportSize({ width: 390, height: 844 });
  await mockHome(page, { mediaPreviews: true });
  await page.goto('/mini-app/?route=home');
  const live = page.locator('#roxy-home-live-trends .trend-carousel');
  const category = page.locator('#roxy-home-trend-folders .home-trend-folder-row').filter({ has: page.getByRole('button', { name: /День рождения/ }) }).locator('.trend-carousel');
  const ready = page.locator('.trend-carousel').filter({ has: page.locator('.ready-trend-rail') });
  for (const carousel of [live, category, ready]) {
    const track = carousel.locator('.trend-carousel-track');
    await track.scrollIntoViewIfNeeded();
    const next = carousel.getByRole('button', { name: 'Следующие карточки', exact: true });
    const previous = carousel.getByRole('button', { name: 'Предыдущие карточки', exact: true });
    await expect(next).toBeEnabled();
    await expect.poll(() => track.evaluate(node => ({
      start: Math.abs(node.scrollLeft) <= 1,
      inset: Math.abs(parseFloat(getComputedStyle(node).scrollPaddingLeft) - parseFloat(getComputedStyle(node).paddingLeft)) <= 1,
    }))).toEqual({ start: true, inset: true });
    await expect(previous).toBeDisabled();
    await expect.poll(() => track.evaluate(node => ({
      hidden: getComputedStyle(node).scrollbarWidth,
      webkit: getComputedStyle(node, '::-webkit-scrollbar').display,
      scrolling: getComputedStyle(node).overflowX,
      snap: getComputedStyle(node).scrollSnapType,
      overflow: node.scrollWidth > node.clientWidth,
    }))).toEqual({ hidden: 'none', webkit: 'none', scrolling: 'auto', snap: 'x mandatory', overflow: true });
    await next.click();
    await expect.poll(() => track.evaluate(node => node.scrollLeft)).toBeGreaterThan(0);
    await expect(previous).toBeEnabled();
    await previous.click();
    await expect.poll(() => track.evaluate(node => node.scrollLeft)).toBeLessThan(2);
    await expect(previous).toBeDisabled();
    // Reach the actual far edge, including a partially visible final card.
    // Wait for snap geometry and the React edge state to agree before deciding
    // whether another click is possible. A scrollLeft change alone can precede
    // the final scroll event and leave isEnabled() temporarily stale.
    async function settledEdge() {
      let state;
      await expect.poll(async () => {
        state = await track.evaluate(async node => {
          const sample = () => ({
            left: node.scrollLeft,
            remaining: node.scrollWidth - node.clientWidth - node.scrollLeft,
            disabled: node.parentElement.querySelector('.trend-carousel-arrow.next').disabled,
          });
          let last = sample();
          let stable = true;
          for (let frame = 0; frame < 4; frame++) {
            await new Promise(resolve => requestAnimationFrame(resolve));
            const current = sample();
            if (Math.abs(current.left - last.left) > 0.1 ||
                Math.abs(current.remaining - last.remaining) > 0.1 ||
                current.disabled !== last.disabled) stable = false;
            last = current;
          }
          return { ...last, stable };
        });
        return state.stable && state.disabled === (state.remaining <= 1);
      }).toBe(true);
      return state;
    }
    const count = await track.locator(':scope > *').count();
    for (let i = 0; i < count; i++) {
      const before = await settledEdge();
      if (before.remaining <= 1) break;
      await expect(next).toBeEnabled();
      await next.click();
      await expect.poll(() => track.evaluate(node => node.scrollLeft)).toBeGreaterThan(before.left);
    }
    await expect(next).toBeDisabled();
    await expect.poll(() => track.evaluate(node => Math.abs(node.scrollWidth - node.clientWidth - node.scrollLeft))).toBeLessThanOrEqual(1);
    await expect(previous).toBeEnabled();
  }
  const single = page.locator('#roxy-home-trend-folders .home-trend-folder-row').filter({ has: page.getByRole('button', { name: /Осень/ }) });
  await single.locator('.trend-collection-preview-track').scrollIntoViewIfNeeded();
  await expect(single.locator('.trend-collection-preview-card')).toHaveCount(1);
  await expect(single.getByRole('button', { name: 'Следующие карточки', exact: true })).toHaveCount(0);
});
