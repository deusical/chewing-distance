import { readFile } from 'node:fs/promises';
import type { Locator, Page } from '@playwright/test';
import { test, expect, chooseOption } from './support/test';

const rows = (page: Page) => page.locator('.rankings-table-scroll tbody tr').filter({ has: page.locator('td.col-primary-metric') });
const params = (page: Page) => new URL(page.url()).searchParams;
async function openRankings(page: Page) {
  await page.goto('/?view=rankings&col=universities', { waitUntil: 'domcontentloaded' });
  await expect(rows(page)).toHaveCount(5);
  await expect(rows(page).filter({ hasText: 'Fixture Positive' }).locator('td.col-primary-metric')).toHaveText('2');
  await expect(rows(page).filter({ hasText: 'Fixture Zero' }).locator('td.col-primary-metric')).toHaveText('0');
  await expect(rows(page).filter({ hasText: 'Fixture Missing' }).locator('td.col-primary-metric')).toHaveText('—');
}
async function setNumber(scope: Page | Locator, label: string, value: string) {
  const input = scope.getByRole('spinbutton', { name: label, exact: true });
  await input.fill(value);
  await input.press('Enter');
}

test('collection keyboard navigation, search and reload', async ({ page }) => {
  await openRankings(page);
  const trigger = page.locator('.collection-picker-trigger');
  await trigger.focus();
  await page.keyboard.press('Enter');
  const search = page.getByRole('searchbox', { name: 'Search collections' });
  await expect(search).toBeFocused();
  await search.press('ArrowDown');
  await expect(page.locator('.collection-picker-option').first()).toBeFocused();
  await page.keyboard.press('ArrowUp');
  await expect(search).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(search).toBeHidden();
  await expect(trigger).toBeFocused();
  await trigger.click();
  await expect(search).toBeFocused();
  await search.fill('no such collection zz');
  await expect(page.getByText('No matching collections.')).toBeVisible();
  await search.fill('tech');
  await page.getByRole('button', { name: /Bay Area Tech Campuses/ }).click();
  await expect(trigger).toHaveAccessibleName(/Bay Area Tech Campuses/);
  await expect.poll(() => params(page).get('col')).toBe('tech_campuses');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(trigger).toHaveAccessibleName(/Bay Area Tech Campuses/);
  await expect(rows(page)).toHaveCount(1);
  await expect(rows(page).first()).toContainText('Fixture Technology');
});

test('comparison capacity keeps all selected sites and maps require two', async ({ page }) => {
  await page.goto('/?view=compare&compare=fixture_north,fixture_south', { waitUntil: 'domcontentloaded' });
  const controls = page.locator('.compare-control-card');
  const remove = controls.getByRole('button', { name: /^Remove / });
  const maps = controls.getByRole('button', { name: 'Maps', exact: true });
  const curves = controls.getByRole('button', { name: 'Curves', exact: true });
  await expect(remove).toHaveCount(2);
  const scale = page.getByRole('group', { name: 'Y-axis scale' });
  const linear = scale.getByRole('button', { name: 'Linear' });
  const log = scale.getByRole('button', { name: 'Log' });
  await log.click();
  await expect(log).toHaveAttribute('aria-pressed', 'true');
  await expect(linear).toHaveAttribute('aria-pressed', 'false');
  await expect.poll(() => log.evaluate(el => getComputedStyle(el).backgroundColor)).not.toBe(await linear.evaluate(el => getComputedStyle(el).backgroundColor));
  await linear.click();
  await expect(linear).toHaveAttribute('aria-pressed', 'true');
  await maps.click();
  await expect(page.locator('.compare-spatial-map-stage .leaflet-container')).toHaveCount(2);
  await expect.poll(() => params(page).get('cview')).toBe('maps');
  await curves.click();
  for (const count of [2, 3]) {
    await controls.getByRole('button', { name: `Add place (${count}/4)` }).click();
    await expect(page.getByRole('searchbox', { name: 'Search places to compare' })).toBeVisible();
    await page.locator('.add-campus-popover button').first().click();
    await expect(remove).toHaveCount(count + 1);
  }
  await expect(maps).toBeDisabled();
  const selected = params(page).get('compare');
  expect(selected?.split(',')).toHaveLength(4);
  await page.getByRole('button', { name: 'Find a place' }).click();
  const dialog = page.getByRole('dialog', { name: 'Find a place' });
  await expect(dialog.getByRole('status')).toContainText('Remove a place before adding another');
  const blocked = dialog.getByRole('button', { name: /^Cannot add / }).first();
  await expect(blocked).toBeDisabled();
  await blocked.focus();
  await page.keyboard.press('Enter');
  expect(params(page).get('compare')).toBe(selected);
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await remove.last().click();
  await expect(remove).toHaveCount(3);
  await expect(controls.getByRole('button', { name: 'Add place (3/4)' })).toBeVisible();
  await remove.last().click();
  await expect(remove).toHaveCount(2);
  await expect(maps).toBeEnabled();
});

