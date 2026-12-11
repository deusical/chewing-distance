import { test, expect, chooseOption } from './support/test';

test('route selection follows the current Explorer results and resets directory scroll', async ({ page }) => {
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  const rows = page.locator('.poi-item');
  const selected = rows.filter({ has: page.locator('.poi-selected-actions') });
  await expect(rows.first()).toBeVisible();
  const farIndex = await rows.evaluateAll(items => items.findIndex(item => {
    const time = parseFloat(item.querySelector('.poi-mins')?.textContent ?? '');
    return time > 5 && time <= 10;
  }));
  expect(farIndex).toBeGreaterThanOrEqual(0);
  const far = rows.nth(farIndex);
  const name = await far.locator('.poi-title').textContent();
  await far.click();
  await expect(selected).toHaveCount(1);
  await expect(page.locator('.map-hint-pill')).toHaveText('Click empty map to clear route');

  await page.getByRole('button', { name: '15m', exact: true }).click();
  await expect(selected.locator('.poi-title')).toHaveText(name!);
  await page.locator('.poi-directory').evaluate(el => { el.scrollTop = el.scrollHeight; });
  await page.getByRole('button', { name: '5m', exact: true }).click();
  await expect(selected).toHaveCount(0);
  await expect(page.locator('.map-hint-pill')).toHaveText('Click map to set walking start');
  await expect.poll(() => page.locator('.poi-directory').evaluate(el => el.scrollTop)).toBe(0);
  // Only chains are tagged; an untagged row never claims to be independent.
  await expect(rows.first().locator('.own-tag')).toHaveCount(0);
  await expect(rows.first()).not.toContainText('Independent');

  await rows.first().click();
  await expect(selected).toHaveCount(1);
  await page.getByLabel('Filter destinations').fill('no such destination zz');
  await expect(page.getByText('No matching places.')).toBeVisible();
  await expect(selected).toHaveCount(0);
  await expect(page.locator('.map-hint-pill')).toHaveText('Click map to set walking start');
  await page.getByLabel('Filter destinations').fill('');
  await expect(rows.first()).toBeVisible();
  await expect(selected).toHaveCount(0);
  // The already cached legacy food bundle cannot answer an unpublished domain.
  await page.getByRole('button', { name: 'Grocery', exact: true }).click();
  await expect(page.locator('.poi-directory [role=alert]')).toContainText('unavailable');
  await expect(page.locator('.kpi-hero-num')).toHaveText('—');
  await expect(rows).toHaveCount(0);
  await page.getByRole('button', { name: 'Food & Drink', exact: true }).click();
  await expect(rows.first()).toBeVisible();
  await expect(selected).toHaveCount(0);
});

test('missing destination coverage is unavailable, not a zero count or stale result', async ({ page }) => {
  await page.route('**/__fixture_data/catalog.json', async (route) => {
    const response = await route.fetch();
    const index = await response.json();
    index.sites.find((s: { id: string }) => s.id === 'fixture_positive').valid_until_min = 5;
    await route.fulfill({ response, json: index });
  });
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  const rows = page.locator('.poi-item');
  await expect(rows).toHaveCount(2);
  await expect(page.locator('.kpi-hero-cap')).toContainText('in available data');
  await expect(page.locator('.map-loading-badge')).toContainText('Coverage may be incomplete beyond 5 min');
  await page.getByRole('button', { name: '5m', exact: true }).click();
  await expect(page.locator('.kpi-hero-cap')).not.toContainText('in available data');
  await page.getByRole('button', { name: '10m', exact: true }).click();
  await rows.first().click();
  await page.getByRole('button', { name: 'Grocery', exact: true }).click();
  await expect(page.locator('.poi-directory [role=alert]')).toContainText('unavailable');
  await expect(page.locator('.kpi-hero-num')).toHaveText('—');
  await expect(rows).toHaveCount(0);
  await expect(page.locator('.map-hint-pill')).toHaveText('Walking data unavailable');
  await expect(page.locator('.poi-directory').getByRole('button', { name: 'Retry' })).toBeVisible();
  await page.getByRole('button', { name: 'Food & Drink', exact: true }).click();
  await expect(rows).toHaveCount(2);
  await expect(page.locator('.poi-item[data-selected=true]')).toHaveCount(0);
});

