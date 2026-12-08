import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';

test('existing v1 trend gains confirmed named references and retains them on reopen', async ({ page }) => {
  const model = { ...photoModel, id: 'nano-banana-pro', known_fields: ['prompt', 'image_input', 'aspect_ratio', 'resolution'], reference_capacity: 4 };
  const item = { id: 'named-existing', title: 'Готовый тренд', is_active: true, payload: {
    model_id: model.id, media_type: 'image', prompt: 'Image1 персонаж, @image_2 одежда',
    preview_url: 'https://cdn.example.invalid/preview.jpg', parameters: { aspect_ratio: '1:1' },
    input_mode: 'image', min_references: 1, max_references: 4,
  } };
  const state = await setup(page, { items: [item], models: [model, videoModel] });
  await page.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const form = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await expect(form.getByText('Найдены референсы в промпте', { exact: true })).toBeVisible();
  await form.getByRole('button', { name: 'Подтвердить референсы из промпта' }).click();
  await form.getByLabel('Название референса 1', { exact: true }).fill('Персонаж');
  await form.getByLabel('Название референса 2', { exact: true }).fill('Одежда');
  await form.getByLabel('Описание референса 2', { exact: true }).fill('Образ без человека');
  await form.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.reference_schema).toMatchObject({ mode: 'strict', slots: [
    { id: 'image_1', label: 'Персонаж', order: 0, required: true },
    { id: 'image_2', label: 'Одежда', description: 'Образ без человека', order: 1, required: true },
  ] });
  await page.getByRole('button', { name: 'Редактировать', exact: true }).click();
  await expect(form.getByLabel('Название референса 2', { exact: true })).toHaveValue('Одежда');
  expect(state.errors).toEqual([]);
});

test('admin preset photo uses product-owned upload and survives recipe save', async ({ page }) => {
  const model = { ...photoModel, id: 'nano-banana-pro', known_fields: ['prompt', 'image_input', 'aspect_ratio', 'resolution'], reference_capacity: 4 };
  const item = { id: 'named-preset', title: 'Постоянная одежда', is_active: true, payload: {
    model_id: model.id, media_type: 'image', prompt: 'Image1 person, Image2 outfit',
    preview_url: 'https://cdn.example.invalid/preview.jpg', parameters: { aspect_ratio: '1:1' }, input_mode: 'image',
    reference_schema: { mode: 'strict', slots: [
      { id: 'image_1', label: 'Персонаж', description: '', kind: 'image', source: 'user', required: true, order: 0 },
      { id: 'image_2', label: 'Одежда', description: '', kind: 'image', source: 'user', required: true, order: 1 },
    ] },
  } };
  const state = await setup(page, { items: [item], models: [model, videoModel] });
  let uploads = 0;
  await page.route('**/api/v1/uploads/template-image', route => {
    uploads++;
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ url: 'https://cdn.example.invalid/preset.png', probe_status: 'ready', reference: { id: 'preset', kind: 'image' } }) });
  });
  await page.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const form = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await form.getByRole('combobox', { name: 'Источник референса 2', exact: true }).selectOption('admin');
  await form.getByLabel('Загрузить постоянный референс 2', { exact: true }).setInputFiles({ name: 'outfit.png', mimeType: 'image/png', buffer: stepPreviewPng });
  await expect.poll(() => uploads).toBe(1);
  await expect(form.getByAltText('Одежда', { exact: true })).toBeVisible();
  await form.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.reference_schema.slots[1]).toMatchObject({ source: 'admin', url: 'https://cdn.example.invalid/preset.png' });
  expect(state.unexpectedWrites).toEqual([]);
});

test('preset upload locks recipe type until it finishes', async ({ page }) => {
  const model = { ...photoModel, known_fields: ['prompt', 'image_input', 'aspect_ratio'], reference_capacity: 4 };
  const item = { id: 'pending-preset', title: 'Preset', is_active: true, payload: {
    model_id: model.id, media_type: 'image', prompt: 'portrait', preview_url: 'https://cdn.example.invalid/preview.jpg', parameters: { aspect_ratio: '1:1' },
    reference_schema: { mode: 'strict', slots: [{ id: 'image_1', label: 'Одежда', description: '', kind: 'image', source: 'admin', required: true, order: 0 }] },
  } };
  await setup(page, { items: [item], models: [model, videoModel] });
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  let started = false;
  await page.route(/\/api\/v1\/uploads\/(kie|template-image)$/, async route => {
    started = true; await pending;
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ url: 'https://cdn.example.invalid/preset.png', probe_status: 'ready', reference: { id: 'preset', kind: 'image' } }) });
  });
  await page.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const form = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await form.getByLabel('Загрузить постоянный референс 1', { exact: true }).setInputFiles({ name: 'outfit.png', mimeType: 'image/png', buffer: stepPreviewPng });
  await expect.poll(() => started).toBe(true);
  try { await expect(form.getByRole('combobox', { name: 'Тип шаблона', exact: true })).toBeDisabled(); }
  finally { release(); }
  await expect(form.getByRole('button', { name: 'Сохранить', exact: true })).toBeEnabled();
});

