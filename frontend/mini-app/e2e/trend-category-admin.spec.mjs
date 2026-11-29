import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

const reviewedCatalog = JSON.parse(readFileSync(
  new URL('../../../tests/fixtures/trend_user_fields_catalog_20261021.json', import.meta.url), 'utf8',
));
const catalogChunks = Array.from({ length: Math.ceil(reviewedCatalog.labels.length / 6) }, (_, index) =>
  reviewedCatalog.labels.slice(index * 6, index * 6 + 6),
);


const model = {
  id: 'nano-banana-2',
  title: 'Nano Banana 2',
  family: 'nanobanana',
  media_type: 'image',
  operation: 'generate_or_edit',
  price_rox: '15.00',
  ui_schema: { groups: [], fields: [], defaults: {} },
};

const systemCategory = {
  id: 'trends',
  system_key: 'trends',
  title: 'Тренды',
  description: 'Общий список',
  aliases: [],
  sort_order: 0,
  is_active: true,
  item_count: 0,
  photo_count: 0,
  video_count: 0,
};

const ugcCategory = {
  id: 'ugc',
  title: 'UGC',
  description: 'Отзывы и распаковки',
  aliases: ['ugc', 'review', 'распаковка'],
  sort_order: 10,
  is_active: true,
  item_count: 4,
  photo_count: 3,
  video_count: 1,
};

const adsCategory = {
  id: 'ads',
  title: 'Реклама',
  description: 'Рекламные креативы',
  aliases: ['ads', 'реклама'],
  sort_order: 20,
  is_active: true,
  item_count: 2,
  photo_count: 2,
  video_count: 0,
};

const ugcTrend = {
  id: 'trend_ugc',
  title: 'UGC распаковка',
  is_active: true,
  collection_id: 'ugc',
  payload: {
    media_type: 'video',
    preview_url: '/ugc.mp4',
    model_id: model.id,
    prompt: 'ugc prompt {{Возраст}}',
    description: 'Живой отзыв о продукте',
    tags: ['ugc', 'review'],
  },
};

const adsTrend = {
  id: 'trend_ads',
  title: 'Рекламный баннер',
  is_active: true,
  collection_id: 'ads',
  payload: {
    media_type: 'image',
    preview_url: '/ads.jpg',
    model_id: model.id,
    prompt: 'ads prompt',
    description: 'Креатив для рекламы',
    tags: ['ads', 'sale'],
  },
};

