import { expect, test } from '@playwright/test';

const ID = '12345678-1234-4234-8234-123456789abc';
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII=', 'base64');
const slots = ['Персонаж', 'Одежда', 'Автомобиль', 'Фон'].map((label, order) => ({
  id: `image_${order + 1}`, label, description: `Фото: ${label}`, kind: 'image', source: 'user', order, required: true,
}));

async function setup(page, schema = { mode: 'strict', slots }, overrides = {}) {
  const state = { runs: [], uploads: 0, errors: [] };
  page.on('pageerror', e => state.errors.push(e.message));
  await page.addInitScript(() => {
    window.Telegram = { WebApp: {
      initData: 'query_id=named&hash=test', initDataUnsafe: { user: { id: 777, first_name: 'QA' } },
      ready() {}, expand() {}, onEvent() {}, offEvent() {},
      BackButton: { show() {}, hide() {}, onClick() {}, offClick() {} },
      HapticFeedback: { impactOccurred() {}, notificationOccurred() {}, selectionChanged() {} },
    } };
  });
  await page.route('**/api/v1/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === `/api/v1/trends/${ID}/run`) { state.runs.push(req.postDataJSON()); return json({ detail: 'Проверка без платного запуска' }, 422); }
    if (path === '/api/v1/uploads/kie') {
      state.uploads++;
      return json({ url: `https://cdn.example/ref-${state.uploads}.png`, reference: { kind: 'image' }, probe_status: 'ready' });
    }
    if (path === `/api/v1/trends/${ID}`) return json({
      id: ID, title: 'Именные референсы', media_type: 'image', cost_rox: '25',
      reference_schema: schema, reference_requirements: { image: { min: 4, max: 4 } },
      user_fields: [{ key: 'Возраст', label: 'Возраст', type: 'number', required: true }],
      ...overrides,
    });
    if (path === '/api/v1/me') return json({ id: 'viewer', telegram_id: 777, first_name: 'QA', balance_rox: '100' });
    if (path === '/api/v1/onboarding') return json({ enabled: false, completed: true });
    return json({ items: [], has_more: false });
  });
  return state;
}

test('four named slots retain identity on replace/delete and require personal fields', async ({ page }) => {
  await page.setViewportSize({ width: 393, height: 852 });
  const state = await setup(page);
  await page.goto(`/mini-app/trend/?id=${ID}`);
  const run = page.getByRole('button', { name: 'Сгенерировать · 25 ROX' });
  await expect(page.getByRole('group', { name: 'Image1 · Персонаж' })).toBeVisible();
  await expect(page.locator('input[type=file]')).toHaveCount(4);
  await expect(run).toBeDisabled();
  for (const index of [3, 0, 2, 1]) {
    await page.getByLabel(`Загрузить ${slots[index].label}`, { exact: true }).setInputFiles({ name: `${index}.png`, mimeType: 'image/png', buffer: png });
    await expect(page.getByRole('status').filter({ hasText: /из 4/ })).toHaveText(`${[3, 0, 2, 1].indexOf(index) + 1} из 4`);
  }
  await expect(run).toBeDisabled();
  await page.getByLabel('Возраст', { exact: false }).fill('25');
  await expect(run).toBeEnabled();
  await page.getByRole('button', { name: 'Удалить Одежда', exact: true }).click();
  await expect(run).toBeDisabled();
  await page.getByLabel('Загрузить Одежда', { exact: true }).setInputFiles({ name: 'replacement.png', mimeType: 'image/png', buffer: png });
  await expect(run).toBeEnabled();
  await run.click();
  await expect.poll(() => state.runs.length).toBe(1);
  expect(state.runs[0].reference_inputs).toEqual([
    { slot_id: 'image_1', kind: 'image', url: 'https://cdn.example/ref-2.png' },
    { slot_id: 'image_2', kind: 'image', url: 'https://cdn.example/ref-5.png' },
    { slot_id: 'image_3', kind: 'image', url: 'https://cdn.example/ref-3.png' },
    { slot_id: 'image_4', kind: 'image', url: 'https://cdn.example/ref-1.png' },
  ]);
  expect(state.runs[0].reference_urls).toEqual([]);
  expect(state.errors).toEqual([]);
  await page.screenshot({ path: 'test-results/named-reference-slots-mobile.png', fullPage: true });
});

test('optional named WAN image removes 4K and submits an eligible resolution', async ({ page }) => {
  const state = await setup(page, { mode: 'range', slots: [{ ...slots[0], required: false }] }, {
    reference_requirements: { image: { min: 0, max: 1 } }, user_fields: [],
    quality_options: [
      { value: '1K', label: '1K', cost_rox: '25' },
      { value: '2K', label: '2K', cost_rox: '25', default: true },
      { value: '4K', label: '4K', cost_rox: '25', requires_no_image_references: true },
    ],
  });
  await page.goto(`/mini-app/trend/?id=${ID}`);
  const high = page.getByRole('radio', { name: /^4K/ });
  await high.click();
  await expect(high).toHaveAttribute('aria-checked', 'true');
  await page.getByLabel('Загрузить Персонаж', { exact: true }).setInputFiles({ name: 'wan.png', mimeType: 'image/png', buffer: png });
  await expect(high).toHaveCount(0);
  await expect(page.getByRole('radio', { name: /^2K/ })).toHaveAttribute('aria-checked', 'true');
  await page.getByRole('button', { name: 'Удалить Персонаж' }).click();
  await expect(high).toBeVisible();
  await high.click();
  await page.getByLabel('Загрузить Персонаж', { exact: true }).setInputFiles({ name: 'wan.png', mimeType: 'image/png', buffer: png });
  await expect(high).toHaveCount(0);
  await page.getByRole('button', { name: 'Сгенерировать · 25 ROX' }).click();
  await expect.poll(() => state.runs.length).toBe(1);
  expect(state.runs[0].resolution).toBe('2K');
  expect(state.runs[0].reference_inputs).toEqual([{ slot_id: 'image_1', kind: 'image', url: 'https://cdn.example/ref-2.png' }]);
  expect(state.errors).toEqual([]);
});


