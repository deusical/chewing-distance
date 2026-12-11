import type { Page } from '@playwright/test';
import { test, expect } from './support/test';

const values = (page: Page, name: string) => page.locator('.compare-milestones-table tbody tr')
  .filter({ has: page.getByRole('rowheader', { name, exact: true }) }).locator('.ms-val');
const pane = (page: Page, name: string) => page.locator('.compare-spatial-pane').filter({ hasText: name });
const dash = '—';

test('fine-lens failure is unavailable, retryable, and distinct from a published zero', async ({ page }) => {
  let fail = true;
  await page.route('**/__fixture_data/sites/fixture_positive/pois.food.json*', async (route) => {
    if (fail) await route.fulfill({ status: 503, contentType: 'application/json', body: '{}' });
    else await route.continue();
  });
  await page.goto('/?view=compare&compare=fixture_positive,fixture_zero&lens=food.meals.ramen_noodles');
  await expect(page.getByRole('alert')).toContainText('Data unavailable: Fixture Positive');
  await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill(dash));
  await expect(values(page, 'Fixture Zero')).toHaveText(Array(5).fill('0'));
  fail = false;
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(page.getByText('Data unavailable: Fixture Positive')).toHaveCount(0);
  // Fixture destinations are type 101, not ramen; successful coverage is a real zero.
  await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill('0'));
});

test('unpublished domains do not masquerade as empty precomputed curves', async ({ page }) => {
  await page.goto('/?view=compare&compare=fixture_positive,fixture_missing');
  await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill('2'));
  await expect(values(page, 'Fixture Missing')).toHaveText(Array(5).fill(dash));
  await expect(page.getByText('Coverage unavailable for Fixture Missing.')).toBeVisible();
  await expect(values(page, 'Fixture Positive').first()).toHaveAttribute('data-best', 'false');
  await page.getByRole('button', { name: 'Maps', exact: true }).click();
  await expect(pane(page, 'Fixture Missing').locator('.compare-spatial-count strong')).toHaveText(dash);
  await expect(pane(page, 'Fixture Missing').getByRole('alert')).toContainText('Destination coverage unavailable');
  await expect(pane(page, 'Fixture Positive').locator('.compare-spatial-count strong')).toHaveText('2');
});

test('omitted published zero domains and their types stay zero in curves and maps without a shard request', async ({ page }) => {
  await page.route('**/__fixture_data/catalog.json', async (route) => {
    const response = await route.fetch();
    const index = await response.json();
    for (const site of index.sites.filter((s: { id: string }) => ['fixture_positive', 'fixture_zero'].includes(s.id))) {
      // Match the publisher: omitted nonfood shards with explicit [boundary, point] zeros.
      for (const domain of ['grocery', 'health', 'transit', 'third_places', 'fitness', 'essentials']) {
        delete site.poi_hashes[domain];
        site.domain_10m = { ...site.domain_10m, [domain]: [0, 0] };
      }
    }
    await route.fulfill({ response, json: index });
  });
  let siteRequests = 0;
  let nonfoodRequests = 0;
  page.on('request', request => {
    if (request.url().includes('/__fixture_data/sites/')) siteRequests++;
    if (/\/pois\.(?!food\.)[^/]+/.test(request.url())) nonfoodRequests++;
  });
  const comparison = '/?view=compare&compare=fixture_positive,fixture_zero';
  for (const lens of ['grocery', 'grocery.supermarket', 'grocery.supermarket.supermarket', 'food,grocery', 'all']) {
    const before = siteRequests;
    await page.goto(comparison + '&lens=' + encodeURIComponent(lens));
    const positive = lens === 'food,grocery' || lens === 'all' ? '2' : '0';
    await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill(positive));
    await expect(values(page, 'Fixture Zero')).toHaveText(Array(5).fill('0'));
    expect(siteRequests).toBe(before);
    await page.getByRole('button', { name: 'Maps', exact: true }).click();
    await expect(pane(page, 'Fixture Positive').locator('.compare-spatial-count strong')).toHaveText(positive);
    await expect(pane(page, 'Fixture Zero').locator('.compare-spatial-count strong')).toHaveText('0');
    await expect(page.locator('.compare-spatial-map-error')).toHaveCount(0);
  }
  expect(nonfoodRequests).toBe(0);

  // Known empty domains do not need the optional type index, including search lists.
  await page.route('**/metrics_types.json', route => route.fulfill({ status: 503, body: '{}' }));
  await page.goto('/?view=compare&compare=fixture_north,fixture_south&lens=grocery.supermarket.supermarket');
  await page.getByRole('button', { name: 'Add place (2/4)' }).click();
  await page.getByRole('searchbox', { name: 'Search places to compare' }).fill('Fixture Positive');
  await expect(page.locator('.add-campus-popover button').filter({ hasText: 'Fixture Positive' }).locator('.tabular')).toHaveText('0');
  await page.getByRole('button', { name: 'Find a place' }).click();
  const modal = page.getByRole('dialog', { name: 'Find a place' });
  await expect(modal.locator('.cmd-row').filter({ hasText: 'Fixture Positive' }).locator('.tabular')).toHaveText('0');
});

