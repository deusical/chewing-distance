import { test, expect } from './support/test';

test('route selection follows the current Explorer results and resets directory scroll', async ({ page }) => {
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  const rows = page.locator('.poi-item');
  const selected = rows.filter({ has: page.locator('.poi-selected-actions') });
  await expect(rows.first()).toBeVisible();
  const farIndex = await rows.evaluateAll(items => items.findIndex(item => {
    const time = parseFloat(item.querySelector('.poi-mins')?.textContent ?? '');
    return time > 5 && time <= 10;
  }));
  expect(farIndex).toBeGreaterThanOrEqual(0);
  const far = rows.nth(farIndex);
  const name = await far.locator('.poi-title').textContent();
  await far.click();
  await expect(selected).toHaveCount(1);
  await expect(page.locator('.map-hint-pill')).toHaveText('Click empty map to clear route');

  await page.getByRole('button', { name: '15m', exact: true }).click();
  await expect(selected.locator('.poi-title')).toHaveText(name!);
  await page.locator('.poi-directory').evaluate(el => { el.scrollTop = el.scrollHeight; });
  await page.getByRole('button', { name: '5m', exact: true }).click();
  await expect(selected).toHaveCount(0);
  await expect(page.locator('.map-hint-pill')).toHaveText('Click map to set walking start');
  await expect.poll(() => page.locator('.poi-directory').evaluate(el => el.scrollTop)).toBe(0);
  await expect(rows.first().locator('.own-tag').first()).toHaveText('Not marked as chain');

  await rows.first().click();
  await expect(selected).toHaveCount(1);
  await page.getByLabel('Filter destinations').fill('no such destination zz');
  await expect(page.getByText('No matching places.')).toBeVisible();
  await expect(selected).toHaveCount(0);
  await expect(page.locator('.map-hint-pill')).toHaveText('Click map to set walking start');
  await page.getByLabel('Filter destinations').fill('');
  await expect(rows.first()).toBeVisible();
  await expect(selected).toHaveCount(0);
  // The already cached legacy food bundle cannot answer an unpublished domain.
  await page.getByRole('button', { name: 'Grocery', exact: true }).click();
  await expect(page.locator('.poi-directory [role=alert]')).toContainText('unavailable');
  await expect(page.locator('.kpi-hero-num')).toHaveText('—');
  await expect(rows).toHaveCount(0);
  await page.getByRole('button', { name: 'Food & Drink', exact: true }).click();
  await expect(rows.first()).toBeVisible();
  await expect(selected).toHaveCount(0);
});

test('missing destination coverage is unavailable, not a zero count or stale result', async ({ page }) => {
  await page.route('**/__fixture_data/index.json', async (route) => {
    const response = await route.fetch();
    const index = await response.json();
    index.sites.find((s: { id: string }) => s.id === 'fixture_positive').valid_until_min = 5;
    await route.fulfill({ response, json: index });
  });
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  const rows = page.locator('.poi-item');
  await expect(rows).toHaveCount(2);
  await expect(page.locator('.kpi-hero-cap')).toContainText('in available data');
  await expect(page.locator('.map-loading-badge')).toContainText('Coverage may be incomplete beyond 5 min');
  await page.getByRole('button', { name: '5m', exact: true }).click();
  await expect(page.locator('.kpi-hero-cap')).not.toContainText('in available data');
  await page.getByRole('button', { name: '10m', exact: true }).click();
  await rows.first().click();
  await page.getByRole('button', { name: 'Grocery', exact: true }).click();
  await expect(page.locator('.poi-directory [role=alert]')).toContainText('unavailable');
  await expect(page.locator('.kpi-hero-num')).toHaveText('—');
  await expect(rows).toHaveCount(0);
  await expect(page.locator('.map-hint-pill')).toHaveText('Walking data unavailable');
  await expect(page.locator('.poi-directory').getByRole('button', { name: 'Retry' })).toBeVisible();
  await page.getByRole('button', { name: 'Food & Drink', exact: true }).click();
  await expect(rows).toHaveCount(2);
  await expect(page.locator('.poi-item[data-selected=true]')).toHaveCount(0);
});

test('omitted zero domains retain valid Explorer and Rankings results for All types', async ({ page }) => {
  const omitted = ['grocery', 'health', 'transit', 'third_places', 'fitness', 'essentials'];
  await page.route('**/__fixture_data/index.json', async route => {
    const response = await route.fetch();
    const index = await response.json();
    const site = index.sites.find((s: { id: string }) => s.id === 'fixture_positive');
    for (const domain of omitted) site.domain_10m[domain] = [0, 0];
    await route.fulfill({ response, json: index });
  });
  const omittedRequests: string[] = [];
  page.on('request', request => {
    if (omitted.some(domain => request.url().includes(`/fixture_positive/pois.${domain}.`))) omittedRequests.push(request.url());
  });
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=10&lens=transit', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.kpi-hero-num')).toHaveText('0');
  await expect(page.locator('.poi-directory [role=alert]')).toHaveCount(0);
  await expect(page.locator('.poi-item')).toHaveCount(0);
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=10&lens=all', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.poi-item')).toHaveCount(2);
  await expect(page.locator('.kpi-hero-num')).toHaveText('2');
  expect(omittedRequests).toEqual([]);
  await page.goto('/?view=rankings&col=universities&lens=all', { waitUntil: 'domcontentloaded' });
  const cell = (name: string) => page.locator('.rankings-table-scroll tbody tr').filter({ hasText: name }).locator('td.col-primary-metric');
  await expect(cell('Fixture Positive')).toHaveText('2');
  await expect(cell('Fixture Missing')).toHaveText('—');
});