test('omitted zero domains retain valid Explorer and Rankings results for All types', async ({ page }) => {
  const omitted = ['grocery', 'health', 'transit', 'third_places', 'fitness', 'essentials'];
  await page.route('**/__fixture_data/catalog.json', async route => {
    const response = await route.fetch();
    const index = await response.json();
    const site = index.sites.find((s: { id: string }) => s.id === 'fixture_positive');
    for (const domain of omitted) site.domain_10m[domain] = [0, 0];
    await route.fulfill({ response, json: index });
  });
  const omittedRequests: string[] = [];
  page.on('request', request => {
    if (omitted.some(domain => request.url().includes(`/fixture_positive/pois.${domain}.`))) omittedRequests.push(request.url());
  });
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=10&lens=transit', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.kpi-hero-num')).toHaveText('0');
  await expect(page.locator('.poi-directory [role=alert]')).toHaveCount(0);
  await expect(page.locator('.poi-item')).toHaveCount(0);
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=10&lens=all', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.poi-item')).toHaveCount(2);
  await expect(page.locator('.kpi-hero-num')).toHaveText('2');
  expect(omittedRequests).toEqual([]);
  await page.goto('/?view=rankings&col=universities&lens=all', { waitUntil: 'domcontentloaded' });
  const cell = (name: string) => page.locator('.rankings-table-scroll tbody tr').filter({ hasText: name }).locator('td.col-primary-metric');
  await expect(cell('Fixture Positive')).toHaveText('2');
  await expect(cell('Fixture Missing')).toHaveText('—');
});

test('Explorer keyboard route actions and mobile map context retain the selected destination', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  const row = page.locator('.poi-item').first();
  const select = row.locator('.poi-item-select');
  await expect(select).toBeVisible();
  const name = await row.locator('.poi-title').innerText();
  await select.focus();
  await page.keyboard.press('Enter');
  await expect(select).toHaveAttribute('aria-pressed', 'true');
  await expect(select.locator('button, a')).toHaveCount(0);
  await page.getByRole('tab', { name: 'Map', exact: true }).click();
  await expect(page.locator('.explorer-map-context')).toContainText(name);
  await page.getByRole('button', { name: 'Show in list' }).click();
  await expect(select).toBeFocused();
  await expect(select).toHaveAttribute('aria-pressed', 'true');
  await row.getByRole('button', { name: 'Clear route' }).click();
  await expect(select).toBeFocused();
  await expect(select).toHaveAttribute('aria-pressed', 'false');
  await select.click();
  await page.getByRole('tab', { name: 'Map', exact: true }).click();
  await page.locator('.explorer-map-context').getByRole('button', { name: 'Clear route' }).click();
  await expect(page.getByRole('button', { name: 'Fit walk: current walking area' })).toBeFocused();
  await expect(page.locator('.explorer-map-context')).toContainText('Main point');
});

test('Fit walk restores current framing without changing the walking query', async ({ page }) => {
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  const fit = page.getByRole('button', { name: 'Fit walk: current walking area' });
  await expect(fit).toBeEnabled();
  const map = page.locator('.leaflet-host');
  const zoom = page.locator('.leaflet-control-zoom-out');
  const tileZoom = () => map.locator('.leaflet-tile-container').last().evaluate(el => (el as HTMLElement).style.transform);
  const initial = await tileZoom();
  await zoom.click();
  await expect.poll(tileZoom).not.toBe(initial);
  const manual = await tileZoom();
  await page.getByRole('button', { name: '5m', exact: true }).click();
  await expect.poll(tileZoom).toBe(manual);
  const before = page.url();
  const count = await page.locator('.kpi-hero-num').innerText();
  await fit.click();
  await expect.poll(tileZoom).not.toBe(manual);
  expect(page.url()).toBe(before);
  await expect(page.locator('.kpi-hero-num')).toHaveText(count);
});