test('coverage limit applies to curves, tooltip, best markers and maps', async ({ page }) => {
  await page.route('**/__fixture_data/catalog.json', async (route) => {
    const response = await route.fetch();
    const index = await response.json();
    index.sites.find((s: { id: string }) => s.id === 'fixture_positive').valid_until_min = 20;
    await route.fulfill({ response, json: index });
  });
  await page.goto('/?view=compare&compare=fixture_positive,fixture_zero');
  await expect(values(page, 'Fixture Positive')).toHaveText(['2', '2', '2', '2', dash]);
  await expect(values(page, 'Fixture Positive').nth(3)).toHaveAttribute('data-best', 'true');
  await expect(values(page, 'Fixture Zero').last()).toHaveAttribute('data-best', 'false');
  await expect(page.getByText('Curves stop at each site', { exact: false })).toBeVisible();
  const chart = page.locator('svg[role=img]');
  await chart.focus();
  await chart.press('End');
  await expect(page.locator('.viz-tooltip')).toContainText('Fixture Positive (outside coverage)');
  await page.getByRole('button', { name: 'Maps', exact: true }).click();
  await page.getByRole('button', { name: '25m', exact: true }).click();
  await expect(pane(page, 'Fixture Positive').locator('.compare-spatial-count strong')).toHaveText(dash);
  await expect(pane(page, 'Fixture Positive')).toContainText('Coverage ends at 20 min');
  await expect(pane(page, 'Fixture Zero').locator('.compare-spatial-count strong')).toHaveText('0');
  await page.getByRole('button', { name: '20m', exact: true }).click();
  await expect(pane(page, 'Fixture Positive').locator('.compare-spatial-count strong')).toHaveText('2');
});

test.describe('touch comparison', () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });

  test('milestones share one table and routes remain selectable without map dragging', async ({ page }) => {
    await page.goto('/?view=compare&compare=fixture_positive,fixture_zero');
    const matrix = page.getByRole('table', { name: /Reachable/ });
    await expect(matrix.getByRole('columnheader')).toHaveText(['Place', '5m', '10m', '15m', '20m', '25m']);
    await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill('2'));
    await expect(values(page, 'Fixture Zero')).toHaveText(Array(5).fill('0'));
    await page.getByRole('button', { name: 'Maps', exact: true }).click();
    const first = pane(page, 'Fixture Positive');
    const picker = first.getByRole('combobox', { name: 'Reachable destinations from Fixture Positive' });
    await expect(picker).toBeEnabled();
    await expect(first.getByRole('button', { name: /Pan map/ })).toBeVisible();
    await expect(first.locator('.compare-spatial-map-host')).not.toHaveClass(/leaflet-grab/);
    await picker.click();
    await page.locator('.ui-select-item').filter({ hasText: 'Fixture Restaurant' }).first().click();
    await expect(first.locator('.compare-spatial-route-summary')).toContainText('Fixture Restaurant');
    await first.getByRole('button', { name: /Pan map/ }).click();
    await expect(first.locator('.compare-spatial-map-host')).toHaveClass(/leaflet-grab/);
    await first.getByRole('button', { name: /Scroll page/ }).click();
    await expect(first.locator('.compare-spatial-map-host')).not.toHaveClass(/leaflet-grab/);
    await expect(pane(page, 'Fixture Zero').getByRole('combobox', { name: /Reachable destinations/ })).toBeDisabled();
  });
});