async function mockAdminHome(page, { meFailures = 0, meFailureWindowMs = 0, liveRoot = false } = {}) {
  const rootTrend = { ...adsTrend, collection_id: 'trends', payload: {
    ...adsTrend.payload, preview_url: 'https://cdn.example.invalid/ads.jpg', tags: ['trend'],
    input_mode: 'text', min_references: 0, max_references: 0, parameters: {},
  } };
  const publicRoot = () => ({
    id: rootTrend.id, title: rootTrend.title, description: rootTrend.payload.description,
    media_type: 'image', model: { id: model.id, title: model.title, family: model.family },
    cost_rox: '15.00', reference_requirements: { kind: 'none', min: 0, max: 0 },
    prompt_hidden: true, prompt_actions_allowed: false,
  });
  const state = {
    categories: [systemCategory, ugcCategory, adsCategory],
    assignments: liveRoot ? { trend_ugc: 'ugc' } : { trend_ugc: 'ugc', trend_ads: 'ads' },
    createdBody: null,
    updatedTrendBody: null,
    meCalls: 0,
    firstMeAt: 0,
  };

  await page.addInitScript(() => {
    window.Telegram = {
      WebApp: {
        initData: 'query_id=e2e&hash=test',
        initDataUnsafe: { user: { id: 777, first_name: 'Admin', username: 'admin_user' } },
        ready() {}, expand() {}, close() {}, onEvent() {}, offEvent() {}, openLink() {},
        BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
        HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
      },
    };
  });

  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    const method = request.method();
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/api/v1/generations/models') return json({ models: [model], families: [] });
    if (path === '/api/v1/me') {
      state.meCalls += 1;
      if (!state.firstMeAt) state.firstMeAt = Date.now();
      const bootstrapWindowActive = meFailureWindowMs > 0 && Date.now() - state.firstMeAt < meFailureWindowMs;
      if (state.meCalls <= meFailures || bootstrapWindowActive) return json({ detail: 'Telegram WebView bootstrap is not ready yet' }, 503);
      return json({ id: 'admin_1', telegram_id: 777, first_name: 'Admin', username: 'admin_user', balance_rox: '150.00', is_admin: true });
    }
    if (path === '/api/v1/generations') return json({ items: [], has_more: false, next_before: null });
    if (path === '/api/v1/feed') return json({ items: [] });
    if (path === '/api/v1/trends') return json({ items: liveRoot && !state.assignments.trend_ads ? [publicRoot()] : [] });
    if (path === '/api/v1/trends/manage') return json({ items: [ugcTrend, liveRoot ? rootTrend : adsTrend], models: [model] });
    if (liveRoot && path === '/api/v1/trends/manage/trend_ads' && method === 'PATCH') {
      state.updatedTrendBody = request.postDataJSON();
      Object.assign(rootTrend, state.updatedTrendBody);
      if (rootTrend.payload.tags.includes('реклама')) {
        state.assignments.trend_ads = 'ads';
        rootTrend.collection_id = 'ads';
      }
      return json(rootTrend);
    }
    if (liveRoot && path === '/api/v1/trend-collections/ads/items') return json({
      collection: adsCategory,
      items: state.assignments.trend_ads === 'ads' ? [publicRoot()] : [],
    });
    if (path === '/api/v1/trends/manage/trend_ugc' && method === 'PATCH') {
      state.updatedTrendBody = request.postDataJSON();
      return json({ ...ugcTrend, ...state.updatedTrendBody });
    }
    if (path === '/api/v1/trend-collections' && method === 'GET') return json({ items: state.categories });
    if (path === '/api/v1/trend-collections/manage' && method === 'GET') {
      return json({ schema_version: 1, initialized: true, collections: state.categories, assignments: state.assignments });
    }
    if (path === '/api/v1/trend-collections/manage' && method === 'POST') {
      state.createdBody = request.postDataJSON();
      const created = {
        id: 'beauty',
        title: state.createdBody.title,
        description: state.createdBody.description,
        aliases: state.createdBody.hashtags,
        sort_order: state.createdBody.sort_order,
        is_active: state.createdBody.is_active,
        item_count: 0,
        photo_count: 0,
        video_count: 0,
      };
      state.categories = [...state.categories, created];
      return json(created, 201);
    }
    if (path.startsWith('/api/v1/trend-collections/manage/items/') && method === 'PUT') {
      const trendId = decodeURIComponent(path.split('/').at(-1));
      const body = request.postDataJSON();
      state.assignments[trendId] = body.collection_id;
      return json({ trend_id: trendId, collection_id: body.collection_id });
    }
    if (path === '/api/v1/onboarding') return json({ enabled: false, completed: true });
    if (path === '/api/v1/referrals/stats') return json({});
    if (path === '/api/v1/referrals/rewards' || path === '/api/v1/referrals/invitations') return json({ items: [] });
    return json({ items: [] });
  });

  return state;
}