test('removing a named preset video clears its legacy video binding', async ({ page }) => {
  const model = { ...videoModel, id: 'kling-4.0', reference_capacity: 10, known_fields: ['prompt', 'image_urls', 'video_urls', 'aspect_ratio', 'resolution', 'duration'] };
  const item = { id: 'named-video', title: 'Named video', is_active: true, payload: {
    model_id: model.id, media_type: 'video', prompt: '@image_1 follows @video_1', preview_url: 'https://cdn.example.invalid/preview.jpg',
    template_video_url: 'https://cdn.example.invalid/private-motion.mp4', input_mode: 'image', min_references: 1, max_references: 1,
    parameters: { aspect_ratio: '9:16', resolution: '720p', duration: 5 },
    reference_schema: { mode: 'strict', slots: [
      { id: 'image_1', label: 'Персонаж', description: '', kind: 'image', source: 'user', required: true, order: 0 },
      { id: 'video_1', label: 'Движение', description: '', kind: 'video', source: 'admin', required: true, order: 1, url: 'https://cdn.example.invalid/private-motion.mp4' },
    ] },
  } };
  const state = await setup(page, { items: [item], models: [photoModel, model] });
  await page.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const form = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await form.getByRole('textbox', { name: 'Скрытый промпт', exact: true }).fill('@image_1 portrait');
  await form.getByRole('group', { name: 'Video1 · Движение', exact: true }).getByRole('button', { name: 'Удалить референс', exact: true }).click();
  await form.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.template_video_url).toBeUndefined();
  expect(state.writes[0].payload.reference_schema.slots).toHaveLength(1);
});

const stepPreviewPng = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=', 'base64');
const stepVideoFixtures = {
  chromium: { extension: 'webm', contentType: 'video/webm', body: readFileSync(new URL('../../../tests/fixtures/trend-preview-portrait.webm', import.meta.url)) },
  webkit: { extension: 'mp4', contentType: 'video/mp4', body: readFileSync(new URL('../../../tests/fixtures/trend-preview-portrait.mp4', import.meta.url)) },
};

function fulfillStepVideo(route, { body, contentType }) {
  const headers = { 'accept-ranges': 'bytes' };
  const range = route.request().headers().range;
  if (!range) return route.fulfill({ status: 200, contentType, headers, body });
  const match = /^bytes=(\d*)-(\d*)$/.exec(range);
  const from = match?.[1] ? Number(match[1]) : Math.max(0, body.length - Number(match?.[2]));
  const to = match?.[1] && match[2] ? Math.min(Number(match[2]), body.length - 1) : body.length - 1;
  if (!match || (!match[1] && !match[2]) || !Number.isSafeInteger(from) || !Number.isSafeInteger(to)
    || from >= body.length || to < from) {
    return route.fulfill({ status: 416, headers: { ...headers, 'content-range': 'bytes */' + body.length }, body: '' });
  }
  return route.fulfill({
    status: 206, contentType,
    headers: { ...headers, 'content-range': 'bytes ' + from + '-' + to + '/' + body.length },
    body: body.subarray(from, to + 1),
  });
}

const photoModel = {
  id: 'photo-catalog-model',
  title: 'Фото из каталога',
  family: 'photo',
  media_type: 'image',
  operation: 'text_to_image',
  known_fields: ['prompt', 'resolution', 'aspect_ratio'],
  required_fields: ['prompt'],
  price_rox: '15.00',
  ui_schema: {
    defaults: { resolution: '1024' },
    fields: [
      { name: 'resolution', label: 'Разрешение', control: 'combobox', suggestions: ['1024', '2048'] },
      { name: 'aspect_ratio', label: 'Соотношение сторон', control: 'combobox', suggestions: ['1:1', '9:16'] },
    ],
  },
};

const videoModel = {
  id: 'video-i2v-model',
  title: 'Видео из изображения',
  family: 'video',
  media_type: 'video',
  operation: 'image_to_video',
  known_fields: ['prompt', 'first_frame_url', 'duration', 'resolution'],
  required_fields: ['prompt', 'duration'],
  price_rox: '22.00',
  min_seconds: 5,
  max_seconds: 10,
  ui_schema: {
    defaults: { duration: 5 },
    fields: [
      { name: 'duration', label: 'Длительность', control: 'combobox', suggestions: [5, 10], required: true, min: 5, max: 10 },
      { name: 'resolution', label: 'Разрешение видео', control: 'combobox', suggestions: ['720p', '1080p'] },
    ],
  },
};

const invalidVideoModel = {
  ...videoModel,
  id: 'video-without-image-input',
  title: 'Видео без I2V входа',
  operation: 'text_to_video',
  known_fields: ['prompt', 'duration'],
};

function v2Payload(videoModelId = videoModel.id) {
  return {
    schema_version: 2,
    workflow_type: 'sequential_photo_video',
    description: 'Фото превращается в видео.',
    preview_url: 'https://cdn.example.invalid/workflow.jpg',
    tags: ['workflow'],
    sort_order: 5,
    usage_count: 3,
    pricing_source: 'generation_service_catalog',
    steps: [
      {
        id: 'prepare_photo',
        kind: 'image',
        title: 'Подготовить фото',
        instructions: 'Выберите фото.',
        model_id: photoModel.id,
        prompt: 'Подготовь фото @Image1',
        parameters: { resolution: '1024' },
        inputs: [{ id: 'person_photo', label: 'Ваше фото', help: 'Портрет.', type: 'image', required: true, order: 0 }],
      },
      {
        id: 'animate_photo',
        kind: 'video',
        title: 'Оживить фото',
        instructions: 'Опишите движение.',
        model_id: videoModelId,
        prompt: 'Оживи @Image1',
        parameters: { duration: 5 },
        inputs: [],
        bindings: [{ from: 'prepare_photo.output_image', to: 'first_frame_url' }],
      },
    ],
  };
}