test('Lunch Bell inputs stay with the primary budget rather than the advanced filter drawer', async ({ page }) => {
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10');
  await expect(page.locator('.poi-item').first()).toBeVisible();
  const lunch = page.getByRole('button', { name: 'Lunch Bell', exact: true });
  await lunch.click();
  await expect(lunch).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByLabel('Total Break (min)')).toBeVisible();
  const filters = page.getByRole('button', { name: 'More filters' });
  await expect(filters).toHaveAttribute('aria-expanded', 'false');
  await filters.click();
  await expect(page.getByText('Show straight-line reach & barriers')).toBeVisible();
  await filters.click();
  await expect(page.getByLabel('Total Break (min)')).toBeVisible();
  await lunch.click();
  await expect(page.getByLabel('Total Break (min)')).toHaveCount(0);
});


test('disconnected nearby destinations are shown as no route, not infinite walking time', async ({ page }) => {
  await page.route('**/__fixture_data/sites/fixture_positive/graph.json*', async route => {
    const response = await route.fetch();
    const graph = await response.json();
    const [lat, lon] = graph.center;
    graph.nodes.push([lat + 0.0005, lon], [lat + 0.0005, lon + 0.0005]);
    graph.edges.push([2, 3, 45, 45 / 1.35, []]);
    await route.fulfill({ response, json: graph });
  });
  await page.route('**/__fixture_data/sites/fixture_positive/pois.food.json*', async route => {
    const response = await route.fetch();
    const shard = await response.json();
    const [first] = shard.pois;
    shard.pois.push({
      ...first, id: 'isolated', name: 'Disconnected Cafe',
      lat: first.lat + 0.0005, lon: first.lon - 0.00045,
      e: 1, f: 0, sd: 0,
    });
    await route.fulfill({ response, json: shard });
  });
  await page.goto('/?view=map&site=fixture_positive&origin=point:main&mins=10&moat=1');
  await expect(page.locator('.kpi-hero-num')).toHaveText('2');
  await page.getByRole('button', { name: /1 traps/ }).click();
  const row = page.locator('.poi-item').filter({ hasText: 'Disconnected Cafe' });
  await expect(row.locator('.poi-mins')).toHaveText('No route');
  await row.locator('.poi-item-select').click();
  await expect(row.locator('.poi-item-select')).toHaveAttribute('aria-pressed', 'true');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('tab', { name: 'Map', exact: true }).click();
  await expect(page.locator('.explorer-map-context')).toContainText('No route in available graph');
});