test('requirements filter, custom sorting, CSV and URL share the same scope', async ({ page }) => {
  await openRankings(page);
  const total = await rows(page).count();
  expect(total).toBe(5);
  await page.getByRole('button', { name: 'Requirements', exact: true }).click();
  const rules = page.getByRole('region', { name: 'Requirements', exact: true });
  await rules.getByRole('button', { name: 'Add requirement' }).click();
  await setNumber(page, 'Minimum places', '2');
  await rules.getByRole('button', { name: 'Edit requirement r1' }).click();
  await rules.getByRole('button', { name: 'Add requirement' }).click();
  await setNumber(page, 'Minimum places', '1');
  await rules.locator('.analytics-editor').getByRole('button', { name: 'Main point' }).click();
  await rules.getByRole('button', { name: 'Edit requirement r2' }).click();
  await expect.poll(() => JSON.parse(params(page).get('rreq') ?? '[]')).toEqual([
    { id: 'r1', lens: 'food', origin: 'boundary', minutes: 10, minCount: 2 },
    { id: 'r2', lens: 'food', origin: 'point', minutes: 10, minCount: 1 },
  ]);
  await rules.getByRole('button', { name: 'Close analysis editor' }).click();
  const filter = page.getByRole('combobox', { name: 'Show requirement results' });
  const outcomes = page.locator('td.col-requirements');
  await expect(rows(page).filter({ hasText: 'Fixture Positive' }).locator('td.col-requirements')).toHaveText('Match');
  await expect(rows(page).filter({ hasText: 'Fixture Zero' }).locator('td.col-requirements')).toHaveText('Fail');
  await expect(rows(page).filter({ hasText: 'Fixture Missing' }).locator('td.col-requirements')).toHaveText('Unknown');
  await filter.click();
  const counts = await page.locator('.ui-select-item').evaluateAll(items => items.map(o => ({
    value: o.getAttribute('data-value')!, count: Number(o.textContent?.match(/\((\d+)\)/)?.[1]),
  })));
  await page.keyboard.press('Escape');
  expect(counts.filter(c => c.value !== 'all').reduce((sum, c) => sum + c.count, 0)).toBe(total);
  for (const [value, label] of [['pass', 'Match'], ['fail', 'Fail'], ['unavailable', 'Unknown']] as const) {
    await chooseOption(filter, value);
    await expect(rows(page)).toHaveCount(counts.find(c => c.value === value)!.count);
    for (const outcome of await outcomes.allTextContents()) expect(outcome.trim()).toBe(label);
  }
  await chooseOption(filter, 'all');
  await expect(rows(page)).toHaveCount(total);
  await page.getByRole('button', { name: 'Custom columns', exact: true }).click();
  const columns = page.getByRole('region', { name: 'Custom columns' });
  await columns.getByRole('button', { name: 'Add column' }).click();
  await chooseOption(columns.getByRole('combobox', { name: 'Measure' }), 'nearest');
  await setNumber(columns, 'Within (min)', '25');
  await columns.getByRole('button', { name: 'Edit column c1' }).click();
  await columns.getByRole('button', { name: 'Close analysis editor' }).click();
  const header = page.locator('th.col-custom-metric');
  await header.getByRole('button').click();
  await expect(header).toHaveAttribute('aria-sort', 'ascending');
  await expect.poll(() => params(page).get('sort')).toBe('custom:c1');
  await expect(rows(page).filter({ hasText: 'Fixture Positive' }).locator('td.col-custom-metric')).toHaveText('0.5 min');
  await expect(rows(page).filter({ hasText: 'Fixture Zero' }).locator('td.col-custom-metric')).toHaveText('>25 min');
  await expect(rows(page).filter({ hasText: 'Fixture Missing' }).locator('td.col-custom-metric')).toHaveText('—');
  const values = (await page.locator('td.col-custom-metric').allTextContents())
    .map(s => s.trim()).filter(s => /^\d+(?:\.\d+)? min$/.test(s)).map(parseFloat);
  expect(values.length).toBeGreaterThan(0);
  expect(values).toEqual([...values].sort((a, b) => a - b));
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export CSV' }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe('chewing-distance-universities.csv');
  const csv = await readFile(await download.path(), 'utf8');
  expect(csv).toContain('Requirements (AND)');
  expect(csv).toContain('[c1] status');
  expect(csv).toContain('[c1] horizon (min)');
  expect(csv.trimEnd().split(/\r?\n/)).toHaveLength(total + 1);
  expect(csv).toContain('fixture_positive,Fixture Positive,Test City,CA,2,known,places,,,0.5,known,minutes,0.5,25,pass,2,pass,2,pass');
  expect(csv).toContain('fixture_zero,Fixture Zero,Test City,CA,0,known,places,,,,not_reached,minutes,0.5,25,fail,0,fail,0,fail');
  expect(csv).toContain('fixture_missing,Fixture Missing,Test City,CA,,unavailable,places,,,,unavailable,minutes,,,unavailable,,unavailable,,unavailable');
  await chooseOption(filter, 'pass');
  const matches = counts.find(c => c.value === 'pass')!.count;
  await expect(rows(page)).toHaveCount(matches);
  await expect.poll(() => params(page).get('rfilter')).toBe('pass');
  const filteredDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export CSV' }).click();
  const filteredCsv = await readFile(await (await filteredDownload).path(), 'utf8');
  expect(filteredCsv.trimEnd().split(/\r?\n/)).toHaveLength(matches + 1);
  expect(filteredCsv).not.toContain('fixture_zero,');
  expect(filteredCsv).not.toContain('fixture_missing,');
  const before = page.url();
  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(header).toHaveAttribute('aria-sort', 'ascending');
  await expect(rows(page)).toHaveCount(matches);
  expect(page.url()).toBe(before);
  await expect(filter).toHaveAttribute('data-value', 'pass');
  await expect(page.getByRole('button', { name: 'Requirements (2)' })).toBeVisible();
});