async function setup(page, { items = [], models = [photoModel, videoModel], touch = false, waitAfterWriteList, admin = true, openManager = true, swipeVersion, routeName = 'home' } = {}) {
  const state = { items, models, writes: [], errors: [], unexpectedWrites: [], refreshAfterWrite: 0 };
  page.on('pageerror', (error) => state.errors.push(error.message));
  await page.addInitScript(({ swipeVersion }) => {
    window.__roxyTestSwipeCalls = 0;
    window.Telegram = { WebApp: {
      ...(swipeVersion ? { isVersionAtLeast: (version) => version === '7.7' && swipeVersion === '7.7', disableVerticalSwipes() { window.__roxyTestSwipeCalls++; } } : {}),
      initData: 'query_id=admin-v2&hash=test',
      initDataUnsafe: { user: { id: 777, first_name: 'Admin' } },
      ready() {}, expand() {}, close() {}, onEvent() {}, offEvent() {},
      BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
      HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
    } };
  }, { swipeVersion });
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/api/v1/me') return json({ id: 'admin', telegram_id: 777, first_name: 'Admin', is_admin: admin, balance_rox: '1000' });
    if (path === '/api/v1/onboarding') return json({ enabled: false, completed: true });
    if (path === '/api/v1/trends/manage' && request.method() === 'GET') {
      if (waitAfterWriteList && state.writes.length) {
        state.refreshAfterWrite += 1;
        await waitAfterWriteList;
      }
      return json({ items: state.items, models: state.models, limits: { max_references: 16, max_tags: 20 } });
    }
    if (path === '/api/v1/trends/manage' && request.method() === 'POST') {
      const body = request.postDataJSON();
      state.writes.push(body);
      const created = { id: `created-${state.writes.length}`, title: body.title, payload: body.payload, is_active: true };
      state.items = [created, ...state.items];
      return json(created, 201);
    }
    if (path.startsWith('/api/v1/trends/manage/') && request.method() === 'PATCH') {
      const body = request.postDataJSON();
      state.writes.push(body);
      const id = path.split('/').at(-1);
      const updated = { ...state.items.find((item) => item.id === id), title: body.title, payload: body.payload, is_active: body.is_active };
      state.items = state.items.map((item) => item.id === id ? updated : item);
      return json(updated);
    }
    if (path === '/api/v1/generations/models') return json({ models: [], families: [] });
    if (request.method() !== 'GET') state.unexpectedWrites.push(request.method() + ' ' + path);
    return json({ items: [] });
  });
  await page.goto(`/mini-app/?route=${routeName}`);
  if (!openManager) return state;
  const manageButton = page.getByRole('button', { name: 'Управлять трендами' });
  if (touch) await manageButton.tap();
  else await manageButton.click();
  return state;
}

async function openCreate(page) {
  const manager = page.getByRole('dialog', { name: 'Управление трендами' });
  await manager.getByRole('button', { name: '＋ Новый тренд', exact: true }).click();
  return page.getByRole('dialog', { name: 'Добавить тренд', exact: true });
}

test('admin creates a v2 photo-to-video recipe from catalog-driven controls', async ({ page }) => {
  const state = await setup(page);
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Портрет в движении');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByLabel('Название шага фото', { exact: true }).fill('Подготовить фото');
  await form.getByLabel('Инструкции к фото', { exact: true }).fill('Выберите фото.');
  await form.getByLabel('Промпт фото', { exact: true }).fill('Подготовь фото @Image1');
  await form.getByLabel('Название шага видео', { exact: true }).fill('Оживить фото');
  await form.getByLabel('Инструкции к видео', { exact: true }).fill('Опишите движение.');
  await form.getByLabel('Промпт видео', { exact: true }).fill('Оживи @Image1');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();

  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload).toMatchObject({
    schema_version: 2,
    workflow_type: 'sequential_photo_video',
    steps: [
      { id: 'prepare_photo', kind: 'image', model_id: photoModel.id },
      { id: 'animate_photo', kind: 'video', model_id: videoModel.id, bindings: [{ from: 'prepare_photo.output_image', to: 'first_frame_url' }] },
    ],
  });
  expect(state.writes[0].payload.steps).toHaveLength(2);
  expect(state.writes[0].payload).not.toHaveProperty('price');
  expect(state.errors).toEqual([]);
});

test('admin uploads separate images for workflow steps 1 and 2', async ({ page }) => {
  const state = await setup(page);
  let uploads = 0;
  await page.route('**/api/v1/uploads/kie', route => {
    uploads += 1;
    return route.fulfill({
      status: 201,
      contentType: 'application/json',
      body: JSON.stringify({ url: `https://cdn.example.invalid/step-${uploads}.jpg` }),
    });
  });
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Тренд с обложками шагов');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByLabel('Промпт фото', { exact: true }).fill('Подготовь фото @Image1');
  await form.getByLabel('Промпт видео', { exact: true }).fill('Оживи @Image1');

  await form.getByLabel('Загрузить фото шага 1', { exact: true }).setInputFiles({
    name: 'step-1.png', mimeType: 'image/png', buffer: Buffer.from('synthetic-step-1'),
  });
  // Both upload inputs stay disabled until the current upload completes.
  await expect(form.getByLabel('URL фото шага 1', { exact: true })).toHaveValue('https://cdn.example.invalid/step-1.jpg');
  await expect(form.getByLabel('Загрузить превью шага 2', { exact: true })).toBeEnabled();
  await form.getByLabel('Загрузить превью шага 2', { exact: true }).setInputFiles({
    name: 'step-2.png', mimeType: 'image/png', buffer: Buffer.from('synthetic-step-2'),
  });
  await expect(form.getByLabel('URL фото шага 1', { exact: true })).toHaveValue('https://cdn.example.invalid/step-1.jpg');
  await expect(form.getByLabel('URL превью шага 2', { exact: true })).toHaveValue('https://cdn.example.invalid/step-2.jpg');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();

  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.steps.map(step => step.preview_url)).toEqual([
    'https://cdn.example.invalid/step-1.jpg',
    'https://cdn.example.invalid/step-2.jpg',
  ]);
  expect(uploads).toBe(2);
  expect(state.errors).toEqual([]);
});