test('Explorer splitter resizes the list without changing the walking query or map camera', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10');
  const handle = page.getByRole('separator', { name: 'Resize destination list and map' });
  const sidebar = page.locator('.explorer-sidebar');
  const map = page.locator('.leaflet-host');
  const width = () => sidebar.evaluate(el => el.getBoundingClientRect().width);
  await expect(handle).toBeVisible();
  await expect.poll(width).toBe(425);
  const row = page.locator('.poi-item-select').first();
  await row.click();
  await expect(row).toHaveAttribute('aria-pressed', 'true');
  // Reconstruct the displayed zoom and projected center from the active tile.
  // ArcGIS tiles encode native z/y/x in their URL; Leaflet scales fractional zooms.
  const camera = () => map.evaluate(el => {
    const tiles = el.querySelectorAll<HTMLImageElement>('.leaflet-tile-container:last-child .leaflet-tile-loaded');
    const tile = tiles[0];
    if (!tile) return null;
    const [, z, y, x] = new URL(tile.src).pathname.match(/\/tile\/(\d+)\/(\d+)\/(\d+)/) ?? [];
    const bounds = tile.getBoundingClientRect();
    const view = el.getBoundingClientRect();
    const world = 2 ** Number(z);
    return {
      zoom: Math.log2(bounds.width / 256) + Number(z),
      x: (Number(x) + (view.left + view.width / 2 - bounds.left) / bounds.width) / world,
      y: (Number(y) + (view.top + view.height / 2 - bounds.top) / bounds.height) / world,
    };
  });
  await expect.poll(camera).not.toBeNull();
  const initial = (await camera())!;
  await page.locator('.leaflet-control-zoom-out').click();
  await expect.poll(async () => (await camera())?.zoom).toBeLessThan(initial.zoom);
  await expect(page.locator('.leaflet-zoom-anim')).toHaveCount(0);
  const beforeCamera = (await camera())!;
  const query = page.url();
  const count = await page.locator('.kpi-hero-num').innerText();
  const box = (await handle.boundingBox())!;
  await page.mouse.move(box.x + 3, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + 153, box.y + box.height / 2, { steps: 10 });
  await page.mouse.up();
  await expect.poll(width).toBe(575);
  await expect(handle).toHaveAttribute('aria-valuenow', '575');
  // CSS layout can update before Leaflet's ResizeObserver invalidates the map.
  // Poll the actual projected center, not only zoom (which may already match).
  const pixelScale = 256 * 2 ** beforeCamera.zoom;
  await expect.poll(async () => {
    const current = await camera();
    if (!current || Math.abs(current.zoom - beforeCamera.zoom) > 0.0001) return Infinity;
    return Math.max(Math.abs(current.x - beforeCamera.x), Math.abs(current.y - beforeCamera.y)) * pixelScale;
  }).toBeLessThan(3);
  // The map-side hit target must not steal clicks from the first pixels of the zoom control.
  const zoomEdge = await page.locator('.leaflet-control-zoom-in').evaluate(el => {
    const rect = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(rect.left + 1, rect.top + rect.height / 2));
  });
  expect(zoomEdge).toBe(true);
  expect(page.url()).toBe(query);
  await expect(row).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.kpi-hero-num')).toHaveText(count);
  await handle.focus();
  await handle.press('ArrowRight');
  await expect.poll(width).toBe(600);
  await handle.press('Home');
  await expect.poll(width).toBe(375);
  await handle.press('End');
  await expect.poll(width).toBe(720);
  await page.setViewportSize({ width: 1024, height: 768 });
  await expect(handle).toBeVisible();
  await expect.poll(width).toBe(544);
  await expect(handle).toHaveAttribute('aria-valuemax', '544');
  expect((await map.boundingBox())!.width).toBeGreaterThanOrEqual(480);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1024);
  await handle.dblclick();
  await expect.poll(width).toBe(375);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(handle).toBeHidden();
  await page.getByRole('tab', { name: 'Map', exact: true }).click();
  await expect(map).toBeVisible();
  await page.getByRole('tab', { name: /^List/ }).click();
  await expect(row).toBeVisible();
  await expect(row).toHaveAttribute('aria-pressed', 'true');
  await page.setViewportSize({ width: 1280, height: 500 });
  await expect(handle).toBeVisible();
  await expect(map).toBeVisible();
  expect((await map.boundingBox())!.height).toBeGreaterThan(200);
  await page.setViewportSize({ width: 1600, height: 900 });
  await expect(handle).toBeVisible();
  await expect.poll(width).toBe(425);
  expect(page.url()).toBe(query);
});


test('compact Explorer keeps filter controls and results reachable on small screens', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 });
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10');
  const controls = page.locator('.sb-controls');
  const toggle = page.locator('.filter-drawer-toggle');
  const directory = page.locator('.poi-directory');
  const legend = page.locator('.map-legend-card');
  await expect(page.locator('.poi-item').first()).toBeVisible();
  const hitToggle = () => toggle.evaluate(el => {
    const r = el.getBoundingClientRect();
    return el.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2));
  });
  for (const viewport of [{ width: 320, height: 568 }, { width: 568, height: 320 }]) {
    await page.setViewportSize(viewport);
    await controls.evaluate(el => { el.scrollTop = 0; });
    await expect.poll(hitToggle).toBe(true);
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const lunch = page.getByRole('button', { name: 'Lunch Bell', exact: true });
    if (await lunch.getAttribute('aria-pressed') !== 'true') await lunch.click();
    const breakInput = page.getByLabel('Total Break (min)');
    await breakInput.fill('45');
    await expect(breakInput).toHaveValue('45');
    await expect.poll(() => directory.evaluate(el => el.clientHeight)).toBeGreaterThan(40);
    await controls.evaluate(el => { el.scrollTop = el.scrollHeight; });
    await expect.poll(hitToggle).toBe(true);
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await page.getByRole('button', { name: 'Legend', exact: true }).click();
    await expect(legend).toBeVisible();
    const fits = await legend.evaluate(el => {
      const r = el.getBoundingClientRect();
      const map = el.closest('.map-stage')!.getBoundingClientRect();
      return r.top >= map.top && r.bottom <= map.bottom && r.left >= map.left && r.right <= map.right;
    });
    expect(fits).toBe(true);
    await page.getByRole('button', { name: 'Legend', exact: true }).click();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport.width);
  }
});


