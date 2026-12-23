import { test, expect } from '@playwright/test';
import { detailCheck, detailReferences } from '../src/spikes/detail-fixture.mjs';
import { openRecentCheck } from './helpers.js';

const TITLE = 'A Systematic Mapping Study of Reliable Referencing';
const STORAGE = 'sourceverifier.document-widths.v1';

async function mockCheck(page) {
  const check = detailCheck(detailReferences());
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [] });
    if (path === '/api/history') return route.fulfill({ json: [check] });
    if (path === '/api/history/40') return route.fulfill({ json: check });
    return route.fulfill({ status: 404, json: { detail: 'Not in the fixture' } });
  });
  await page.goto('/');
  await openRecentCheck(page, TITLE);
}

async function reloadCheck(page) {
  // Reload restores the selected check directly, not the Recent checks list.
  await page.reload();
  await expect(page).toHaveURL('/check/40');
}

const width = async locator => (await locator.boundingBox()).width;
const expectWidth = (locator, target) => expect.poll(async () => Math.abs(await width(locator) - target)).toBeLessThan(0.06);
const scrollTop = main => main.evaluate(element => element.scrollTop);

async function startDrag(page, handle) {
  const box = await handle.boundingBox();
  const x = box.x + box.width / 2;
  const y = Math.max(box.y, 100) + 60;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await expect(handle).toHaveAttribute('data-dragging', 'true');
  return { x, y };
}

async function drag(page, handle, delta) {
  const { x, y } = await startDrag(page, handle);
  await page.mouse.move(x + delta, y + 100, { steps: 4 });
  await page.mouse.up();
  await expect(handle).not.toHaveAttribute('data-dragging', 'true');
}

async function expectConnector(main, paper, slot) {
  const entry = paper.locator('.sv-entry.is-selected');
  const connector = slot.locator('.sv-connector');
  await expect(connector).toBeVisible();
  await expect.poll(async () => {
    const [{ y, height }, line, card, canvas, documentBox] = await Promise.all([
      entry.boundingBox(), connector.boundingBox(), slot.boundingBox(), main.locator('.sv-canvas__flow').boundingBox(), paper.boundingBox(),
    ]);
    const center = y + height / 2;
    const cardY = Math.max(canvas.y + 16, center - Math.min(230, Math.max(24, Math.round(card.height) - 40)));
    return Math.max(Math.abs(line.y - center), Math.abs(line.x - documentBox.x - documentBox.width),
      Math.abs(line.x + line.width - card.x), Math.abs(card.y - cardY));
  }).toBeLessThan(1.1);
}

async function expectNoOverflow(main) {
  await expect.poll(() => main.evaluate(element => Math.max(
    document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ...[element, ...element.querySelectorAll('.sv-detail, .sv-canvas, .sv-paper, .sv-card, .sv-side')]
      .map(node => node.scrollWidth - node.clientWidth),
  ))).toBe(0);
}