test('admin can search categories and trends by hashtag, assign a result, and create normalized hashtags', async ({ page }) => {
  const state = await mockAdminHome(page);
  await page.goto('/mini-app/?route=home');

  const folders = page.locator('#roxy-home-trend-folders');
  const templates = folders.getByRole('button', { name: 'Шаблоны', exact: true });
  await expect(templates).toBeVisible();
  await templates.click();
  const templatesDialog = page.getByRole('dialog', { name: 'Управление готовыми шаблонами' });
  await expect(templatesDialog).toBeVisible();
  await expect(templatesDialog.getByRole('button', { name: '＋ Новый тренд' })).toBeVisible();
  await templatesDialog.getByRole('button', { name: 'Закрыть' }).click();

  const manage = folders.getByTestId('trend-category-admin-open');
  await expect(manage).toBeVisible();
  await expect(manage).toHaveText('Управлять');
  await manage.click();

  const dialog = page.getByRole('dialog', { name: 'Управление категориями' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByTestId('trend-category-admin-card-ugc')).toBeVisible();
  await expect(dialog.getByTestId('trend-category-admin-card-ads')).toBeVisible();

  const search = dialog.getByTestId('trend-category-admin-search');
  await search.fill('#UGC');
  await expect(dialog.getByTestId('trend-category-admin-card-ugc')).toBeVisible();
  await expect(dialog.getByTestId('trend-category-admin-card-ads')).toHaveCount(0);
  await expect(dialog.getByTestId('trend-category-admin-trend-trend_ugc')).toBeVisible();
  await expect(dialog.getByTestId('trend-category-admin-trend-trend_ads')).toHaveCount(0);

  await dialog.getByLabel('Категория для UGC распаковка').selectOption('ads');
  await expect.poll(() => state.assignments.trend_ugc).toBe('ads');

  await search.fill('');
  await dialog.getByRole('button', { name: '＋ Новая категория' }).click();
  await dialog.getByLabel('Название').fill('Beauty');
  await dialog.getByLabel('Описание').fill('Макияж и бьюти-креативы');
  await dialog.getByTestId('trend-category-admin-hashtags').fill('#Beauty beauty #BEAUTY, #макияж');
  await dialog.getByTestId('trend-category-admin-save').click();

  await expect.poll(() => state.createdBody).toMatchObject({
    title: 'Beauty',
    description: 'Макияж и бьюти-креативы',
    hashtags: ['beauty', 'макияж'],
    sort_order: 100,
    is_active: true,
  });
  await expect(dialog.getByTestId('trend-category-admin-card-beauty')).toBeVisible();
});

test('admin can edit personalized fields on an existing trend', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = await mockAdminHome(page);
  await page.goto('/mini-app/?route=home');

  const folders = page.locator('#roxy-home-trend-folders');
  await folders.getByRole('button', { name: 'Шаблоны', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Управление готовыми шаблонами' });
  await dialog.getByTestId('trend-admin-edit-trend_ugc').click();

  const fields = dialog.getByTestId('trend-admin-user-fields-trend_ugc');
  await expect(fields).toBeVisible();
  await expect(fields.getByText('Возраст', { exact: true })).toBeVisible();
  const mobileLayout = await dialog.evaluate((node) => ({ scrollWidth: node.scrollWidth, clientWidth: node.clientWidth }));
  expect(mobileLayout.scrollWidth).toBeLessThanOrEqual(mobileLayout.clientWidth + 1);
  await fields.getByRole('button', { name: '＋ Надпись' }).click();
  for (const label of ['Время года', 'Время года (пример:зима)', 'Возраст в это время года', 'Дата и время года']) {
    await fields.getByPlaceholder('Другое поле, например: Цвет волос').fill(label);
    await fields.getByRole('button', { name: 'Добавить', exact: true }).click();
  }
  await dialog.getByTestId('trend-admin-save-trend_ugc').click();

  await expect.poll(() => state.updatedTrendBody?.payload?.user_fields).toEqual([
    { key: 'Возраст', label: 'Возраст', type: 'number', required: true, max_length: 160 },
    { key: 'Надпись', label: 'Надпись', type: 'text', required: true, max_length: 160 },
    { key: 'Время года', label: 'Время года', type: 'text', required: true, max_length: 160 },
    { key: 'Время года (пример:зима)', label: 'Время года (пример:зима)', type: 'text', required: true, max_length: 160 },
    { key: 'Возраст в это время года', label: 'Возраст в это время года', type: 'number', required: true, max_length: 160 },
    { key: 'Дата и время года', label: 'Дата и время года', type: 'date', required: true, max_length: 160 },
  ]);
});

test('iPhone admin recovers template and category management after a transient /me bootstrap failure', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = await mockAdminHome(page, { meFailureWindowMs: 320 });
  await page.goto('/mini-app/?route=home');

  const folders = page.locator('#roxy-home-trend-folders');
  await expect(folders.getByRole('button', { name: 'Шаблоны', exact: true })).toBeVisible({ timeout: 6_000 });
  const manage = folders.getByTestId('trend-category-admin-open');
  await expect(manage).toBeVisible({ timeout: 6_000 });
  await expect(manage).toHaveText('Управлять');
  await expect.poll(() => state.meCalls).toBeGreaterThanOrEqual(2);
});

test('category management is hidden from non-admin users', async ({ page }) => {
  await mockAdminHome(page);
  await page.route('**/api/v1/me', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ id: 'user_2', telegram_id: 778, balance_rox: '50.00', is_admin: false }),
    });
  });
  await page.goto('/mini-app/?route=home');

  await expect(page.getByTestId('trend-category-admin-open')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Шаблоны', exact: true })).toHaveCount(0);
});