test('Explorer splitters follow the pointer in both directions and advanced filters do not displace results', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 });
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10');
  const controls = page.locator('.sb-controls');
  const handle = page.getByRole('separator', { name: 'Resize walking controls and destination list' });
  const vertical = page.getByRole('separator', { name: 'Resize destination list and map' });
  const directory = page.locator('.poi-directory');
  const height = () => controls.evaluate(el => Math.round(el.getBoundingClientRect().height));
  const geometry = () => handle.evaluate(el => {
    const before = el.previousElementSibling!;
    const after = el.nextElementSibling!;
    const r = el.getBoundingClientRect();
    const grip = el.firstElementChild!.getBoundingClientRect();
    return { above: r.top - before.getBoundingClientRect().bottom,
      below: after.getBoundingClientRect().top - r.bottom,
      thickness: r.height, borderBefore: getComputedStyle(before).borderBottomWidth,
      borderAfter: getComputedStyle(after).borderTopWidth,
      gripX: grip.left + grip.width / 2 - (r.left + r.width / 2),
      gripY: grip.top + grip.height / 2 - (r.top + r.height / 2) };
  });
  const aligned = { above: 0, below: 0, thickness: 14, borderBefore: '0px', borderAfter: '0px', gripX: 0, gripY: 0 };
  await expect(page.locator('.poi-item').first()).toBeVisible();
  await expect(handle).toHaveAttribute('aria-orientation', 'horizontal');
  await expect.poll(geometry).toEqual(aligned);
  const drag = async (delta: number) => {
    const box = (await handle.locator('.workspace-split-grip').boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2 + delta, { steps: 8 });
    await page.mouse.up();
  };
  const initial = await height();
  const initialDirectory = await directory.evaluate(el => el.clientHeight);
  const query = page.url();
  // Increasing an initially content-sized pane previously did nothing.
  await drag(72);
  await expect.poll(height).toBe(initial + 72);
  await expect.poll(() => directory.evaluate(el => el.clientHeight)).toBe(initialDirectory - 72);
  await drag(-168);
  await expect.poll(height).toBe(initial - 96);
  await expect.poll(() => directory.evaluate(el => el.clientHeight)).toBe(initialDirectory + 96);
  await expect(handle).toHaveAttribute('aria-valuenow', String(initial - 96));
  expect(page.url()).toBe(query);
  await handle.focus();
  await handle.press('ArrowDown');
  await expect.poll(height).toBe(initial - 72);
  await handle.press('ArrowUp');
  await expect.poll(height).toBe(initial - 96);
  await handle.dblclick();
  await expect.poll(height).toBe(initial);
  // The shared vertical grip must straddle the true sidebar/map boundary.
  const seamOffset = () => vertical.evaluate(el => {
    const grip = el.firstElementChild!.getBoundingClientRect();
    const sidebar = document.querySelector('.explorer-sidebar')!.getBoundingClientRect();
    return grip.left + grip.width / 2 - sidebar.right;
  });
  await expect.poll(seamOffset).toBe(0);
  await vertical.focus();
  await vertical.press('End');
  await expect(vertical).toHaveAttribute('aria-valuenow', '720');
  await expect.poll(seamOffset).toBe(0);
  await vertical.dblclick();
  // Narrowing the sidebar rewraps the controls; measure only after that settles.
  await expect.poll(height).toBe(initial);
  const advanced = page.getByRole('button', { name: /^More filters/ });
  const popup = page.getByRole('dialog', { name: 'More filters' });
  const beforePopup = await height();
  const beforeList = await directory.boundingBox();
  await advanced.click();
  await expect(popup).toBeVisible();
  await expect.poll(height).toBe(beforePopup);
  expect(await directory.boundingBox()).toEqual(beforeList);
  const owner = popup.getByRole('combobox', { name: 'Ownership' });
  const source = popup.getByRole('combobox', { name: 'Data source' });
  await chooseOption(owner, 'indie');
  await chooseOption(source, 'osm');
  await expect.poll(() => new URL(page.url()).searchParams.get('own')).toBe('indie');
  await expect.poll(() => new URL(page.url()).searchParams.get('src')).toBe('osm');
  await page.keyboard.press('Escape');
  await expect(popup).toBeHidden();
  await expect(advanced).toBeFocused();
  await advanced.click();
  await expect(owner).toHaveAttribute('data-value', 'indie');
  await expect(source).toHaveAttribute('data-value', 'osm');
  await page.keyboard.press('Escape');
  for (const viewport of [{ width: 390, height: 844 }, { width: 320, height: 568 }, { width: 568, height: 320 }]) {
    await page.setViewportSize(viewport);
    await page.getByRole('tab', { name: /^List/ }).click();
    const walking = page.getByRole('button', { name: /Origin & walk/ });
    if (await walking.getAttribute('aria-expanded') !== 'true') await walking.click();
    await advanced.click();
    await expect(popup).toBeVisible();
    await expect.poll(async () => {
      const r = await popup.boundingBox();
      return !!r && r.x >= 0 && r.y >= 0 && r.x + r.width <= viewport.width && r.y + r.height <= viewport.height;
    }).toBe(true);
    await expect(owner).toHaveAttribute('data-value', 'indie');
    await expect(source).toHaveAttribute('data-value', 'osm');
    await page.keyboard.press('Escape');
    await expect(popup).toBeHidden();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(viewport.width);
    await expect.poll(() => directory.evaluate(el => el.clientHeight)).toBeGreaterThan(40);
  }
});

