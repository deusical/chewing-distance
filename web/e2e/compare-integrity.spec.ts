import type { Page } from '@playwright/test';
import { test, expect } from './support/test';

const card = (page: Page, name: string) => page.locator('.compare-card').filter({ hasText: name });
const values = (page: Page, name: string) => card(page, name).locator('.ms-val');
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

test('coverage limit applies to curves, tooltip, best markers and maps', async ({ page }) => {
  await page.route('**/__fixture_data/index.json', async (route) => {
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
