import { test, expect } from './support/test';

test('a primary measurement change preserves independent sort and visualization choices', async ({ page }) => {
  await page.goto('/?view=rankings&col=universities&sort=name&asc=1&mmetric=point_10m_broad&ry=point_10m_strict');
  await expect(page.locator('.rankings-table-scroll tbody tr')).toHaveCount(5);
  const nameHeader = page.locator('th.sticky-col');
  await expect(nameHeader).toHaveAttribute('aria-sort', 'ascending');
  await expect(page.getByLabel('Map metric')).toHaveValue('point_10m_broad');
  const measure = page.getByRole('group', { name: 'Primary measurement' }).getByRole('combobox', { name: 'Measure', exact: true });
  await measure.selectOption('nearest');
  await expect.poll(() => new URL(page.url()).searchParams.get('rhorizon')).toBe('nearest:boundary:25');
  await expect(nameHeader).toHaveAttribute('aria-sort', 'ascending');
  await expect(page.getByLabel('Map metric')).toHaveValue('point_10m_broad');
  await page.getByRole('tab', { name: 'Scatter' }).click();
  const yAxis = page.getByRole('combobox', { name: /Y-Axis/ });
  await expect(yAxis).toHaveValue('point_10m_strict');
  await page.reload();
  await expect(nameHeader).toHaveAttribute('aria-sort', 'ascending');
  await expect(yAxis).toHaveValue('point_10m_strict');
  await page.getByRole('button', { name: 'Fixture Positive', exact: true }).click();
  await expect(page.locator('.rankings-site-inspector')).toContainText('Fixture Positive');
  // A selected site's inspector reduces the chart pane height. Fit the axes
  // inside the remaining space instead of requiring a second chart scroll.
  await expect.poll(() => page.locator('.rankings-scatter-body').evaluate(el => el.scrollHeight - el.clientHeight)).toBeLessThanOrEqual(3);
});

test('narrow leaderboard shows evaluated coverage before the result rows', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=rankings&col=universities');
  const coverage = page.locator('.rankings-compact-coverage');
  await expect(coverage).toContainText('4/5 evaluated');
  await expect(coverage).toContainText('1 unavailable');
  await expect(coverage).toBeVisible();
  const bounds = await coverage.boundingBox();
  expect(bounds!.y + bounds!.height).toBeLessThan(790);
  await expect(page.locator('.rankings-table-scroll tbody tr')).toHaveCount(5);
});
