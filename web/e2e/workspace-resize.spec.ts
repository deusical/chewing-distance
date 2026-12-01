import { test, expect } from './support/test';

for (const { view, label, pane, host, axis } of [
  { view: 'map', label: 'Resize destination list and map', pane: '.explorer-sidebar', host: '.explorer-grid', axis: 'x' },
  { view: 'map', label: 'Resize walking controls and destination list', pane: '.sb-controls', host: '.explorer-sidebar', axis: 'y' },
  { view: 'rankings', label: 'Resize leaderboard and visualization', pane: '.rankings-table-panel', host: '.rankings-workspace', axis: 'x' },
] as const) {
  test(`${label}: live preview, release and Escape`, async ({ page }) => {
    await page.setViewportSize({ width: 1600, height: 900 });
    await page.goto(view === 'map' ? '/?view=map&site=fixture_north&origin=point:main&mins=10' : '/?view=rankings&col=universities');
    await expect(page.locator(view === 'map' ? '.poi-item' : '.rankings-table-scroll tbody tr').first()).toBeVisible();
    const handle = page.getByRole('separator', { name: label });
    const workspace = page.locator(host);
    const target = page.locator(pane);
    await expect(handle).toBeVisible();
    const size = () => target.evaluate((el, axis) => Math.round(axis === 'x' ? el.getBoundingClientRect().width : el.getBoundingClientRect().height), axis);
    const committed = () => workspace.evaluate(el => ({ grid: (el as HTMLElement).style.gridTemplateColumns, controls: (el as HTMLElement).style.getPropertyValue('--explorer-controls-height'), share: (el as HTMLElement).style.getPropertyValue('--table-share'), sidebar: (el as HTMLElement).style.getPropertyValue('--explorer-sidebar-width') }));
    const start = async (delta: number) => {
      const grip = (await handle.locator('.workspace-split-grip').boundingBox())!;
      const x = grip.x + grip.width / 2, y = grip.y + grip.height / 2;
      await page.mouse.move(x, y);
      await page.mouse.down();
      await page.mouse.move(x + (axis === 'x' ? delta : 0), y + (axis === 'y' ? delta : 0), { steps: 6 });
    };
    const initial = await size();
    const initialStyle = await committed();
    const initialUrl = page.url();
    await start(80);
    await expect(workspace).toHaveAttribute('data-workspace-resizing', axis === 'x' ? 'vertical' : 'horizontal');
    await expect.poll(size).toBeGreaterThan(initial + 50);
    // The preview updates once per frame; let the last pointer move render before measuring.
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const held = await size();
    // The committed custom properties stay unchanged while pointer movement previews geometry.
    const previewStyle = await committed();
    expect(previewStyle.controls).toBe(initialStyle.controls);
    expect(previewStyle.share).toBe(initialStyle.share);
    expect(previewStyle.sidebar).toBe(initialStyle.sidebar);
    await page.mouse.up();
    await expect(workspace).not.toHaveAttribute('data-workspace-resizing');
    await expect.poll(size).toBe(held);
    expect(page.url()).toBe(initialUrl);
    await handle.dblclick();
    await expect.poll(size).toBe(initial);
    await start(64);
    await expect.poll(size).toBeGreaterThan(initial + 40);
    await page.keyboard.press('Escape');
    await expect(workspace).not.toHaveAttribute('data-workspace-resizing');
    await page.mouse.up();
    await expect.poll(size).toBe(initial);
    expect(await committed()).toEqual(initialStyle);
  });
}