test('new trend editor saves season as text and age as number', async ({ page }) => {
  await mockAdminHome(page);
  let body = null;
  await page.route('**/api/v1/trend-collections/manage/trends/items', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    body = route.request().postDataJSON();
    return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ ...body, id: 'new_season' }) });
  });
  await page.goto('/mini-app/?route=home');
  await page.locator('#roxy-home-trend-folders').getByRole('button', { name: 'Шаблоны', exact: true }).click();
  await page.getByRole('dialog', { name: 'Управление готовыми шаблонами' }).getByRole('button', { name: '＋ Новый тренд' }).click();
  await page.getByRole('dialog', { name: 'Управление трендами', exact: true }).getByRole('button', { name: '＋ Новый тренд' }).click();
  const form = page.getByRole('dialog', { name: 'Добавить тренд', exact: true });
  await form.getByLabel('Название', { exact: true }).fill('Сезонный портрет');
  await form.getByRole('combobox', { name: 'Модель', exact: true }).selectOption(model.id);
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/season.jpg');
  await form.getByLabel('Скрытый промпт', { exact: true }).fill('Seasonal portrait');
  await form.getByRole('button', { name: '＋ Возраст', exact: true }).click();
  await form.getByPlaceholder('Другое поле, например: Цвет волос').fill('Время года (пример:зима)');
  await form.getByRole('button', { name: 'Добавить', exact: true }).click();
  for (const label of ['Возраст в это время года', 'Дата и время года']) {
    await form.getByPlaceholder('Другое поле, например: Цвет волос').fill(label);
    await form.getByRole('button', { name: 'Добавить', exact: true }).click();
  }
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect.poll(() => body?.payload?.user_fields).toEqual([
    { key: 'Возраст', label: 'Возраст', type: 'number', required: true, max_length: 160 },
    { key: 'Время года (пример:зима)', label: 'Время года (пример:зима)', type: 'text', required: true, max_length: 160 },
    { key: 'Возраст в это время года', label: 'Возраст в это время года', type: 'number', required: true, max_length: 160 },
    { key: 'Дата и время года', label: 'Дата и время года', type: 'date', required: true, max_length: 160 },
  ]);
});

for (const editor of ['existing', 'new']) {
  for (const [batch, labels] of catalogChunks.entries()) {
    test(`catalog field types survive ${editor} editor save, batch ${batch + 1}`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      const state = await mockAdminHome(page);
      const item = { ...ugcTrend, payload: {
        ...ugcTrend.payload, prompt: 'Catalog portrait', user_fields: [], media_type: 'image',
        preview_url: 'https://cdn.example.invalid/catalog.jpg',
      } };
      await page.route('**/api/v1/trends/manage', (route) => route.fulfill({
        contentType: 'application/json', body: JSON.stringify({ items: [item], models: [model] }),
      }));
      let created = null;
      await page.route('**/api/v1/trend-collections/manage/trends/items', (route) => {
        created = route.request().postDataJSON();
        return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ ...created, id: 'catalog_new' }) });
      });
      await page.goto('/mini-app/?route=home');
      await page.locator('#roxy-home-trend-folders').getByRole('button', { name: 'Шаблоны', exact: true }).click();
      const templates = page.getByRole('dialog', { name: 'Управление готовыми шаблонами' });
      let form;
      if (editor === 'existing') {
        await templates.getByTestId('trend-admin-edit-trend_ugc').click();
        form = templates;
      } else {
        await templates.getByRole('button', { name: '＋ Новый тренд' }).click();
        await page.getByRole('dialog', { name: 'Управление трендами', exact: true }).getByRole('button', { name: '＋ Новый тренд' }).click();
        form = page.getByRole('dialog', { name: 'Добавить тренд', exact: true });
        await form.getByLabel('Название', { exact: true }).fill('Catalog portrait');
        await form.getByRole('combobox', { name: 'Модель', exact: true }).selectOption(model.id);
        await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/catalog.jpg');
        await form.getByLabel('Скрытый промпт', { exact: true }).fill('Catalog portrait');
      }
      for (const entry of labels) {
        await form.getByPlaceholder('Другое поле, например: Цвет волос').fill(entry.label);
        await form.getByRole('button', { name: 'Добавить', exact: true }).click();
      }
      if (editor === 'existing') await form.getByTestId('trend-admin-save-trend_ugc').click();
      else await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
      await expect.poll(() => (editor === 'existing' ? state.updatedTrendBody : created)?.payload?.user_fields).toEqual(
        labels.map((entry) => ({
          key: entry.label, label: entry.label, type: entry.expected_type, required: true, max_length: 160,
        })),
      );
    });
  }
}


