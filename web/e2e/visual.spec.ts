import { test, expect } from './support/test';

const views = [
  ['explorer', 'view=map&site=fixture_north', '.leaflet-container'],
  ['rankings', 'view=rankings&col=universities', '.rankings-table-panel tbody tr'],
  ['compare-curves', 'view=compare&compare=fixture_north,fixture_south', '.compare-control-card'],
  ['compare-maps', 'view=compare&compare=fixture_north,fixture_south&cview=maps', '.compare-spatial-map-stage .leaflet-container'],
];
// Representative references for design review, not an exhaustive matrix.
const checks = [
  ...views.map(view => ({ view, theme: 'dark', width: 1440, height: 900 })),
  ...[views[1], views[3]].map(view => ({ view, theme: 'light', width: 390, height: 844 })),
];
for (const { view: [view, query, ready], theme, width, height } of checks) {
    const name = `${view}-${theme}-${width}`;
    test(name, async ({ page }, info) => {
      await page.setViewportSize({width,height});
      await page.goto('/?' + query, { waitUntil: 'domcontentloaded' });
      await expect(page.locator(ready).first()).toBeVisible();
      if (await page.locator('html').getAttribute('data-theme') !== theme)
        await page.locator('button[title*="theme" i],button[aria-label*="theme" i]').first().click();
      await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
      await page.evaluate(() => document.fonts.ready);
      await expect(page.getByText('Loading additional measurements.', { exact: false })).toHaveCount(0);
      if (view === 'compare-maps') await expect(page.locator('.compare-spatial-map-stage .leaflet-container')).toHaveCount(2);
      await expect(page.locator('.leaflet-tile:not(.leaflet-tile-loaded)')).toHaveCount(0);
      await page.screenshot({path:info.outputPath(name+'.png'),animations:'disabled'});
      if (process.env.CD_VISUAL_BASELINES === '1')
        await expect(page).toHaveScreenshot(name+'.png',{animations:'disabled',maxDiffPixelRatio:0.002});
    });
}
