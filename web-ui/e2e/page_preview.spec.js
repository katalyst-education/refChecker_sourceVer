import { expect, test } from '@playwright/test';

const PAGES = 3;
const WINDOWS = [[1200, 750], [1440, 900], [1920, 1080], [390, 844]];
// Where the synthetic page shows the word, as fractions of the page: left, top, right, bottom.
const WORD = [0.4, 0.373, 0.5, 0.385];

const pageImage = () => {
  const [left, top, right, bottom] = WORD;
  return '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="2263"><rect width="1600" height="2263" fill="#fff"/>'
    + `<rect x="${left * 1600}" y="${top * 2263}" width="${(right - left) * 1600}" height="${(bottom - top) * 2263}" fill="#246"/></svg>`;
};

async function openPreview(page, pageCount, { word = WORD, text = 'A synthetic word.' } = {}) {
  const check = { id: 485, paper_title: 'Synthetic page preview', paper_source: 'preview.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: 1,
    results: [{ ref_uid: 'preview-ref', entry_number: 1, title: 'Synthetic reference', status: 'verified' }] };
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (/^\/api\/(thumbnail\/485|preview\/485(\/page\/\d+)?)$/.test(path)) {
      return route.fulfill({ contentType: 'image/svg+xml', body: pageImage() });
    }
    switch (path) {
      case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
      case '/api/history': return route.fulfill({ json: [{ ...check, results: undefined }] });
      case '/api/history/485': return route.fulfill({ json: check });
      case '/api/preview/485/page-count': return route.fulfill({ json: { count: pageCount } });
      case '/api/paper-text/485': return route.fulfill({ json: { available: true, text } });
      case '/api/preview/485/locate':
        return route.fulfill({ json: { results: [{ found: true, page: 1, rects: [word], span_index: 0 }] } });
      case '/api/llm-configs': return route.fulfill({ json: [] });
      default: return route.fulfill({ status: 404, json: {} });
    }
  });
  await page.setViewportSize({ width: 1200, height: 750 });
  await page.goto('/');
  await page.getByRole('region', { name: 'Recent checks' }).getByRole('button', { name: check.paper_title, exact: true }).click();
  await page.getByRole('button', { name: 'More views' }).click();
  await page.getByText('Check details', { exact: true }).click();
  await page.getByAltText('Paper thumbnail').click();
}

test('pages of the preview do not cover each other and a match is marked where it is', async ({ page }) => {
  await openPreview(page, PAGES);
  const images = page.getByAltText(/^Page \d of 3$/);
  await expect(images).toHaveCount(PAGES);
  await page.getByTitle('Find in document').click();
  await page.getByPlaceholder('Find in document').fill('synthetic word');
  const mark = page.getByTitle('Search match');
  await expect(mark).toHaveCount(1);

  const geometry = () => images.evaluateAll(all => {
    const box = element => {
      const { left, top, width, height } = element.getBoundingClientRect();
      return { left, top, width, height };
    };
    const marked = document.querySelector('[title="Search match"]');
    return { loaded: all.every(image => image.naturalWidth === 1600), pages: all.map(box), mark: box(marked) };
  });
  const measured = [];
  for (const zoom of ['100 %', '125 %']) {
    if (zoom !== '100 %') await page.getByTitle('Zoom in (+)').click();
    for (const [width, height] of WINDOWS) {
      await page.setViewportSize({ width, height });
      // Pages below the window load when they come near it.
      for (let index = 0; index < PAGES; index += 1) await images.nth(index).scrollIntoViewIfNeeded();
      await expect.poll(async () => (await geometry()).loaded).toBe(true);
      const { pages, mark: marked } = await geometry();
      const gaps = pages.slice(1).map((next, index) => next.top - pages[index].top - pages[index].height);
      const share = [(marked.left - pages[1].left) / pages[1].width, (marked.top - pages[1].top) / pages[1].height,
        marked.width / pages[1].width, marked.height / pages[1].height];
      measured.push({ window: `${width}x${height}`, zoom, page: [pages[0].width, pages[0].height].map(Math.round),
        gaps: gaps.map(Math.round), mark: share.map(value => +value.toFixed(3)) });
    }
  }
  console.log('Page preview (px, share of the page):', JSON.stringify(measured));

  for (const { window, zoom, page: size, gaps, mark: share } of measured) {
    const place = `${window} at ${zoom}`;
    expect(size[1] / size[0], place).toBeCloseTo(2263 / 1600, 1);
    for (const gap of gaps) expect(gap, place).toBeGreaterThanOrEqual(0);
    [WORD[0], WORD[1], WORD[2] - WORD[0], WORD[3] - WORD[1]].forEach((expected, index) =>
      expect(Math.abs(share[index] - expected), place).toBeLessThan(0.003));
  }
});