test('admin searches ready templates and opens full editor of an existing material', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  const state = await mockAdminHome(page);
  await page.goto('/mini-app/?route=home');
  await page.locator('#roxy-home-trend-folders').getByRole('button',{name:'Шаблоны',exact:true}).click();
  const manager = page.getByRole('dialog',{name:'Управление готовыми шаблонами'});
  await manager.getByLabel('Поиск готовых шаблонов').fill('РАСПАКОВКА');
  await expect(manager.getByTestId('trend-admin-item-trend_ugc')).toBeVisible();
  await expect(manager.getByTestId('trend-admin-item-trend_ads')).toHaveCount(0);
  await manager.getByTestId('trend-admin-full-edit-trend_ugc').click();
  const editor = page.getByRole('dialog',{name:'Редактировать тренд',exact:true});
  await expect(editor).toBeVisible();
  await expect(editor.getByLabel('Название',{exact:true})).toHaveValue(ugcTrend.title);
  await expect(editor.getByPlaceholder('Инструкция для модели. Пользователь её не увидит.')).toHaveValue(ugcTrend.payload.prompt);
  await editor.getByLabel('Название',{exact:true}).fill('Новый UGC');
  await editor.getByPlaceholder('Инструкция для модели. Пользователь её не увидит.').fill('New prompt');
  await editor.locator('input[type=url]').first().fill('https://example.invalid/ugc.mp4');
  await editor.getByRole('button',{name:'Сохранить',exact:true}).click();
  await expect.poll(()=>state.updatedTrendBody?.title).toBe('Новый UGC');
  expect(state.updatedTrendBody.payload.prompt).toBe('New prompt');
});


test('admin edits a live trend directly from the left control and routes it by hashtag', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const state = await mockAdminHome(page, { liveRoot: true });
  await page.goto('/mini-app/?route=home');
  await expect(page.getByRole('button', { name: 'Управлять трендами' })).toBeVisible();
  const card = page.locator('#roxy-home-live-trends .live-trend-card');
  await expect(card).toHaveCount(1);
  const edit = card.getByRole('button', { name: 'Редактировать Рекламный баннер' });
  const remove = card.getByRole('button', { name: 'Удалить Рекламный баннер' });
  await expect(edit).toHaveText('Ред.');
  await expect(remove).toBeVisible();
  await expect.poll(() => card.evaluate(node => {
    const e = node.querySelector('.live-trend-edit').getBoundingClientRect();
    const d = node.querySelector('.live-trend-delete').getBoundingClientRect();
    return { left: e.right < d.left, target: e.width >= 44 && e.height >= 44 };
  })).toEqual({ left: true, target: true });
  await edit.click();
  const editor = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await expect(editor.getByLabel('Название', { exact: true })).toHaveValue(adsTrend.title);
  await expect(editor.getByPlaceholder('Инструкция для модели. Пользователь её не увидит.')).toHaveValue(adsTrend.payload.prompt);
  await editor.getByPlaceholder('trend, portrait').fill('#Реклама');
  await editor.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect.poll(() => state.updatedTrendBody?.payload?.tags).toEqual(['реклама']);
  expect(state.updatedTrendBody.payload.prompt).toBe(adsTrend.payload.prompt);
  await expect(editor).toHaveCount(0);
  await page.getByRole('dialog', { name: 'Управление трендами', exact: true }).getByRole('button', { name: 'Закрыть' }).click();
  await expect(card).toHaveCount(0);
  const folder = page.locator('#roxy-home-trend-folders').getByRole('region', { name: 'Реклама', exact: true });
  await folder.locator('.trend-collection-preview-track').scrollIntoViewIfNeeded();
  await expect(folder.getByRole('link', { name: adsTrend.title })).toHaveAttribute('href', '/mini-app/trend/?id=trend_ads');
});

test('ordinary customers do not see live-trend edit or delete controls', async ({ page }) => {
  await mockAdminHome(page, { liveRoot: true });
  await page.route('**/api/v1/me', route => route.fulfill({
    contentType: 'application/json',
    body: JSON.stringify({ id: 'customer', telegram_id: 778, balance_rox: '50.00', is_admin: false }),
  }));
  await page.goto('/mini-app/?route=catalog');
  const card = page.locator('#roxy-home-live-trends .live-trend-card');
  await expect(card).toHaveCount(1);
  await expect(card.locator('.live-trend-open')).toBeVisible();
  await expect(card.getByRole('button', { name: /Редактировать|Удалить/ })).toHaveCount(0);
});