test('document splitters resize independently and persist only the intended widths', async ({ page }) => {
  await page.setViewportSize({ width: 2680, height: 1000 });
  await mockCheck(page);
  const main = page.getByRole('main', { name: 'SourceVerifier check workspace' });
  const paper = main.getByRole('region', { name: 'Document' });
  const legend = main.getByRole('complementary', { name: 'References overview' });
  const slot = main.locator('.sv-canvas__aside');
  const cardHandle = main.getByRole('separator', { name: 'Resize document and change card' });
  const legendHandle = main.getByRole('separator', { name: 'Resize canvas and references overview' });
  const selectReference = () => paper.getByRole('button', { name: /^\[4\] / }).click();
  const expectRanges = async (card, side) => {
    for (const [handle, [min, max, now]] of [[cardHandle, card], [legendHandle, side]]) {
      await expect(handle).toHaveAttribute('aria-orientation', 'vertical');
      await expect(handle).toHaveAttribute('aria-valuemin', String(min));
      await expect(handle).toHaveAttribute('aria-valuemax', String(max));
      await expect(handle).toHaveAttribute('aria-valuenow', String(now));
    }
  };

  await expectRanges([260, 1000, 372], [220, 1000, 272]);
  const initialPaper = await width(paper);
  await selectReference();
  await expectWidth(paper, initialPaper);
  await expectWidth(slot, 372);
  await expectConnector(main, paper, slot);
  await main.evaluate(element => { element.scrollTop = 160; });
  const before = await scrollTop(main);
  expect(before).toBeGreaterThan(0);

  // Live update with capture: y leaves the initial pointer-down position; moving far right hits the min.
  const first = await startDrag(page, cardHandle);
  await expect(paper).toHaveCSS('user-select', 'none');
  await page.mouse.move(first.x + 450, first.y + 150, { steps: 6 });
  await expectWidth(slot, 260);
  await expectWidth(legend, 272);
  await expectWidth(paper, initialPaper + 112);
  await expectConnector(main, paper, slot);
  await page.mouse.up();
  await expect(paper).toHaveCSS('user-select', 'auto');
  expect(await scrollTop(main)).toBe(before);
  await drag(page, cardHandle, -850);
  await expectWidth(slot, 1000);
  await expectWidth(legend, 272);
  await expectConnector(main, paper, slot);

  await drag(page, legendHandle, 175);
  await expectWidth(legend, 220);
  await expectWidth(slot, 1000);
  await drag(page, legendHandle, -850);
  await expectWidth(legend, 1000);
  await expectWidth(slot, 1000);
  await expectConnector(main, paper, slot);
  expect(await scrollTop(main)).toBe(before);

  // The keyboard moves the actual boundary in the indicated direction.
  const beforeCard = (await cardHandle.boundingBox()).x;
  await cardHandle.press('ArrowRight');
  await expect(cardHandle).toBeFocused();
  expect((await cardHandle.boundingBox()).x - beforeCard).toBeCloseTo(8);
  await expectWidth(slot, 992);
  const beforeLegend = (await legendHandle.boundingBox()).x;
  await legendHandle.press('Shift+ArrowRight');
  expect((await legendHandle.boundingBox()).x - beforeLegend).toBeCloseTo(32);
  await expectWidth(legend, 968);
  await legendHandle.press('Shift+ArrowLeft');
  await cardHandle.press('ArrowLeft');
  await expectRanges([260, 1000, 1000], [220, 1000, 1000]);
  await expectWidth(paper, initialPaper - (1000 - 372) - (1000 - 272));
  expect(await width(paper)).toBeGreaterThanOrEqual(420);

  // At this width only the legend can reach 1000px; the card yields to the paper.
  await page.setViewportSize({ width: 2350, height: 950 });
  const clampedCard = (await width(main.locator('.sv-docview'))) - (55 + 24 + 18 + 420 + 1000);
  expect(clampedCard).toBeLessThan(1000);
  expect(clampedCard).toBeGreaterThan(260);
  const ariaCard = Math.round(clampedCard * 100) / 100;
  await expectRanges([260, ariaCard, ariaCard], [220, 1000, 1000]);
  await expectWidth(slot, clampedCard);
  await expectWidth(paper, 420);

  await page.setViewportSize({ width: 1100, height: 950 });
  // Use measured workspace width (classic scrollbars can reduce it) and the
  // original 1100px desktop padding, gap and default side tracks.
  const breakpointPaper = (await width(main.locator('.sv-docview'))) - (1100 * 0.038 + 24 + 18 + 300 + 272);
  expect(breakpointPaper).toBeLessThan(420);
  await expectWidth(slot, 260);
  await expectWidth(legend, 312);
  await expectWidth(paper, breakpointPaper);
  await expectRanges([260, 260, 260], [220, 312, 312]);
  await expectConnector(main, paper, slot);
  await expectNoOverflow(main);
  expect(await page.evaluate(key => JSON.parse(localStorage.getItem(key)), STORAGE)).toEqual({ card: 1000, legend: 1000 });
  console.log('1100px clamped paper/card/legend:', await width(paper), await width(slot), await width(legend));

  await page.setViewportSize({ width: 1099, height: 950 });
  await expect(cardHandle).toHaveCount(0);
  await expect(legendHandle).toHaveCount(0);
  await expect(slot).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  const card = paper.getByRole('article', { name: /^Retrieved & Included Papers/ });
  await expect(card).toBeVisible();
  const [paperBox, cardBox, legendBox] = await Promise.all([paper.boundingBox(), card.boundingBox(), legend.boundingBox()]);
  expect(cardBox.x).toBeGreaterThanOrEqual(paperBox.x);
  expect(cardBox.x + cardBox.width).toBeLessThanOrEqual(paperBox.x + paperBox.width);
  expect(legendBox.y).toBeGreaterThanOrEqual(paperBox.y + paperBox.height);
  await expectNoOverflow(main);

  await page.setViewportSize({ width: 2680, height: 1000 });
  await expectWidth(slot, 1000);
  await expectWidth(legend, 1000);
  await expectConnector(main, paper, slot);
  await reloadCheck(page);
  await selectReference();
  await expectWidth(slot, 1000);
  await expectWidth(legend, 1000);

  // Reset only the operated splitter (the other preference and visible width survive).
  await legendHandle.dblclick();
  await expectWidth(legend, 272);
  await expectWidth(slot, 1000);
  expect(await page.evaluate(key => JSON.parse(localStorage.getItem(key)), STORAGE)).toEqual({ card: 1000 });
  await legendHandle.press('End');
  await cardHandle.dblclick();
  await expectWidth(slot, 372);
  await expectWidth(legend, 1000);
  expect(await page.evaluate(key => JSON.parse(localStorage.getItem(key)), STORAGE)).toEqual({ legend: 1000 });
  await legendHandle.dblclick();
  await expectWidth(legend, 272);
  await expectWidth(paper, initialPaper);
  await expectConnector(main, paper, slot);
  await page.setViewportSize({ width: 1100, height: 950 });
  await expectRanges([260, 300, 300], [220, 272, 272]);
  await expectWidth(paper, breakpointPaper);
  await expectWidth(slot, 300);
  await expectWidth(legend, 272);
  await expectNoOverflow(main);
  console.log('1100px default paper/card/legend:', await width(paper), await width(slot), await width(legend));
});