test('editing and duplicating a v2 recipe preserve both structural steps and metadata', async ({ page }) => {
  const original = { id: 'workflow-1', title: 'Исходный workflow', is_active: true, payload: v2Payload() };
  const state = await setup(page, { items: [original] });
  const manager = page.getByRole('dialog', { name: 'Управление трендами' });
  await manager.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const form = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await form.locator('label').filter({ hasText: 'Описание' }).locator('textarea').fill('Изменённое описание без потери шагов.');
  await form.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.steps).toEqual(original.payload.steps);
  expect(state.writes[0].payload.schema_version).toBe(2);
  expect(state.writes[0].payload.workflow_type).toBe('sequential_photo_video');

  await page.getByRole('dialog', { name: 'Управление трендами' }).getByRole('button', { name: 'Дублировать', exact: true }).click();
  const duplicate = page.getByRole('dialog', { name: 'Добавить тренд', exact: true });
  await duplicate.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(2);
  expect(state.writes[1].payload.steps).toEqual(original.payload.steps);
  expect(state.items[0].id).not.toBe(original.id);
});

test('v2 save blocks when the selected video model has no compatible image binding', async ({ page }) => {
  const state = await setup(page, { models: [photoModel, invalidVideoModel] });
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Невалидный workflow');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByLabel('Промпт фото', { exact: true }).fill('Фото @Image1');
  await form.getByLabel('Промпт видео', { exact: true }).fill('Видео @Image1');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect(form.getByRole('combobox', { name: 'Модель видео', exact: true })).toHaveValue('');
  await expect(form.getByText('В список попадают только модели с серверно подтверждённой I2V-возможностью.')).toBeVisible();
  expect(state.writes).toEqual([]);
});

test('ordinary v1 editor remains v1-shaped', async ({ page }) => {
  const state = await setup(page);
  const form = await openCreate(page);
  await expect(form.getByRole('combobox', { name: 'Тип шаблона', exact: true })).toHaveValue('legacy');
  await expect(form.getByLabel('Промпт фото', { exact: true })).toHaveCount(0);
  await form.getByLabel('Название', { exact: true }).fill('Обычный шаблон');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/legacy.jpg');
  await form.getByLabel('Скрытый промпт', { exact: true }).fill('Legacy prompt');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload).not.toHaveProperty('schema_version');
  expect(state.writes[0].payload).not.toHaveProperty('steps');
});


test('failed preview upload can retry the same file', async ({ page }) => {
  await setup(page);
  let uploads = 0;
  await page.route('**/api/v1/uploads/kie', route => {
    uploads += 1;
    return route.fulfill({ status: uploads === 1 ? 503 : 201, contentType: 'application/json', body: JSON.stringify(uploads === 1 ? { detail: 'Synthetic upload outage' } : { url: 'https://cdn.example.invalid/retried.jpg' }) });
  });
  const form = await openCreate(page);
  const input = form.getByLabel('Загрузить превью', { exact: true });
  const file = { name: 'same.png', mimeType: 'image/png', buffer: Buffer.from('synthetic-preview') };
  await input.setInputFiles(file);
  await expect.poll(() => uploads).toBe(1);
  await expect(input).toHaveValue('');
  await input.setInputFiles(file);
  await expect(form.getByLabel('URL превью', { exact: true })).toHaveValue('https://cdn.example.invalid/retried.jpg');
  expect(uploads).toBe(2);
});

