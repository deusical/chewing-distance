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
  const content = dialog.locator('.lens-pop-content');
  const search = dialog.getByRole('searchbox', { name: 'Search Food & Drink types' });
  const done = dialog.getByRole('button', { name: 'Done' });
  const initial = await dialog.evaluate(el => {
    const scroll = el.querySelector('.lens-pop-content')!.getBoundingClientRect();
    const rows = [...el.querySelectorAll('.lens-type-row')];
    return {
      height: el.getBoundingClientRect().height,
      visibleRows: rows.filter(row => {
        const bounds = row.getBoundingClientRect();
        return bounds.top >= scroll.top && bounds.bottom <= scroll.bottom;
      }).length,
      minRowHeight: Math.min(...rows.map(row => row.getBoundingClientRect().height)),
    };
  });
  expect(initial.height).toBeLessThanOrEqual(352);
  expect(initial.visibleRows).toBeGreaterThanOrEqual(6);
  expect(initial.minRowHeight).toBeGreaterThanOrEqual(40);
  await content.evaluate(el => { el.scrollTop = el.scrollHeight; });
  await expect(search).toBeInViewport({ ratio: 1 });
  await expect(done).toBeInViewport({ ratio: 1 });
  await search.fill('pizza');
  const pizza = dialog.getByRole('checkbox', { name: 'Pizza', exact: true });
  await pizza.click();
  await expect(pizza).toHaveAttribute('data-state', 'explicit');
  await done.click();
  await expect(dialog).toBeHidden();
  await expect(trigger).toBeFocused();
});

for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test(`removing the browsed category restores keyboard focus at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.goto('/?view=rankings&col=universities&lens=food,grocery');
    const trigger = page.getByRole('button', { name: /^Choose Food & Drink types:/ });
    const dialog = page.getByRole('dialog', { name: 'Food & Drink types' });
    await trigger.press('Enter');
    await expect(dialog.getByRole('searchbox')).toBeFocused();
    const all = dialog.getByRole('checkbox', { name: 'All Food & Drink', exact: true });
    await expect(all).toHaveAttribute('aria-checked', 'true');
    await all.press('Space');
    await expect.poll(() => new URL(page.url()).searchParams.get('lens')).toBe('grocery');
    await expect(dialog).toBeHidden();
    const replacement = page.getByRole('button', { name: /^Choose Grocery types:/ });
    await expect(replacement).toBeFocused();
    // The user can continue immediately from the replacement opener.
    await page.keyboard.press('Enter');
    const grocery = page.getByRole('dialog', { name: 'Grocery types' });
    await expect(grocery.getByRole('searchbox')).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(grocery).toBeHidden();
    await expect(replacement).toBeFocused();
  });
}

for (const theme of ['dark', 'light']) {
  test(`Done has a contrasting keyboard focus ring in ${theme} theme`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.addInitScript(value => localStorage.setItem('cd_theme', value), theme);
    await page.goto('/?view=rankings&col=universities');
    await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
    await page.locator('.lens-type-trigger').first().click();
    const dialog = page.getByRole('dialog', { name: 'Food & Drink types' });
    const done = dialog.getByRole('button', { name: 'Done' });
    await page.keyboard.press('Shift+Tab');
    await expect(done).toBeFocused();
    const focus = await done.evaluate(el => {
      const style = getComputedStyle(el);
      const popup = getComputedStyle(el.closest('.lens-types-popover')!);
      const luminance = (color: string) => {
        const channels = color.match(/[\d.]+/g)!.slice(0, 3).map(Number);
        return channels.reduce((sum, c, i) => {
          const s = c / 255;
          return sum + [0.2126, 0.7152, 0.0722][i] * (s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4);
        }, 0);
      };
      const a = luminance(style.outlineColor);
      const b = luminance(popup.backgroundColor);
      return {
        visible: el.matches(':focus-visible'), style: style.outlineStyle,
        width: parseFloat(style.outlineWidth), offset: parseFloat(style.outlineOffset),
        contrast: (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05),
      };
    });
    expect(focus.visible).toBe(true);
    expect(focus.style).toBe('solid');
    expect(focus.width).toBeGreaterThanOrEqual(2);
    expect(focus.offset).toBeGreaterThanOrEqual(2);
    expect(focus.contrast).toBeGreaterThanOrEqual(3);
  });
}

test('axe: mobile lens dialog', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=rankings&col=universities');
  await page.locator('.lens-type-trigger').first().click();
  await expect(page.getByRole('dialog', { name: 'Food & Drink types' })).toBeVisible();
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  expect(result.violations.map(v => ({ id: v.id, nodes: v.nodes.map(n => n.target) }))).toEqual([]);
});