test('primary query changes map, scatter and ascending sort together', async ({ page }) => {
  await openRankings(page);
  const header = page.locator('th.col-primary-metric');
  const sortButton = header.getByRole('button');
  await expect(header).toHaveAttribute('aria-sort', 'descending');
  await sortButton.focus();
  await page.keyboard.press('Enter');
  await expect(header).toHaveAttribute('aria-sort', 'ascending');
  await expect(sortButton).toBeFocused();
  await page.keyboard.press('Space');
  await expect(header).toHaveAttribute('aria-sort', 'descending');
  const picker = page.getByRole('group', { name: 'Primary measurement' });
  const measure = picker.getByRole('combobox', { name: 'Measure', exact: true });
  if (!(await measure.isVisible())) await picker.getByRole('button', { name: /Measure/ }).click();
  await chooseOption(measure, 'nearest');
  await expect.poll(() => params(page).get('rhorizon')).toBe('nearest:boundary:25');
  await expect(page.locator('th.col-primary-metric')).toHaveAttribute('aria-sort', 'ascending');
  await expect(page.getByLabel('Map metric')).toHaveAttribute('data-value', 'border_10m_broad');
  await page.getByRole('tab', { name: 'Scatter' }).click();
  await expect(page.locator('.rankings-visual-panel svg[aria-label*="Nearest"]')).toBeVisible();
  await chooseOption(measure, 'time_to_count');
  await picker.getByRole('spinbutton', { name: 'Target places' }).fill('5');
  await picker.getByRole('spinbutton', { name: 'Target places' }).press('Enter');
  await expect.poll(() => params(page).get('rhorizon')).toBe('time_to_count:boundary:25:5');
  await expect(page.locator('.rankings-visual-panel svg[aria-label*="Time to 5"]')).toBeVisible();
  await page.getByRole('tab', { name: 'Map' }).click();
  await expect(page.getByLabel('Map metric')).toContainText('Time to 5');
  // A step still settling when another field commits applies on top of it, not over it.
  await picker.getByRole('button', { name: 'Increase Target places' }).click();
  await setNumber(picker, 'Limit (min)', '20');
  await expect.poll(() => params(page).get('rhorizon')).toBe('time_to_count:boundary:20:6');
});

test('supplementary measurement failure is contextual and retryable', async ({ page }) => {
  let requests = 0;
  let status = 503;
  await page.route('**/metrics_arrivals.json', async route => {
    requests++;
    if (status) await route.fulfill({status, contentType:'application/json', body:'{}'});
    else await route.continue();
  });
  await openRankings(page);
  await expect(page.getByText('Detailed arrival data', {exact:false})).toHaveCount(0);
  expect(requests).toBe(0);

  const measure = page.getByRole('group', {name:'Primary measurement'}).getByRole('combobox', {name:'Measure',exact:true});
  await chooseOption(measure, 'nearest');
  await expect(page.getByText('Detailed arrival data could not be loaded.', {exact:false})).toBeVisible();
  expect(requests).toBe(1);
  await expect(rows(page).filter({hasText:'Fixture Positive'}).locator('td.col-primary-metric')).toHaveText('1 min');
  status = 0;
  await page.getByRole('button', {name:'Retry arrival data'}).click();
  await expect(rows(page).filter({hasText:'Fixture Positive'}).locator('td.col-primary-metric')).toHaveText('0.5 min');
  await expect(page.getByText('Detailed arrival data', {exact:false})).toHaveCount(0);
  expect(requests).toBe(2);

  status = 404;
  await page.reload({waitUntil:'domcontentloaded'});
  await expect(page.getByText('Detailed arrival data is not published for this release.', {exact:false})).toBeVisible();
  await expect(page.getByRole('button', {name:'Retry arrival data'})).toHaveCount(0);
  await chooseOption(measure, 'count');
  await expect(page.getByText('Detailed arrival data', {exact:false})).toHaveCount(0);
  expect(requests).toBe(3);
});
