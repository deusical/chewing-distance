import { test, expect, chooseOption } from './support/test';

test('a primary measurement change preserves independent sort and visualization choices', async ({ page }) => {
  await page.goto('/?view=rankings&col=universities&sort=name&asc=1&mmetric=point_10m_broad&ry=point_10m_strict');
  await expect(page.locator('.rankings-table-scroll tbody tr')).toHaveCount(5);
  const nameHeader = page.locator('th.sticky-col');
  await expect(nameHeader).toHaveAttribute('aria-sort', 'ascending');
  await expect(page.getByLabel('Map metric')).toHaveAttribute('data-value', 'point_10m_broad');
  const measure = page.getByRole('group', { name: 'Primary measurement' }).getByRole('combobox', { name: 'Measure', exact: true });
  await chooseOption(measure, 'nearest');
  await expect.poll(() => new URL(page.url()).searchParams.get('rhorizon')).toBe('nearest:boundary:25');
  await expect(nameHeader).toHaveAttribute('aria-sort', 'ascending');
  await expect(page.getByLabel('Map metric')).toHaveAttribute('data-value', 'point_10m_broad');
  await page.getByRole('tab', { name: 'Scatter' }).click();
  const yAxis = page.getByRole('combobox', { name: /Y-Axis/ });
  await expect(yAxis).toHaveAttribute('data-value', 'point_10m_strict');
  await page.reload();
  await expect(nameHeader).toHaveAttribute('aria-sort', 'ascending');
  await expect(yAxis).toHaveAttribute('data-value', 'point_10m_strict');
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

test('phone filters retain readable labels and short landscape packs query actions', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/?view=rankings&col=universities');
  const state = page.getByRole('combobox', { name: 'Filter by US state' });
  await expect(state).toBeVisible();
  const { clipped, chevronRoom } = await state.evaluate((el: HTMLElement) => {
    const current = el.querySelector<HTMLElement>('.ui-select-current')!;
    return {
      clipped: current.scrollWidth - current.clientWidth,
      chevronRoom: parseFloat(getComputedStyle(el).paddingRight),
    };
  });
  // The current option is not cut off (allowing for rounding), and the right
  // padding holds the 13px chevron drawn 8px from the edge.
  expect(clipped).toBeLessThanOrEqual(1);
  expect(chevronRoom).toBeGreaterThanOrEqual(21);
  await expect(page.getByRole('searchbox', { name: /Filter campuses/ })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);

  await page.setViewportSize({ width: 568, height: 320 });
  const measurement = page.locator('.metric-measurement-picker');
  const actions = page.locator('.rankings-query-actions');
  await expect(measurement).toBeVisible();
  await expect(actions).toBeVisible();
  const measureBox = (await measurement.boundingBox())!;
  const actionBox = (await actions.boundingBox())!;
  expect(actionBox.x).toBeGreaterThanOrEqual(measureBox.x + measureBox.width);
  expect(Math.abs(actionBox.y - measureBox.y)).toBeLessThanOrEqual(1);
  await page.getByRole('button', { name: 'Requirements', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Add requirement' })).toBeVisible();
});