test.describe('workflow step video preview', () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });

  test('step 2 video preview uploads by touch, decodes, saves and survives editing', async ({ page, browserName }) => {
    const fixture = stepVideoFixtures[browserName];
    if (!fixture) throw new Error('No step video fixture for ' + browserName);
    const photoUrl = 'https://step-preview.example.invalid/photo.png';
    const videoUrl = 'https://step-preview.example.invalid/video.' + fixture.extension;
    const videoFile = { name: 'step-2.' + fixture.extension, mimeType: fixture.contentType, buffer: fixture.body };
    await page.route('https://telegram.org/js/telegram-web-app.js*', route => route.fulfill({ contentType: 'application/javascript', body: '' }));
    await page.route('https://step-preview.example.invalid/**', route => (
      new URL(route.request().url()).pathname === '/photo.png'
        ? route.fulfill({ status: 200, contentType: 'image/png', body: stepPreviewPng })
        : fulfillStepVideo(route, fixture)
    ));
    const state = await setup(page, { touch: true });
    // WebKit's inspector flattens multipart data without the File segments.
    // Observe the actual File bytes at fetch entry, then forward the original
    // arguments and promise unchanged; this does not replace upload behavior.
    await page.evaluate(() => {
      const originalFetch = window.fetch.bind(window);
      window.__stepPreviewFileReads = [];
      window.fetch = (...args) => {
        const [input, init] = args;
        let path;
        try {
          path = new URL(input instanceof Request ? input.url : String(input), location.href).pathname;
        } catch {
          return originalFetch(...args);
        }
        if (path === '/api/v1/uploads/kie') {
          const snapshot = init?.body instanceof FormData
            ? Promise.all(Array.from(init.body.entries(), async ([field, value]) => (
              value instanceof File ? {
                field, name: value.name, type: value.type, size: value.size,
                bytes: Array.from(new Uint8Array(await value.arrayBuffer())),
              } : { field, value }
            )))
            : Promise.resolve({ error: 'Upload body is not FormData' });
          window.__stepPreviewFileReads.push(snapshot.catch(error => ({ error: String(error) })));
        }
        return originalFetch(...args);
      };
    });
    const expectedPhotoFile = {
      field: 'file', name: 'step-1.png', type: 'image/png', size: stepPreviewPng.length,
      bytes: Array.from(stepPreviewPng),
    };
    const expectedVideoFile = {
      field: 'file', name: videoFile.name, type: fixture.contentType, size: fixture.body.length,
      bytes: Array.from(fixture.body),
    };
    const uploads = [];
    await page.route('**/api/v1/uploads/kie', route => {
      const request = route.request();
      expect(request.method()).toBe('POST');
      const body = request.postDataBuffer();
      const photo = body.includes(Buffer.from('filename="step-1.png"'));
      expect(body.includes(Buffer.from(photo ? 'image/png' : fixture.contentType))).toBe(true);
      if (!photo) expect(body.includes(Buffer.from('filename="' + videoFile.name + '"'))).toBe(true);
      uploads.push(photo ? 'image' : 'video');
      return route.fulfill({
        status: 201, contentType: 'application/json',
        body: JSON.stringify({ url: photo ? photoUrl : videoUrl, mime_type: photo ? 'image/png' : fixture.contentType }),
      });
    });
    const manager = page.getByRole('dialog', { name: 'Управление трендами', exact: true });
    await manager.getByRole('button', { name: '＋ Новый тренд', exact: true }).tap();
    const form = page.getByRole('dialog', { name: 'Добавить тренд', exact: true });
    await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
    await form.getByLabel('Название', { exact: true }).fill('Тренд с видео второго шага');
    await form.getByLabel('URL превью', { exact: true }).fill(photoUrl);
    await form.getByLabel('Промпт фото', { exact: true }).fill('Подготовь фото @Image1');
    await form.getByLabel('Промпт видео', { exact: true }).fill('Оживи @Image1');
    const photoStep = form.locator('.inline-trend-workflow-step').nth(0);
    const videoStep = form.locator('.inline-trend-workflow-step').nth(1);
    const photoInput = photoStep.locator('input[type=file]');
    const videoInput = videoStep.locator('input[type=file]');
    await expect(photoInput).toHaveAttribute('accept', 'image/*');

    // The native filter and application validation must both keep Step 1 photo-only.
    let chooser = page.waitForEvent('filechooser');
    await photoInput.tap();
    await (await chooser).setFiles(videoFile);
    await expect(form.getByRole('alert')).toContainText('изображение');
    expect(uploads).toEqual([]);
    expect(await page.evaluate(() => window.__stepPreviewFileReads.length)).toBe(0);
    chooser = page.waitForEvent('filechooser');
    await photoInput.tap();
    await (await chooser).setFiles({ name: 'step-1.png', mimeType: 'image/png', buffer: stepPreviewPng });
    await expect(photoStep.locator('input[type=url]')).toHaveValue(photoUrl);
    await expect.poll(() => photoStep.locator('img').evaluate(node => node.complete && node.naturalWidth > 0)).toBe(true);
    expect(await page.evaluate(() => Promise.all(window.__stepPreviewFileReads))).toEqual([[expectedPhotoFile]]);
    await expect(videoInput).toBeEnabled();
    await expect(videoInput).toHaveAttribute('accept', /video\/\*/);

    chooser = page.waitForEvent('filechooser');
    await videoInput.tap();
    await (await chooser).setFiles(videoFile);
    await expect(videoStep.locator('input[type=url]')).toHaveValue(videoUrl);
    const preview = videoStep.locator('video');
    await preview.scrollIntoViewIfNeeded();
    await expect(preview).toBeVisible();
    await expect(preview).toHaveAttribute('src', videoUrl);
    await expect.poll(() => preview.evaluate(node => ({
      loaded: node.readyState >= 1, width: node.videoWidth, height: node.videoHeight, error: node.error?.code || null,
    }))).toEqual({ loaded: true, width: 32, height: 96, error: null });
    expect(await page.evaluate(() => Promise.all(window.__stepPreviewFileReads))).toEqual([[expectedPhotoFile], [expectedVideoFile]]);
    await expect(form.getByRole('alert')).toHaveCount(0);
    await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).tap();
    await expect.poll(() => state.writes.length).toBe(1);
    expect(state.writes[0].payload.steps.map(step => step.preview_url)).toEqual([photoUrl, videoUrl]);
    expect(state.writes[0].payload.steps[1].bindings).toEqual([{ from: 'prepare_photo.output_image', to: 'first_frame_url' }]);
    await expect(form).toHaveCount(0);

    await manager.getByRole('button', { name: 'Редактировать', exact: true }).tap();
    const editor = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
    const savedStep = editor.locator('.inline-trend-workflow-step').nth(1);
    await expect(savedStep.locator('input[type=url]')).toHaveValue(videoUrl);
    await savedStep.locator('video').scrollIntoViewIfNeeded();
    await expect(savedStep.locator('video')).toHaveAttribute('src', videoUrl);
    await expect.poll(() => savedStep.locator('video').evaluate(node => node.readyState >= 1 && node.videoWidth > 0 && !node.error)).toBe(true);
    await editor.getByLabel('Название', { exact: true }).fill('Тренд с видео после редактирования');
    await editor.getByRole('button', { name: 'Сохранить', exact: true }).tap();
    await expect.poll(() => state.writes.length).toBe(2);
    expect(state.writes[1].payload.steps).toEqual(state.writes[0].payload.steps);
    expect(uploads).toEqual(['image', 'video']);
    expect(state.unexpectedWrites).toEqual([]);
    expect(state.errors).toEqual([]);
  });
});


test('workflow admin clears the old automatic format and requires an explicit selection', async ({ page }) => {
  const legacyPhotoModel = structuredClone(photoModel);
  legacyPhotoModel.ui_schema.defaults.aspect_ratio = 'AUTO';
  legacyPhotoModel.ui_schema.fields.find((field) => field.name === 'aspect_ratio').suggestions.unshift('auto');
  const state = await setup(page, { models: [legacyPhotoModel, videoModel] });
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Явный формат');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByLabel('Промпт фото', { exact: true }).fill('Подготовь фото @Image1');
  await form.getByLabel('Промпт видео', { exact: true }).fill('Оживи @Image1');
  const ratio = form.getByLabel('Соотношение сторон');
  await expect(ratio).toHaveValue('');
  await expect(ratio.locator('option')).toHaveText(['Выберите', '1:1', '9:16']);
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect(form.getByRole('alert')).toContainText('Выберите соотношение сторон');
  expect(state.writes).toEqual([]);
  await ratio.selectOption('9:16');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.steps[0].parameters.aspect_ratio).toBe('9:16');
});