test('Explorer keyboard route actions and mobile map context retain the selected destination', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  const row = page.locator('.poi-item').first();
  const select = row.locator('.poi-item-select');
  await expect(select).toBeVisible();
  const name = await row.locator('.poi-title').innerText();
  await select.focus();
  await page.keyboard.press('Enter');
  await expect(select).toHaveAttribute('aria-pressed', 'true');
  await expect(select.locator('button, a')).toHaveCount(0);
  await page.getByRole('tab', { name: 'Map', exact: true }).click();
  await expect(page.locator('.explorer-map-context')).toContainText(name);
  await page.getByRole('button', { name: 'Show in list' }).click();
  await expect(select).toBeFocused();
  await expect(select).toHaveAttribute('aria-pressed', 'true');
  await row.getByRole('button', { name: 'Clear route' }).click();
  await expect(select).toBeFocused();
  await expect(select).toHaveAttribute('aria-pressed', 'false');
  await select.click();
  await page.getByRole('tab', { name: 'Map', exact: true }).click();
  await page.locator('.explorer-map-context').getByRole('button', { name: 'Clear route' }).click();
  await expect(page.getByRole('button', { name: 'Fit walk: current walking area' })).toBeFocused();
  await expect(page.locator('.explorer-map-context')).toContainText('Main point');
});

test('Fit walk restores current framing without changing the walking query', async ({ page }) => {
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  const fit = page.getByRole('button', { name: 'Fit walk: current walking area' });
  await expect(fit).toBeEnabled();
  const map = page.locator('.leaflet-host');
  const zoom = page.locator('.leaflet-control-zoom-out');
  const tileZoom = () => map.locator('.leaflet-tile-container').last().evaluate(el => (el as HTMLElement).style.transform);
  const initial = await tileZoom();
  await zoom.click();
  await expect.poll(tileZoom).not.toBe(initial);
  const manual = await tileZoom();
  await page.getByRole('button', { name: '5m', exact: true }).click();
  await expect.poll(tileZoom).toBe(manual);
  const before = page.url();
  const count = await page.locator('.kpi-hero-num').innerText();
  await fit.click();
  await expect.poll(tileZoom).not.toBe(manual);
  expect(page.url()).toBe(before);
  await expect(page.locator('.kpi-hero-num')).toHaveText(count);
});

test('Lunch Bell inputs stay with the primary budget rather than the advanced filter drawer', async ({ page }) => {
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10');
  await expect(page.locator('.poi-item').first()).toBeVisible();
  const lunch = page.getByRole('button', { name: 'Lunch Bell', exact: true });
  await lunch.click();
  await expect(lunch).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByLabel('Total Break (min)')).toBeVisible();
  const filters = page.getByRole('button', { name: 'More filters' });
  await expect(filters).toHaveAttribute('aria-expanded', 'false');
  await filters.click();
  await expect(page.getByText('Show straight-line reach & barriers')).toBeVisible();
  await filters.click();
  await expect(page.getByLabel('Total Break (min)')).toBeVisible();
  await lunch.click();
  await expect(page.getByLabel('Total Break (min)')).toHaveCount(0);
});


test('disconnected nearby destinations are shown as no route, not infinite walking time', async ({ page }) => {
  await page.route('**/__fixture_data/sites/fixture_positive/graph.json*', async route => {
    const response = await route.fetch();
    const graph = await response.json();
    const [lat, lon] = graph.center;
    graph.nodes.push([lat + 0.0005, lon], [lat + 0.0005, lon + 0.0005]);
    graph.edges.push([2, 3, 45, 45 / 1.35, []]);
    await route.fulfill({ response, json: graph });
  });
  await page.route('**/__fixture_data/sites/fixture_positive/pois.food.json*', async route => {
    const response = await route.fetch();
    const shard = await response.json();
    const [first] = shard.pois;
    shard.pois.push({
      ...first, id: 'isolated', name: 'Disconnected Cafe',
      lat: first.lat + 0.0005, lon: first.lon - 0.00045,
      e: 1, f: 0, sd: 0,
    });
    await route.fulfill({ response, json: shard });
  });
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=10&moat=1');
  await expect(page.locator('.kpi-hero-num')).toHaveText('2');
  await page.getByRole('button', { name: /1 traps/ }).click();
  const row = page.locator('.poi-item').filter({ hasText: 'Disconnected Cafe' });
  await expect(row.locator('.poi-mins')).toHaveText('No route');
  await row.locator('.poi-item-select').click();
  await expect(row.locator('.poi-item-select')).toHaveAttribute('aria-pressed', 'true');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('tab', { name: 'Map', exact: true }).click();
  await expect(page.locator('.explorer-map-context')).toContainText('No route in available graph');
});
