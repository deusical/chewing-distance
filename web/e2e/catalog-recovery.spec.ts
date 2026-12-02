import AxeBuilder from '@axe-core/playwright';
import { test, expect } from './support/test';

const indexPath = '**/__fixture_data/catalog.json';
const collectionsPath = '**/__fixture_data/collections.json';

test('loading and retry preserve the requested view and do not offer false search results', async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  let indexRequests = 0;
  let collectionRequests = 0;
  await page.route(collectionsPath, route => { collectionRequests++; return route.continue(); });
  await page.route(indexPath, async route => {
    if (++indexRequests === 1) {
      await gate;
      await route.fulfill({ status: 503, contentType: 'application/json', body: '{}' });
    } else await route.continue();
  });
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=7', { waitUntil: 'domcontentloaded' });
  const search = page.getByRole('button', { name: 'Find a place' });
  try {
    await expect(page.getByRole('heading', { name: 'Loading places…' })).toBeVisible();
    await expect(search).toBeDisabled();
    await page.keyboard.press('Control+k');
    await expect(page.getByRole('dialog', { name: 'Find a place' })).toHaveCount(0);
  } finally { release(); }
  await expect(page.getByRole('alert')).toContainText("Couldn't load places");
  await expect(page.getByRole('alert')).toContainText('503');
  await expect(search).toBeDisabled();
  await page.getByRole('button', { name: 'Retry loading places' }).click();
  await expect(page.locator('.leaflet-container')).toBeVisible();
  await expect(page).toHaveTitle('Fixture Positive — Chewing Distance');
  const query = new URL(page.url()).searchParams;
  expect(query.get('site')).toBe('fixture_positive');
  expect(query.get('mins')).toBe('7');
  await expect(search).toBeEnabled();
  expect(indexRequests).toBe(2);
  expect(collectionRequests).toBe(1);
  await search.click();
  const dialog = page.getByRole('dialog', { name: 'Find a place' });
  await expect(dialog).toBeVisible();
  await dialog.getByRole('textbox', { name: 'Search places' }).fill('Fixture Technology');
  await expect(dialog.getByText('Fixture Technology', { exact: true })).toBeVisible();
});

test('malformed catalog on narrow screen can recover without a page reload', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.addInitScript(() => localStorage.setItem('cd_theme', 'light'));
  let requests = 0;
  await page.route(collectionsPath, async route => {
    if (++requests === 1) return route.fulfill({ contentType: 'application/json', body: '{"collections":[null]}' });
    const response = await route.fetch();
    const manifest = await response.json();
    manifest.collections = manifest.collections.filter((col: { id: string }) => col.id === 'tech_campuses');
    for (const col of manifest.collections) delete col.slices;
    return route.fulfill({ response, json: manifest });
  });
  await page.goto('/?view=rankings&col=tech_campuses');
  await expect(page.getByRole('alert')).toContainText('valid manifest');
  const retry = page.getByRole('button', { name: 'Retry loading places' });
  await expect(retry).toBeInViewport();
  const violations = await new AxeBuilder({ page }).withTags(['wcag2a','wcag2aa','wcag21a','wcag21aa']).analyze();
  expect(violations.violations.map(v => ({ id: v.id, nodes: v.nodes.map(n => n.target) }))).toEqual([]);
  await retry.focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('.rankings-table-scroll tbody tr').filter({ hasText: 'Fixture Technology' })).toBeVisible();
  expect(new URL(page.url()).searchParams.get('col')).toBe('tech_campuses');
  expect(requests).toBe(2);
  await page.getByRole('button', { name: 'Find a place' }).click();
  const dialog = page.getByRole('dialog', { name: 'Find a place' });
  await dialog.getByRole('textbox', { name: 'Search places' }).fill('Fixture North');
  await expect(dialog.getByText('Fixture North', { exact: true })).toBeVisible();
});

test('a missing place link offers discovery without fetching an unlisted bundle', async ({ page }) => {
  const unlisted: string[] = [];
  page.on('request', request => { if (request.url().includes('/sites/no_such_place')) unlisted.push(request.url()); });
  await page.goto('/?view=map&site=no_such_place');
  await expect(page.getByRole('heading', { name: 'Place not in catalog' })).toBeVisible();
  expect(new URL(page.url()).searchParams.get('site')).toBe('no_such_place');
  expect(unlisted).toEqual([]);
  await page.getByRole('button', { name: 'Find another place' }).click();
  const dialog = page.getByRole('dialog', { name: 'Find a place' });
  await dialog.getByRole('textbox', { name: 'Search places' }).fill('Fixture North');
  await dialog.getByRole('textbox', { name: 'Search places' }).press('Enter');
  await expect(page).toHaveTitle('Fixture North — Chewing Distance');
  await expect(page.locator('.leaflet-container')).toBeVisible();
  expect(unlisted).toEqual([]);
});

test('category data failure is contextual and can be retried', async ({ page }) => {
  let requests = 0;
  await page.route('**/metrics_arrivals.json', route => route.fulfill({ status: 404, contentType: 'application/json', body: '{}' }));
  await page.route('**/metrics_groups.json', route => {
    requests++;
    if (requests === 1) return route.fulfill({ status: 503, contentType: 'application/json', body: '{}' });
    if (requests === 2) return route.fulfill({ contentType: 'application/json', body: '{}' });
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ groups: { fixture_positive: { 'food.coffee': [0, 0, 0, 0] } } }) });
  });
  await page.goto('/?view=rankings&col=universities&lens=food.coffee');
  const metric = page.locator('.rankings-table-scroll tbody tr').filter({ hasText: 'Fixture Positive' }).locator('td.col-primary-metric');
  const retry = page.getByRole('button', { name: 'Retry category data' });
  await expect(retry).toBeVisible();
  await expect(metric).toHaveText('—');
  await retry.click();
  await expect(retry).toBeVisible();
  await expect(metric).toHaveText('—');
  await retry.click();
  await expect(metric).toHaveText('0');
  await expect(retry).toHaveCount(0);
  expect(requests).toBe(3);
});

test('a release without a catalog loads places and curves from the full index', async ({ page }) => {
  const requested: string[] = [];
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (path.includes('/__fixture_data/') && !path.includes('/sites/')) requested.push(path.split('/__fixture_data/')[1]);
  });
  await page.route('**/__fixture_data/catalog.json', route => route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' }));
  await page.goto('/?view=compare&compare=fixture_positive,fixture_zero');
  // These milestone counts come from the precomputed curves.
  const positive = page.locator('.compare-milestones-table tbody tr')
    .filter({ has: page.getByRole('rowheader', { name: 'Fixture Positive', exact: true }) }).locator('.ms-val');
  await expect(positive).toHaveText(Array(5).fill('2'));
  expect(requested).toContain('index.json');
  expect(requested.some(path => path.startsWith('curves/'))).toBe(false);
});