const ZOOMS = [['in', 'Zoom in (+)', 0, '125%'], ['out', 'Zoom out (−)', 2, '125%'], ['reset', 'Reset zoom / fit', 2, '100%'], ['by pinching', null, 0, '122%']];
for (const [mode, [name, control, before100, level]] of ['search match', 'window centre'].flatMap(mode => ZOOMS.map(zoom => [mode, zoom]))) {
  test(`zoom ${name} keeps the ${mode} in the same place`, async ({ page }) => {
    await openPreview(page, PAGES);
    const images = page.getByAltText(/^Page \d of 3$/);
    for (let index = 0; index < PAGES; index += 1) await images.nth(index).scrollIntoViewIfNeeded();
    await expect.poll(() => images.evaluateAll(all => all.every(image => image.naturalWidth === 1600))).toBe(true);
    const second = images.nth(1);
    const mark = page.getByTitle('Search match');
    const withMatch = mode === 'search match';
    if (withMatch) {
      await page.getByTitle('Find in document').click();
      await page.getByPlaceholder('Find in document').fill('synthetic word');
      await expect(mark).toHaveCount(1);
      // Let the search's smooth jump finish before setting the scroll position.
      await expect.poll(async () => { const { y, height } = await mark.boundingBox(); return Math.abs(y + height / 2 - 375); }).toBeLessThan(3);
    }
    for (let step = 0; step < before100; step += 1) await page.getByTitle('Zoom in (+)').click();
    await second.evaluate((element, top) => {
      const view = element.closest('[data-page-index]').parentElement.parentElement;
      view.scrollBy({ top: element.getBoundingClientRect().top - top, behavior: 'instant' });
    }, withMatch ? (before100 ? -350 : -35) : -620);
    if (withMatch) await expect(mark).toBeInViewport();
    const point = withMatch ? async () => {
      const { x, y, width, height } = await mark.boundingBox();
      return [x + width / 2, y + height / 2];
    } : () => second.evaluate(element => {
      const { left, top, width, height } = element.getBoundingClientRect();
      return [(innerWidth / 2 - left) / width, (innerHeight / 2 - top) / height];
    });
    const before = await point();
    if (control) await page.getByTitle(control).click();
    else await second.evaluate(element => element.dispatchEvent(new WheelEvent('wheel', { deltaY: -20, ctrlKey: true, bubbles: true, cancelable: true })));
    await expect(page.getByTitle('Reset zoom / fit')).toHaveText(level);
    const after = await point();
    console.log(`Zoom anchor (${name}, ${mode}):`, JSON.stringify({ before, after }));
    const tolerance = withMatch ? 2 : 0.003;
    for (const axis of [0, 1]) expect(Math.abs(after[axis] - before[axis])).toBeLessThan(tolerance);
  });
}

test('a search shows a match low on the page and counts words with ligatures', async ({ page }) => {
  await openPreview(page, PAGES, { word: [0.4, 0.8, 0.5, 0.812], text: 'Die Ober\uFB02ächenspannung ist de\uFB01niert.' });
  const images = page.getByAltText(/^Page \d of 3$/);
  for (let index = 0; index < PAGES; index += 1) await images.nth(index).scrollIntoViewIfNeeded();
  await page.getByTitle('Find in document').click();
  await page.getByPlaceholder('Find in document').fill('Oberflächenspannung');
  await expect(page.getByText('1/1', { exact: true })).toBeVisible();
  await expect.poll(async () => (await page.getByTitle('Search match').boundingBox()).y).toBeLessThan(700);
  expect((await page.getByTitle('Search match').boundingBox()).y).toBeGreaterThan(0);
});

test('a single preview image fits the window', async ({ page }) => {
  await openPreview(page, 0);
  const image = page.getByAltText('Paper preview');
  const measured = [];
  for (const [width, height] of WINDOWS) {
    await page.setViewportSize({ width, height });
    await expect.poll(() => image.evaluate(element => element.naturalWidth)).toBe(1600);
    const box = await image.boundingBox();
    measured.push({ window: `${width}x${height}`, x: box.x, y: box.y, width: box.width, height: box.height });
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height).toBeLessThanOrEqual(height);
  }
  console.log('Single preview (px):', JSON.stringify(measured));
});