test('Insights opens from the finding under the count, filters by a row and closes with Escape', async ({ page }) => {
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.poi-item').first()).toBeVisible();
  const toggle = page.getByRole('button', { name: 'Insights', exact: true });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(page.locator('#explorer-insights')).toBeHidden();
  await toggle.click();
  const panel = page.locator('#explorer-insights');
  await expect(panel).toBeVisible();
  await expect(toggle).toHaveAttribute('aria-expanded', 'true');
  await expect(page).toHaveURL(/insights=1/);
  await expect(panel.getByRole('heading', { name: 'Insights' })).toBeFocused();
  await expect(panel.getByRole('heading', { name: 'Within reach' })).toBeVisible();
  await expect(panel.getByRole('heading', { name: 'Nearest' })).toBeVisible();

  const coffee = panel.locator('.insights-row', { hasText: 'Coffee' });
  await coffee.click();
  await expect(page).toHaveURL(/lens=food\.coffee/);
  await expect(coffee).toHaveAttribute('aria-pressed', 'true');

  await coffee.focus();
  await page.keyboard.press('Escape');
  await expect(panel).toBeHidden();
  await expect(page).not.toHaveURL(/insights=1/);
  await expect(toggle).toBeFocused();
});

test('Insights is its own pane on phones and follows Back and the breakpoint', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/?view=map&site=fixture_north&origin=point:main&mins=10', { waitUntil: 'domcontentloaded' });
  await expect(page.locator('.poi-item').first()).toBeVisible();
  const panel = page.locator('#explorer-insights');
  await page.getByRole('tab', { name: 'Insights' }).click();
  await expect(panel).toBeVisible();
  await expect(page.locator('#explorer-sidebar')).toBeHidden();
  await page.getByRole('tab', { name: 'Split' }).click();
  await expect(panel).toBeHidden();
  await expect(page).not.toHaveURL(/insights=1/);

  await page.getByRole('tab', { name: 'Insights' }).click();
  await expect(page).toHaveURL(/insights=1/);
  await page.goBack();
  await expect(panel).toBeHidden();
  await page.goForward();
  await expect(panel).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Insights' })).toHaveAttribute('aria-selected', 'true');

  // Widening keeps it open as the desktop sheet; narrowing again restores the pane.
  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(panel).toBeVisible();
  await expect(page.locator('#explorer-sidebar')).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(panel).toBeVisible();
  await expect(page.locator('#explorer-sidebar')).toBeHidden();
});