test('pasted prompt exposes photo references and personalization before saving', async ({ page }) => {
  const state = await setup(page, { models: [{ ...photoModel, known_fields: [...photoModel.known_fields, 'image_input'], reference_capacity: 8 }, videoModel] });
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Стрелец для мужчин');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true }).fill('Рост {{height}}, вес {{weight}}, знак {{zodiac}}, сезон {{season}}. Лицо @Image1. Автомобиль @Image2 необязателен. Одежда @Image3 необязательна.');
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @Image1');
  const fields = form.locator('.inline-trend-workflow-input');
  await expect(fields).toHaveCount(7);
  const photos = fields.filter({ has: page.locator('select option[value="image"]:checked') });
  await expect(photos).toHaveCount(3);
  await expect(photos.nth(0).getByRole('checkbox')).toBeChecked();
  await expect(photos.nth(1).getByRole('checkbox')).not.toBeChecked();
  await expect(photos.nth(2).getByRole('checkbox')).not.toBeChecked();
  const height = fields.filter({ has: page.locator('input[value="height"]') });
  await height.getByLabel('Метка', { exact: true }).fill('Рост, см');
  await height.getByRole('combobox', { name: 'Содержимое поля', exact: true }).selectOption('number');
  const zodiac = fields.filter({ has: page.locator('input[value="zodiac"]') });
  await zodiac.getByLabel('Метка', { exact: true }).fill('Знак зодиака');
  await zodiac.getByRole('combobox', { name: 'Содержимое поля', exact: true }).selectOption('select');
  await zodiac.getByLabel('Варианты через запятую', { exact: true }).fill('Стрелец, Овен');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  const inputs = state.writes[0].payload.steps[0].inputs;
  expect(inputs.filter(input => input.type === 'image')).toHaveLength(3);
  expect(inputs.find(input => input.id === 'height')).toMatchObject({ label: 'Рост, см', type: 'number' });
  expect(inputs.find(input => input.id === 'zodiac')).toMatchObject({ label: 'Знак зодиака', type: 'select', options: ['Стрелец', 'Овен'] });
  expect(inputs.map(input => input.order)).toEqual([0, 1, 2, 3, 4, 5, 6]);
  expect(state.errors).toEqual([]);
});

test('invalid photo numbering and excess video references receive Russian guidance without a write', async ({ page }) => {
  const state = await setup(page);
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Проверка фото');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true }).fill('Лицо @Image1, одежда @Image3');
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @Image1');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect(form.getByRole('alert')).toContainText('по порядку');
  expect(state.writes).toEqual([]);
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true }).fill('Лицо @Image1');
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @Image1 и @Image2');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect(form.getByRole('alert')).toContainText('только готовое фото');
  expect(state.writes).toEqual([]);
});

test('photo capacity is checked before adding fields or sending the recipe', async ({ page }) => {
  const state = await setup(page, { models: [{ ...photoModel, reference_capacity: 1 }, videoModel] });
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Проверка лимита');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true }).fill('Лицо @Image1, автомобиль @Image2');
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @Image1');
  await expect(form.locator('.inline-trend-workflow-input')).toHaveCount(1);
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect(form.getByRole('alert')).toContainText('не более 1 фото');
  expect(state.writes).toEqual([]);
});

test('referenced fields cannot be deleted and spaced scalar keys stay editable', async ({ page }) => {
  const state = await setup(page);
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Устойчивые поля');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true }).fill('Лицо @Image1, машина @Image2, одежда @Image3. Рост {{ height }}.');
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @Image1');
  const fields = form.locator('.inline-trend-workflow-input');
  await expect(fields).toHaveCount(4);
  const middle = fields.nth(1);
  await middle.getByLabel('Метка', { exact: true }).fill('Автомобиль');
  await expect(middle.getByRole('button', { name: 'Удалить поле', exact: true })).toBeDisabled();
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.steps[0].inputs.map(input => input.id)).toEqual(['person_photo', 'photo_2', 'photo_3', 'height']);
  expect(state.writes[0].payload.steps[0].inputs[1].label).toBe('Автомобиль');
});

test('required photo without a prompt role blocks publication', async ({ page }) => {
  const state = await setup(page);
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('Роли обязательных фото');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/workflow.jpg');
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true }).fill('Лицо @Image1, одежда @Image2.');
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @Image1');
  const second = form.locator('.inline-trend-workflow-input').nth(1);
  await second.getByRole('checkbox').check();
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true }).fill('Лицо @Image1.');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect(form.getByRole('alert')).toContainText('обязательного фото');
  expect(state.writes).toEqual([]);
});

test('workflow admin saves 17 text placeholders alongside a photo without an arbitrary field cap', async ({ page }) => {
  const state = await setup(page);
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  await form.getByLabel('Название', { exact: true }).fill('СКОРПИОН');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/scorpion.jpg');
  const fields = Array.from({ length: 17 }, (_, index) => `{{field_${index + 1}}}`).join(' ');
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true }).fill(`Человек @image_1. ${fields}`);
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @image_1');
  await expect(form.locator('.inline-trend-workflow-input')).toHaveCount(18);
  await expect(form.getByRole('button', { name: '＋ Добавить поле' })).toBeEnabled();
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.steps[0].inputs).toHaveLength(18);
  expect(state.writes[0].payload.steps[0].inputs.at(-1).id).toBe('field_17');
  expect(state.writes[0].payload.steps[0].inputs[0]).toMatchObject({ type: 'image', required: true });
  expect(state.errors).toEqual([]);
});


