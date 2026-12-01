import { test, expect } from './support/test';
import AxeBuilder from '@axe-core/playwright';

test('mobile lens sheet contains focus, names search, and restores the trigger', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=rankings&col=universities');
  const trigger = page.locator('.lens-type-trigger').first();
  const dialog = page.getByRole('dialog', { name: 'Food & Drink types' });
  const search = dialog.getByRole('searchbox', { name: 'Search Food & Drink types' });
  await trigger.click();
  await expect(dialog).toHaveAttribute('aria-modal', 'true');
  await expect(dialog.getByRole('button', { name: 'Close', exact: true })).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(dialog.getByRole('button', { name: 'Done' })).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name: 'Close', exact: true })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();

  await trigger.press('Enter');
  await expect(search).toBeFocused();
  await search.fill('not a real type xyz');
  await expect(dialog.getByRole('status')).toContainText('No food & drink types match');
  await dialog.getByRole('button', { name: 'Done' }).click();
  await expect(trigger).toBeFocused();
  await trigger.click();
  await expect(search).toHaveValue('');
  await dialog.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(trigger).toBeFocused();

  await trigger.click();
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
  await trigger.press('Enter');
  await expect(search).toBeFocused();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
});

test('desktop type picker describes inherited and partial selections without changing narrowing rules', async ({ page }) => {
  await page.goto('/?view=rankings&col=universities');
  const trigger = page.locator('.lens-type-trigger').first();
  const dialog = page.getByRole('dialog', { name: 'Food & Drink types' });
  const search = dialog.getByRole('searchbox', { name: 'Search Food & Drink types' });
  await trigger.click();
  await expect(search).toBeFocused();
  const all = dialog.getByRole('checkbox', { name: 'All Food & Drink', exact: true });
  const meals = dialog.getByRole('checkbox', { name: 'Meals', exact: true });
  const pizza = dialog.getByRole('checkbox', { name: 'Pizza', exact: true });
  await expect(all).toHaveAttribute('aria-checked', 'true');
  await expect(meals).toHaveAttribute('aria-checked', 'true');
  await expect(meals).toHaveAccessibleDescription(/Included by a broader selection/);
  await search.fill('pizza');
  await expect(pizza).toHaveAttribute('aria-checked', 'true');
  await expect(pizza).toHaveAccessibleDescription(/narrow to this type/);
  await pizza.click();
  await expect(pizza).toHaveAttribute('data-state', 'explicit');
  await expect(meals).toHaveAttribute('aria-checked', 'mixed');
  await expect(all).toHaveAttribute('aria-checked', 'mixed');
  await expect.poll(() => new URL(page.url()).searchParams.get('lens')).toMatch(/\.pizza$/);
  await meals.click();
  await expect(meals).toHaveAttribute('data-state', 'explicit');
  await expect(pizza).toHaveAttribute('data-state', 'implied');
  await expect.poll(() => new URL(page.url()).searchParams.get('lens')).toBe('food.meals');
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
});

test('short landscape picker leaves search, types and Done reachable', async ({ page }) => {
  await page.setViewportSize({ width: 844, height: 390 });
  await page.goto('/?view=rankings&col=universities');
  const trigger = page.locator('.lens-type-trigger').first();
  await trigger.click();
  const dialog = page.getByRole('dialog', { name: 'Food & Drink types' });
  await expect(dialog).toHaveAttribute('aria-modal', 'true');
  await dialog.getByRole('searchbox', { name: 'Search Food & Drink types' }).fill('pizza');
  const pizza = dialog.getByRole('checkbox', { name: 'Pizza', exact: true });
  await pizza.click();
  await expect(pizza).toHaveAttribute('data-state', 'explicit');
  await dialog.getByRole('button', { name: 'Done' }).click();
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
});

test('axe: mobile lens dialog', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=rankings&col=universities');
  await page.locator('.lens-type-trigger').first().click();
  await expect(page.getByRole('dialog', { name: 'Food & Drink types' })).toBeVisible();
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  expect(result.violations.map(v => ({ id: v.id, nodes: v.nodes.map(n => n.target) }))).toEqual([]);
});