test('focused document separators advertise Enter to reset only their own width', async ({ page }) => {
  await page.setViewportSize({ width: 2680, height: 1000 });
  await mockCheck(page);
  const card = page.getByRole('separator', { name: 'Resize document and change card' });
  const legend = page.getByRole('separator', { name: 'Resize canvas and references overview' });
  const preferences = () => page.evaluate(key => JSON.parse(localStorage.getItem(key)), STORAGE);
  const resetWithKeyboard = async handle => {
    await handle.press('Shift+Tab');
    await page.keyboard.press('Tab');
    await expect(handle).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(handle).toBeFocused();
  };

  await card.press('End');
  await legend.press('End');
  expect(await preferences()).toEqual({ card: 1000, legend: 1000 });
  await reloadCheck(page);

  await resetWithKeyboard(legend);
  await expect(legend).toHaveAttribute('aria-valuenow', '272');
  await expect(card).toHaveAttribute('aria-valuenow', '1000');
  expect(await preferences()).toEqual({ card: 1000 });
  await expect(legend).toHaveAttribute('aria-keyshortcuts', 'Enter');
  await expect(legend).toHaveAccessibleDescription(/press enter to reset width/i);
  await expect(legend.getByText(/press enter to reset width/i)).toBeVisible();
  await reloadCheck(page);
  await expect(legend).toHaveAttribute('aria-valuenow', '272');
  await expect(card).toHaveAttribute('aria-valuenow', '1000');

  await legend.press('End');
  await resetWithKeyboard(card);
  await expect(card).toHaveAttribute('aria-valuenow', '372');
  await expect(legend).toHaveAttribute('aria-valuenow', '1000');
  expect(await preferences()).toEqual({ legend: 1000 });
  await reloadCheck(page);
  await expect(card).toHaveAttribute('aria-valuenow', '372');
  await expect(legend).toHaveAttribute('aria-valuenow', '1000');
});

test('document splitter ends cleanly on pointer cancellation, lost capture and stacking', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockCheck(page);
  const handle = page.getByRole('separator', { name: 'Resize document and change card' });
  const paper = page.getByRole('region', { name: 'Document' });
  // Record the real active pointer in order to cancel/release the actual capture.
  await handle.evaluate(element => element.addEventListener('pointerdown', event => { element.pointerId = event.pointerId; }));
  for (const cancel of [true, false]) {
    const { x, y } = await startDrag(page, handle);
    await page.mouse.move(x - 25, y);
    await expect(paper).toHaveCSS('user-select', 'none');
    await handle.evaluate((element, cancelPointer) => {
      if (cancelPointer) element.dispatchEvent(new PointerEvent('pointercancel', { bubbles: true, pointerId: element.pointerId }));
      else element.releasePointerCapture(element.pointerId);
    }, cancel);
    await page.mouse.move(x - 70, y);
    await expect(handle).not.toHaveAttribute('data-dragging', 'true');
    await expect(paper).toHaveCSS('user-select', 'auto');
    await page.mouse.up();
  }
  await startDrag(page, handle);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(handle).toHaveCount(0);
  await expect(paper).toHaveCSS('user-select', 'auto');
  await page.mouse.up();
  await page.setViewportSize({ width: 1440, height: 900 });
  await drag(page, handle, 35);
});
