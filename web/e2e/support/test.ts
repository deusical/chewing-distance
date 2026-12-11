import { test as base, expect, type Locator } from '@playwright/test';

// Keep fixture tests independent of remote basemaps and external data.
const tile = '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"><rect width="256" height="256" fill="#b8c1c7"/><path d="M0 48H256M0 128H256M0 208H256M48 0V256M128 0V256M208 0V256" stroke="#d4dbdf" stroke-width="2"/></svg>';
export const test = base.extend({
  context: async ({ context, baseURL }, use) => {
    const origin = new URL(baseURL!).origin;
    await context.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin === origin) {
        if (url.pathname.startsWith('/data/') || url.pathname.startsWith('/live-data/'))
          await route.abort('blockedbyclient');
        else await route.continue();
      }
      else if (route.request().resourceType() === 'image')
        await route.fulfill({ contentType: 'image/svg+xml', body: tile });
      else await route.abort('blockedbyclient');
    });
    await use(context);
  },
});
export { expect };

/** Choose a value in the app's Select: a button that opens the app's own list. */
export async function chooseOption(combobox: Locator, value: string) {
  await combobox.click();
  await combobox.page().locator(`.ui-select-item[data-value="${value}"]`).click();
  await expect(combobox).toHaveAttribute('data-value', value);
}