test('admin repairs a mistyped photo slot and configures numeric height and weight without duplicates', async ({ page }) => {
  const payload = v2Payload();
  payload.steps[0].inputs = [{
    id: 'person_photo', label: 'Рост', help: 'Рост', type: 'number', required: true, order: 0,
  }];
  const state = await setup(page, { items: [{ id: 'broken-person-photo', title: 'Скорпион', is_active: true, payload }] });
  const manager = page.getByRole('dialog', { name: 'Управление трендами' });
  await manager.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const form = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  const presets = form.getByRole('group', { name: 'Готовые поля пользователя' });
  const fields = form.locator('.inline-trend-workflow-input');
  const photo = fields.filter({ has: page.locator('input[value="person_photo"]') });
  await expect(photo.getByRole('combobox', { name: 'Содержимое поля' })).toHaveValue('number');
  await form.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect(form.getByRole('alert')).toContainText('Исправить фото');
  expect(state.writes).toEqual([]);
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true })
    .fill('Сохрани внешность с @Image1. Рост {{height}} см. Вес {{weight}} кг.');
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @Image1');
  await expect(fields).toHaveCount(3); // Must not synthesize an extra photo slot before repair.
  await presets.getByRole('button', { name: 'Исправить фото' }).click();
  await expect(photo.getByRole('combobox', { name: 'Содержимое поля' })).toHaveValue('image');
  await expect(photo.getByRole('combobox', { name: 'Содержимое поля' })).toBeDisabled();
  await expect(photo.getByLabel('Метка', { exact: true })).toHaveValue('Ваше фото');


  await presets.getByRole('button', { name: 'Настроить рост' }).click();
  await presets.getByRole('button', { name: 'Настроить вес' }).click();
  const height = fields.filter({ has: page.locator('input[value="height"]') });
  const weight = fields.filter({ has: page.locator('input[value="weight"]') });
  await expect(height.getByRole('combobox', { name: 'Содержимое поля' })).toHaveValue('number');
  await expect(weight.getByRole('combobox', { name: 'Содержимое поля' })).toHaveValue('number');
  await expect(height.getByLabel('Метка', { exact: true })).toHaveValue('Рост (см)');
  await expect(weight.getByLabel('Метка', { exact: true })).toHaveValue('Вес (кг)');
  await expect(presets.getByRole('button', { name: 'Рост настроен' })).toBeDisabled();
  await expect(presets.getByRole('button', { name: 'Вес настроен' })).toBeDisabled();
  await height.getByLabel('Метка', { exact: true }).fill('Ваш рост, см');
  await form.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.steps[0].inputs).toMatchObject([
    { id: 'person_photo', label: 'Ваше фото', type: 'image', required: true, order: 0 },
    { id: 'height', label: 'Ваш рост, см', type: 'number', required: true, order: 1 },
    { id: 'weight', label: 'Вес (кг)', type: 'number', required: true, order: 2 },
  ]);
  expect(state.writes[0].payload.steps[0].prompt).toContain('{{weight}}');
  expect(state.writes[0].payload.steps[0].prompt).toContain('@Image1');
  expect(state.errors).toEqual([]);

  await manager.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const reopened = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await expect(reopened.locator('.inline-trend-workflow-input')).toHaveCount(3);
  await expect(reopened.locator('.inline-trend-workflow-input').filter({ has: page.locator('input[value="height"]') })
    .getByLabel('Метка', { exact: true })).toHaveValue('Ваш рост, см');
});

test('new workflow can add height and weight using presets before the prompt is written', async ({ page }) => {
  const state = await setup(page);
  const form = await openCreate(page);
  await form.getByRole('combobox', { name: 'Тип шаблона', exact: true }).selectOption('sequential_photo_video');
  const presets = form.getByRole('group', { name: 'Готовые поля пользователя' });
  await expect(presets.getByRole('button', { name: 'Фото настроено' })).toBeDisabled();
  await presets.getByRole('button', { name: 'Добавить рост' }).click();
  await presets.getByRole('button', { name: 'Добавить вес' }).click();
  await expect(form.locator('.inline-trend-workflow-input')).toHaveCount(3);
  await form.getByLabel('Название', { exact: true }).fill('Портрет с параметрами');
  await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/preset.jpg');
  await form.getByRole('textbox', { name: 'Промпт фото', exact: true })
    .fill('Человек с @Image1, рост {{height}} см, вес {{weight}} кг');
  await form.getByRole('textbox', { name: 'Промпт видео', exact: true }).fill('Оживи @Image1');
  await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].payload.steps[0].inputs.map(({ id, type }) => [id, type])).toEqual([
    ['person_photo', 'image'], ['height', 'number'], ['weight', 'number'],
  ]);
  expect(state.errors).toEqual([]);
});



test('saved trend cannot reopen a stale draft while the manager refresh is delayed', async ({ page }) => {
  let releaseRefresh;
  const waitAfterWriteList = new Promise(resolve => { releaseRefresh = resolve; });
  const payload = v2Payload();
  const state = await setup(page, {
    items: [{ id: 'slow-refresh-trend', title: 'Скорпион', is_active: true, payload }],
    waitAfterWriteList,
  });
  const manager = page.getByRole('dialog', { name: 'Управление трендами' });
  await manager.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const form = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await form.locator('label').filter({ hasText: 'Описание' }).locator('textarea').fill('Новая версия тренда');
  await form.getByRole('button', { name: 'Сохранить', exact: true }).click();
  try {
    await expect.poll(() => state.refreshAfterWrite).toBeGreaterThan(0);
    await expect(form).toBeVisible();
    await expect(form.getByRole('button', { name: 'Сохраняю…' })).toBeDisabled();
  } finally {
    releaseRefresh();
  }
  await expect(form).not.toBeVisible();
  await manager.getByRole('button', { name: 'Редактировать', exact: true }).click();
  await expect(form.locator('label').filter({ hasText: 'Описание' }).locator('textarea')).toHaveValue('Новая версия тренда');
  expect(state.writes).toHaveLength(1);
  expect(state.errors).toEqual([]);
});


