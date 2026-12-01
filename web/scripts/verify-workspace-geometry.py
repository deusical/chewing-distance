"""Optional live-browser layout regression check (requires Python Playwright).

Start the web dev server, then run:
  python scripts/verify-workspace-geometry.py --url http://localhost:5178
Add --screenshots <directory> to save viewport and end-of-scroll images.
"""

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


CASES = {
    'rankings': ('view=rankings&col=universities&rlayout=split&compare=uc_berkeley,ucla,ucsd,uc_davis', '.rankings-workspace-shell'),
    'curves': ('view=compare&compare=uc_berkeley,ucla,ucsd,uc_davis&corigin=point', '.compare-control-card'),
    'maps': ('view=compare&compare=uc_berkeley,ucla&cview=maps&corigin=point', '.compare-spatial-map-stage'),
}
VIEWPORTS = [(2048, 1122), (1600, 900), (1280, 650), (768, 1024), (390, 844)]

MEASURE = """() => {
  const canvas = document.querySelector('.analysis-workspace-page');
  const scroll = canvas.querySelector('.analysis-workspace-scroll');
  const content = scroll.firstElementChild;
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
}"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://localhost:5178')
    parser.add_argument('--screenshots', type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(device_scale_factor=1)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        for width, height in VIEWPORTS:
            page.set_viewport_size({'width': width, 'height': height})
            gutter = 16 if width > 1180 else 12 if width > 560 else 10
            for name, (query, ready) in CASES.items():
                page.goto(f'{args.url.rstrip("/")}/?{query}', wait_until='domcontentloaded', timeout=60_000)
                page.locator(ready).first.wait_for(timeout=60_000)
                if name == 'rankings':
                    page.locator('.rankings-table-panel tbody tr').first.wait_for(timeout=60_000)
                if name == 'maps':
                    page.locator('.compare-spatial-map-stage .leaflet-container').first.wait_for(timeout=60_000)
                page.evaluate('document.fonts.ready')
                measured = page.evaluate(MEASURE)
                label = f'{name}-{width}x{height}'
                print(label, measured, flush=True)
                for edge in ('top', 'bottom', 'left', 'right'):
                    assert abs(measured[edge] - gutter) <= 1, (label, edge, measured)
                assert measured['documentWidth'] <= width, (label, measured)
                if width > 1180 and height >= 900 and name != 'curves':
                    assert measured['overflow'] <= 1, (label, 'fit viewport', measured)
                if args.screenshots:
                    page.screenshot(path=str(args.screenshots / f'{label}.png'))
                    if measured['overflow'] > 1:
                        page.locator('.analysis-workspace-scroll').evaluate('(scroll) => scroll.scrollTop = scroll.scrollHeight')
                        page.screenshot(path=str(args.screenshots / f'{label}-end.png'))
        browser.close()
        assert not errors, errors


if __name__ == '__main__':
    main()
