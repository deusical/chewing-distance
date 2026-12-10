import { test, expect } from './support/test';

const cases = [
  ['rankings', 'view=rankings&col=universities', '.rankings-table-panel tbody tr'],
  ['curves', 'view=compare&compare=fixture_north,fixture_south', '.compare-control-card'],
  ['maps', 'view=compare&compare=fixture_north,fixture_south&cview=maps', '.compare-spatial-map-stage .leaflet-container'],
];
// Cover distinct layout regimes instead of a full viewport-by-view matrix.
const checks = [
  [0, 1600, 900], [1, 1600, 900], [2, 1600, 900], // desktop fit and scroll
  [0, 1280, 650], [2, 1280, 650], // short desktop fallback
  [0, 768, 1024], // tablet gutters and stacking
  [0, 390, 844], [1, 390, 844], // narrow mobile and scrolling curves
];
for (const [index, width, height] of checks) {
    const [name, query, ready] = cases[index];
    test(`${name} ${width}x${height}: workspace geometry`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await page.goto('/?' + query, { waitUntil: 'domcontentloaded' });
      await expect(page.locator(ready).first()).toBeVisible();
      await page.evaluate(() => document.fonts.ready);
      const result = await page.locator('.analysis-workspace-page').evaluate(canvas => {
        const scroll = canvas.querySelector<HTMLElement>('.analysis-workspace-scroll')!;
        const content = scroll.firstElementChild as HTMLElement;
        const outer = canvas.getBoundingClientRect();
        const children = [...content.children].filter(child => child.getBoundingClientRect().height > 0);
        const top = Math.min(...children.map(child => child.getBoundingClientRect().top)) - outer.top;
        const bounds = content.getBoundingClientRect();
        const overflow = scroll.scrollHeight - scroll.clientHeight;
        scroll.scrollTop = scroll.scrollHeight;
        const bottom = outer.bottom - Math.max(...children.map(child => child.getBoundingClientRect().bottom));
        scroll.scrollTop = 0;
        return { top, bottom, left: bounds.left - outer.left, right: outer.right - bounds.right,
          overflow, documentWidth: document.documentElement.scrollWidth };
      });
      // Flat pages run edge to edge: sections carry their own inner padding.
      for (const edge of ['top', 'left'] as const)
        expect(Math.abs(result[edge]), JSON.stringify(result)).toBeLessThanOrEqual(1);
      expect(result.right, JSON.stringify(result)).toBeLessThanOrEqual(16); // at most the scrollbar
      expect(result.documentWidth).toBeLessThanOrEqual(width);
      const fit = width > 1180 && height >= 900 && name !== 'curves';
      if (fit) {
        expect(result.overflow).toBeLessThanOrEqual(1);
        expect(Math.abs(result.bottom), JSON.stringify(result)).toBeLessThanOrEqual(1);
      } else {
        expect(result.bottom, JSON.stringify(result)).toBeGreaterThanOrEqual(-1);
      }
    });
}