test('admin searches active and hidden trends by title and edits the matching workflow', async ({ page }) => {
  const first = { id: 'search-1', title: 'Киношный портрет', is_active: true, payload: v2Payload() };
  const second = { id: 'search-2', title: 'Летний портрет', is_active: false, payload: v2Payload() };
  const state = await setup(page, { items: [first, second] });
  const manager = page.getByRole('dialog', { name: 'Управление трендами' });
  const search = manager.getByLabel('Поиск по названию');
  await search.fill('  ЛЕТНИЙ ');
  await expect(manager.locator('.inline-trend-admin-card')).toHaveCount(1);
  await expect(manager.locator('.inline-trend-admin-card')).toContainText(second.title);
  await manager.getByLabel('Видимость').selectOption('active');
  await expect(manager.getByText('Тренды не найдены.')).toBeVisible();
  await manager.getByLabel('Видимость').selectOption('all');
  await manager.getByRole('button', { name: 'Редактировать', exact: true }).click();
  const editor = page.getByRole('dialog', { name: 'Редактировать тренд', exact: true });
  await editor.getByLabel('Название', { exact: true }).fill('Летний новый');
  await editor.getByLabel('Промпт фото', { exact: true }).fill('Новый портрет @Image1');
  await editor.getByLabel('Промпт видео', { exact: true }).fill('Новое движение @Image1');
  await editor.getByRole('button', { name: 'Сохранить', exact: true }).click();
  await expect.poll(() => state.writes.length).toBe(1);
  expect(state.writes[0].title).toBe('Летний новый');
  expect(state.writes[0].payload.steps.map(step => step.prompt)).toEqual(['Новый портрет @Image1','Новое движение @Image1']);
  expect(state.writes[0].is_active).toBe(false);
  expect(state.writes[0].payload.steps[1].bindings).toEqual(second.payload.steps[1].bindings);
});


for (const routeName of ['home', 'catalog']) {
  test(`admin creates a trend in one click below live trends from ${routeName} entry`, async ({ page }) => {
    const state = await setup(page, { openManager: false, routeName, swipeVersion: '7.7' });
    // Legacy catalog entry is intentionally canonicalized to Home by the app.
    await expect(page).toHaveURL(/[?&]route=home(?:&|$)/);
    const rail = page.locator('#roxy-home-live-trends');
    const quick = rail.getByRole('button', { name: 'Добавить тренд', exact: true });
    await expect(quick).toBeVisible();
    const folders = page.locator('#roxy-home-trend-folders');
    // Folder creation's legacy programmatic selector must never resolve to quick-add.
    await expect(page.locator('.inline-trend-add-button')).toHaveCount(1);
    await expect(page.locator('.inline-trend-add-button')).toHaveAttribute('aria-label', 'Управлять трендами');
    await expect(quick).not.toHaveClass(/(?:^|\s)inline-trend-add-button(?:\s|$)/);
    await expect(folders).toBeAttached();
    expect(await rail.evaluate((el, folderId) => Boolean(el.compareDocumentPosition(document.getElementById(folderId)) & Node.DOCUMENT_POSITION_FOLLOWING), 'roxy-home-trend-folders')).toBe(true);
    await expect.poll(() => page.evaluate(() => window.__roxyTestSwipeCalls)).toBeGreaterThan(0);
    // Previous folder actions must not override hashtag-based global creation.
    await page.evaluate(() => document.documentElement.setAttribute('data-roxy-trend-collection-target', 'old-folder'));
    await quick.click();
    const form = page.getByRole('dialog', { name: 'Добавить тренд', exact: true });
    await expect(form).toBeVisible();
    await expect(form.getByLabel('Модель', { exact: true }).locator('option[value="' + photoModel.id + '"]')).toHaveCount(1);
    await form.getByLabel('Модель', { exact: true }).selectOption(photoModel.id);
    await form.getByLabel('Название', { exact: true }).fill('Новогодний портрет');
    await form.getByLabel('URL превью', { exact: true }).fill('https://cdn.example.invalid/quick.jpg');
    await form.getByLabel('Скрытый промпт', { exact: true }).fill('Зимний портрет');
    await form.getByLabel('Теги', { exact: true }).fill('#НГ');
    await form.getByRole('button', { name: 'Опубликовать тренд', exact: true }).click();
    await expect.poll(() => state.writes.length).toBe(1);
    expect(state.writes[0].payload.tags).toContain('нг');
    expect(state.unexpectedWrites).toEqual([]);
    expect(state.errors).toEqual([]);
  });
}

test('ordinary user has no quick trend creation and older Telegram keeps working', async ({ page }) => {
  const state = await setup(page, { openManager: false, admin: false, swipeVersion: '7.6' });
  await expect(page.locator('#roxy-home-live-trends .live-trend-section')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Добавить тренд', exact: true })).toHaveCount(0);
  expect(await page.evaluate(() => window.__roxyTestSwipeCalls)).toBe(0);
  expect(state.errors).toEqual([]);
});

test('missing vertical swipe API does not break Mini App startup', async ({ page }) => {
  const state = await setup(page, { openManager: false });
  await expect(page.locator('.home-screen')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Добавить тренд', exact: true })).toBeVisible();
  expect(await page.evaluate(() => window.__roxyTestSwipeCalls)).toBe(0);
  expect(state.errors).toEqual([]);
});
