import AxeBuilder from '@axe-core/playwright';
import type { Page } from '@playwright/test';
import { test, expect } from './support/test';

async function openRankings(page: Page) {
  await page.goto('/?view=rankings&col=universities', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.rankings-table-scroll tbody td.col-primary-metric').first()).toBeVisible();
}

test('command modal traps focus and restores it on Escape', async ({ page }) => {
  await openRankings(page);
  const trigger = page.getByRole('button', { name: 'Find a place' });
  await trigger.focus();
  await page.keyboard.press('Enter');
  const modal = page.getByRole('dialog', { name: 'Find a place' });
  await expect(modal).toBeVisible();
  await expect(modal.getByRole('textbox', { name: 'Search places' })).toBeFocused();
  for (const key of ['Shift+Tab', 'Tab', 'Tab', 'Tab']) {
    await page.keyboard.press(key);
    await expect.poll(() => modal.evaluate(el => el.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(modal).toBeHidden();
  await expect(trigger).toBeFocused();
});

async function scan(page: Page) {
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  expect(result.violations.map(v => ({
    id: v.id, impact: v.impact,
    nodes: v.nodes.map(n => ({ target: n.target, summary: n.failureSummary })),
  }))).toEqual([]);
}

test('axe: rankings', async ({ page }) => {
  await openRankings(page);
  await scan(page);
});

test('axe: expanded requirements editor', async ({ page }) => {
  await openRankings(page);
  await page.getByRole('button', { name: 'Requirements', exact: true }).click();
  await page.getByRole('button', { name: 'Add requirement' }).click();
  await expect(page.getByRole('spinbutton', { name: 'Minimum places' })).toBeVisible();
  await scan(page);
});

test('axe: command modal', async ({ page }) => {
  await openRankings(page);
  await page.getByRole('button', { name: 'Find a place' }).click();
  await expect(page.getByRole('dialog', { name: 'Find a place' })).toBeVisible();
  await scan(page);
});

test('axe: compare curves', async ({ page }) => {
  await page.goto('/?view=compare&compare=fixture_north,fixture_south', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.compare-control-card')).toBeVisible();
  await scan(page);
});