test('license plate fields select the correct keyboard and send uppercase letters and digits', async ({ page }) => {
  await page.setViewportSize({ width: 393, height: 852 });
  const labels = ['Первая буква номера', 'Три цифры номера', 'Последние две буквы номера', 'Код региона'];
  const state = await setup(page, null, {
    reference_requirements: { image: { min: 0, max: 0 } },
    user_fields: labels.map((label, index) => ({ key: label, label, type: index % 2 ? 'number' : 'text', required: true })),
  });
  await page.goto(`/mini-app/trend/?id=${ID}`);
  const run = page.getByRole('button', { name: 'Сгенерировать · 25 ROX' });
  await expect(run).toBeDisabled();
  const inputs = labels.map(label => page.getByLabel(label, { exact: false }));
  for (const [index, input] of inputs.entries()) {
    await expect(input).toHaveAttribute('inputmode', index % 2 ? 'numeric' : 'text');
  }
  await inputs[0].fill('а');
  await inputs[1].fill('0a07');
  await inputs[2].fill('bк');
  await inputs[3].fill('0-77');
  for (const [index, expected] of ['А', '007', 'BК', '077'].entries()) {
    await expect(inputs[index]).toHaveValue(expected);
  }
  await expect(run).toBeEnabled();
  await run.click();
  await expect.poll(() => state.runs.length).toBe(1);
  expect(state.runs[0].user_values).toEqual(Object.fromEntries(labels.map((label, i) => [label, ['А', '007', 'BК', '077'][i]])));
  expect(state.errors).toEqual([]);
});


test('personalized plate inputs stay readable, tappable and contained on compact phones', async ({ page }) => {
  const labels = ['Первая буква номера', 'Три цифры номера', 'Последние две буквы номера', 'Код региона'];
  await page.setViewportSize({ width: 320, height: 568 });
  await setup(page, null, {
    reference_requirements: { image: { min: 0, max: 0 } },
    user_fields: labels.map((label, index) => ({ key: label, label, type: index % 2 ? 'number' : 'text', required: true })),
  });
  await page.goto(`/mini-app/trend/?id=${ID}`);
  const section = page.getByRole('region', { name: 'Персонализируйте шаблон' });
  await expect(section).toBeVisible();
  for (const width of [320, 393, 834]) {
    await page.setViewportSize({ width, height: 852 });
    await expect.poll(() => section.evaluate(el => {
      const area = el.getBoundingClientRect();
      return area.width > 0 && area.x >= 0 && area.right <= window.innerWidth + 1
        && document.documentElement.scrollWidth <= window.innerWidth + 1
        && [...el.querySelectorAll('input')].every(input => {
          const rect = input.getBoundingClientRect(), style = getComputedStyle(input);
          return rect.width >= 90 && rect.height >= 44 && parseFloat(style.fontSize) >= 16
            && rect.x >= area.x && rect.right <= area.right + 1;
        });
    })).toBe(true);
    for (const [index, label] of labels.entries()) {
      const input = section.getByRole('textbox', { name: label, exact: true });
      await expect(input).toHaveAttribute('aria-required', 'true');
      await expect(input).toHaveAttribute('inputmode', index % 2 ? 'numeric' : 'text');
    }
  }
  await page.setViewportSize({ width: 393, height: 852 });
  await expect.poll(() => section.evaluate(el => {
    const rects = [...el.querySelectorAll('input')].map(input => input.getBoundingClientRect());
    return rects[0].x < rects[1].x && Math.abs(rects[0].y - rects[1].y) <= 1
      && rects[2].x < rects[3].x && Math.abs(rects[2].y - rects[3].y) <= 1
      && rects[2].y > rects[0].bottom;
  })).toBe(true);
  await section.screenshot({ path: 'test-results/personalized-plate-layout-mobile.png' });
});

test('personalized generic labels, suffixes and validation are associated with their inputs', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  const label = 'Очень длинное название пользовательского параметра';
  await setup(page, null, {
    reference_requirements: { image: { min: 0, max: 0 } },
    user_fields: [{ key: 'amount', label, type: 'number', required: true, suffix: 'сантиметров' }],
  });
  await page.goto(`/mini-app/trend/?id=${ID}`);
  const section = page.getByRole('region', { name: 'Персонализируйте шаблон' });
  const input = section.getByRole('textbox', { name: label, exact: true });
  await expect(input).toHaveAccessibleDescription('сантиметров');
  await input.fill('-');
  await expect(input).toHaveAttribute('aria-invalid', 'true');
  await expect(input).toHaveAccessibleDescription(/сантиметров.*Проверьте значение поля/);
  await expect(page.getByRole('button', { name: 'Сгенерировать · 25 ROX' })).toBeDisabled();
  await input.fill('170');
  await expect(input).toHaveAttribute('aria-invalid', 'false');
  await expect(page.getByRole('button', { name: 'Сгенерировать · 25 ROX' })).toBeEnabled();
  await expect.poll(() => section.evaluate(el => {
    const area = el.getBoundingClientRect();
    return [...el.querySelectorAll('input, label, small, span')].every(node => {
      const r = node.getBoundingClientRect();
      return r.left >= area.left - 1 && r.right <= area.right + 1;
    });
  })).toBe(true);
});
