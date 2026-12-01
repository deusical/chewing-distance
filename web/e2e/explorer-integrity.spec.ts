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