test('Add place picker fits short viewports and restores keyboard focus', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/?view=compare&compare=fixture_north,fixture_south');
  const add = page.getByRole('button', { name: 'Add place (2/4)' });
  const popup = page.getByRole('dialog', { name: 'Add place to compare' });
  const search = page.getByRole('searchbox', { name: 'Search places to compare' });
  await expect(add).toBeVisible();
  for (const viewport of [{ width: 320, height: 568 }, { width: 568, height: 320 }]) {
    await page.setViewportSize(viewport);
    await add.focus();
    await add.press('Enter');
    await expect(search).toBeFocused();
    await expect(popup).toBeVisible();
    await expect.poll(async () => {
      const r = await popup.boundingBox();
      return !!r && r.x >= 0 && r.y >= 0 && r.x + r.width <= viewport.width && r.y + r.height <= viewport.height;
    }).toBe(true);
    await search.fill('Fixture Positive');
    await expect(popup.getByRole('button').filter({ hasText: 'Fixture Positive' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(popup).toBeHidden();
    await expect(add).toBeFocused();
  }
  await add.click();
  await search.fill('Fixture Positive');
  await popup.getByRole('button').filter({ hasText: 'Fixture Positive' }).click();
  const addThird = page.getByRole('button', { name: 'Add place (3/4)' });
  await expect(addThird).toBeVisible();
  await addThird.click();
  await search.fill('Fixture Zero');
  await popup.getByRole('button').filter({ hasText: 'Fixture Zero' }).click();
  await expect(page.getByRole('combobox', { name: 'Replace comparison selection with a preset' })).toBeFocused();
  await expect(addThird).toHaveCount(0);
});

test('curves load per collection only when a view needs them, without flashing unavailable values', async ({ page }) => {
  const curveFiles: string[] = [];
  page.on('request', request => {
    const match = /\/curves\/([a-z_]+)\./.exec(request.url());
    if (match) curveFiles.push(match[1]);
  });
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/__fixture_data/curves/tech_campuses.*', async route => { await gate; await route.continue(); });

  await page.goto('/?view=compare&compare=fixture_positive,fixture_zero');
  await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill('2'));
  expect(curveFiles).toEqual(['universities']);

  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog', { name: 'Find a place' });
  await dialog.getByRole('textbox', { name: 'Search places' }).fill('Fixture Technology');
  try {
    await dialog.getByRole('button', { name: 'Add Fixture Technology to Compare' }).click();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(page.locator('.app-body')).toHaveAttribute('aria-busy', 'true');
    // The previous comparison stays on screen until the new place's curves arrive.
    await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill('2'));
    await expect(values(page, 'Fixture Technology')).toHaveCount(0);
  } finally { release(); }
  await expect(values(page, 'Fixture Technology')).toHaveText(Array(5).fill('1'));
  await expect(page.locator('.app-body')).toHaveAttribute('aria-busy', 'false');
  expect(curveFiles).toEqual(['universities', 'tech_campuses']);
});

test('a failed curve file does not block the view', async ({ page }) => {
  await page.route('**/__fixture_data/curves/tech_campuses.*', route => route.fulfill({ status: 503, body: 'Unavailable' }));
  await page.goto('/?view=compare&compare=fixture_positive,fixture_zero');
  await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill('2'));
  await page.keyboard.press('Control+k');
  const dialog = page.getByRole('dialog', { name: 'Find a place' });
  await dialog.getByRole('textbox', { name: 'Search places' }).fill('Fixture Technology');
  await dialog.getByRole('button', { name: 'Add Fixture Technology to Compare' }).click();
  await page.keyboard.press('Escape');
  // Compare can still fill these from the walking data once it loads.
  await expect(values(page, 'Fixture Technology')).toHaveCount(5);
  await expect(values(page, 'Fixture Positive')).toHaveText(Array(5).fill('2'));
  await expect(page.locator('.app-body')).toHaveAttribute('aria-busy', 'false');
});
