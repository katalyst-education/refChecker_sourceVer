import { test, expect } from '@playwright/test';
import { zipFile } from '../src/test/zipFile.js';
import { detailCheck, detailReferences } from '../src/spikes/detail-fixture.mjs';

const ordinary = { ...detailCheck(detailReferences()), processed_refs: 36 };
const LIMITS = { files: 100, file_bytes: 25 * 1024 * 1024, total_bytes: 500 * 1024 * 1024 };
const match = (state, reason, ...candidates) => ({ state, reason, candidates });
const file = (id, name, type, reference, found) => ({ id, name, type, size: 900 * id, archive: null, added_at: '2026-12-28 08:00:00', reference, match: found });

const threeFiles = () => [
  file(1, 'Kitchenham_2007_Guidelines_for_literature_reviews.pdf', 'PDF', 'r17', match('assigned', 'Title and author match.', 'r17')),
  file(2, 'Liu_2024_Lost_in_the_middle.html', 'HTML', null, match('uncertain', 'The title matches, but the year does not.', 'r19')),
  file(3, 'Notes.docx', 'DOCX', null, match('none', 'No reference with this title or identifier was found.')),
];

/** A server that stores assignments, by default with one file per kind of match. */
async function mockCheck(page, { check = ordinary, files = threeFiles() } = {}) {
  let removed = null;
  await page.route('**/api/**', route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/history') return route.fulfill({ json: [check] });
    if (path === '/api/history/40') {
      return route.fulfill({ json: removed ? { ...check, results: check.results.filter(item => item !== removed), removed_references: [{ reference: removed, position: 16 }] } : check });
    }
    if (path === '/api/history/40/reextract-errors') return route.fulfill({ json: { operations: [] } });
    if (path === '/api/check/40/attachments') return route.fulfill({ json: { files, limits: LIMITS } });
    if (path.startsWith('/api/history/40/references/') && request.method() === 'DELETE') {
      // Slow enough for the page to ask for the files too early.
      return new Promise(resolve => setTimeout(resolve, 400)).then(() => {
        removed = check.results.find(item => decodeURIComponent(path).endsWith(':' + item.ref_uid));
        Object.assign(files[0], { reference: null, match: match('none', 'Its reference is no longer in the list.') });
        return route.fulfill({ json: { removed: true, total_refs: 35, removed_reference: { reference: removed, position: 16 } } });
      });
    }
    const assigned = path.match(/^\/api\/check\/40\/attachments\/(\d+)\/reference$/);
    if (assigned && request.method() === 'PUT') {
      const target = files.find(item => item.id === Number(assigned[1]));
      target.reference = request.postDataJSON().ref_uid;
      target.match = target.reference ? match('chosen', 'You assigned this file.', target.reference) : match('cleared', 'You removed the assignment.');
      return route.fulfill({ json: target });
    }
    return route.fulfill({ status: 404, json: {} });
  });
}

const square = (page, number) => page.getByRole('list', { name: 'References by status' }).getByRole('button', { name: new RegExp('^Reference ' + number + ':') });
const block = page => page.getByRole('region', { name: /^Reference files of/ });

for (const width of [1440, 390]) {
  test('the file of the selected reference appears, others stay in the dialog (' + width + ' px)', async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await mockCheck(page);
    await page.goto('/');
    await page.getByRole('button', { name: ordinary.paper_title, exact: true }).click();
    const open = page.getByRole('button', { name: 'Reference files (3)' });
    await expect(open).toBeVisible();
    await expect(block(page)).toHaveCount(0); // [1] is selected and has no file.

    await square(page, 17).click();
    await expect(block(page)).toBeVisible();
    await expect(block(page).getByRole('link', { name: /^Open Kitchenham/ })).toHaveAttribute('href', '/api/check/40/attachments/1/file');
    await expect(block(page)).toContainText('Not used for verification yet.');
    await expect(page.getByRole('complementary', { name: 'References overview' }).getByRole('region', { name: /^Reference files of/ })).toHaveCount(width > 1100 ? 1 : 0);
    await square(page, 18).click();
    await expect(block(page)).toHaveCount(0);

    await open.click();
    const dialog = page.getByRole('dialog', { name: 'Reference files' });
    await dialog.getByRole('button', { name: /^Confirm \[19\]/ }).click();
    await expect(dialog.getByText('2 assigned to a reference', { exact: false })).toBeVisible();
    await dialog.getByLabel('Reference of Kitchenham', { exact: false }).selectOption({ label: 'Not assigned' });
    await expect(dialog.getByText('1 assigned to a reference', { exact: false })).toBeVisible();
    expect(await dialog.evaluate(node => node.scrollWidth - node.clientWidth), 'no sideways scrolling in the dialog').toBe(0);
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(open).toBeFocused();
    await square(page, 19).click();
    await expect(block(page)).toContainText('HTML');
    await expect(block(page).getByRole('link', { name: /^Open/ })).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), 'no sideways scrolling').toBeLessThanOrEqual(0);
  });
}

for (const view of ['document', 'Classic reference list', 'Corrections overview']) test('the dialog is up to date after a reference was removed (' + view + ')', async ({ page }) => {
  await mockCheck(page);
  await page.goto('/');
  await page.getByRole('button', { name: ordinary.paper_title, exact: true }).click();
  page.on('dialog', question => question.accept());
  if (view === 'document') {
    await square(page, 17).click();
    await page.locator('.sv-entry.is-selected .sv-entry__tool--danger').click();
    await page.getByRole('button', { name: 'Remove', exact: true }).click();
  } else {
    await page.getByRole('button', { name: 'More views' }).click();
    await page.getByRole('menuitem', { name: view }).click();
    await page.locator('.sv-altview').getByRole('button', { name: 'Remove', exact: true }).first().click();
  }
  await page.getByRole('button', { name: 'Reference files (3)' }).click();
  const dialog = page.getByRole('dialog', { name: 'Reference files' });
  await expect(dialog.getByText('Its reference is no longer in the list.')).toBeVisible();
  await expect(dialog.getByText('0 assigned to a reference', { exact: false })).toBeVisible();
});

for (const [width, height, count] of [[1366, 768, 5], [1280, 500, 36]]) {
  test('grid, legend and removed references can all be reached (' + width + '×' + height + ', ' + count + ' references)', async ({ page }) => {
    await page.setViewportSize({ width, height });
    const results = detailReferences().slice(0, count);
    const [first] = detailReferences();
    const gone = [201, 202, 203].map(number => ({ position: 0, reference: { ...first, ref_uid: 'r' + number, entry_number: number } }));
    const files = [file(1, 'Source.pdf', 'PDF', 'r2', match('assigned', 'Title and author match.', 'r2'))];
    await mockCheck(page, { check: { ...detailCheck(results), total_refs: count, processed_refs: count, removed_references: gone }, files });
    await page.goto('/');
    await page.getByRole('button', { name: ordinary.paper_title, exact: true }).click();
    await square(page, 2).click();
    if (count === 5) expect((await page.locator('.sv-grid').boundingBox()).height, 'two rows, no empty space').toBe(64);
    await page.getByText('Removed references (3)').click();
    await page.locator('main').filter({ has: page.locator('.sv-side') }).evaluate(node => { node.scrollTop = node.scrollHeight; });
    for (const name of [/^Unverified/, /^Restore/]) {
      const last = page.locator('.sv-side').getByRole('button', { name }).last();
      await last.scrollIntoViewIfNeeded();
      const free = await last.evaluate(node => { const box = node.getBoundingClientRect(); return node.contains(document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2)); });
      expect(free, name + ' is not covered').toBe(true);
    }
  });
}

for (const [width, height, count] of [[1440, 900, 1], [1366, 768, 1], [1366, 768, 7]]) {
  test('the files stay in view next to a long list (' + width + '×' + height + ', ' + count + ' files)', async ({ page }) => {
    await page.setViewportSize({ width, height });
    const [first] = detailReferences();
    const results = Array.from({ length: 120 }, (_, index) => ({ ...first, ref_uid: 'r' + (index + 1), id: index + 1, index, entry_number: index + 1 }));
    const files = Array.from({ length: count }, (_, index) => file(index + 1, 'Source_' + (index + 1) + '.pdf', 'PDF', 'r110', match('assigned', 'Title and author match.', 'r110')));
    await mockCheck(page, { check: { ...detailCheck(results), total_refs: 120, processed_refs: 120 }, files });
    await page.goto('/');
    await page.getByRole('button', { name: ordinary.paper_title, exact: true }).click();
    await square(page, 110).click();
    const link = block(page).getByRole('link', { name: 'Open Source_1.pdf' });
    const scroller = page.locator('main').filter({ has: page.locator('.sv-side') });
    for (const share of [0, 0.5, 1]) {
      await scroller.evaluate((node, part) => { node.scrollTop = part * (node.scrollHeight - node.clientHeight); }, share);
      await expect(link, 'scrolled to ' + share).toBeInViewport({ ratio: 1 });
      const box = await block(page).boundingBox();
      expect(box.y + box.height, 'the block ends in the window at ' + share).toBeLessThanOrEqual(height);
    }
    // In the middle of the page everything in the sidebar can be reached.
    await scroller.evaluate(node => { node.scrollTop = node.scrollHeight / 2; });
    await expect(page.getByRole('list', { name: 'Filter references by status' })).toBeInViewport({ ratio: 1 });
    await expect(square(page, 110), 'the selected square is not scrolled away').toBeInViewport();
  });
}

for (const [width, height] of [[1366, 768], [1440, 900], [1100, 700], [800, 768], [390, 844]]) {
  test('no floating button lies on the files (' + width + '×' + height + ')', async ({ page }) => {
    await page.setViewportSize({ width, height });
    const [first] = detailReferences();
    const results = Array.from({ length: 40 }, (_, index) => ({ ...first, ref_uid: 'r' + (index + 1), id: index + 1, index, entry_number: index + 1 }));
    const files = Array.from({ length: 7 }, (_, index) => file(index + 1, 'heliyon-flipped-classroom-heutagogy-' + (index + 1) + '-2020.pdf', 'PDF', 'r20', match('assigned', 'Title and author match.', 'r20')));
    await mockCheck(page, { check: { ...detailCheck(results), total_refs: 40, processed_refs: 40 }, files });
    await page.goto('/');
    await page.getByRole('button', { name: ordinary.paper_title, exact: true }).click();
    await square(page, 20).click();
    const inSidebar = width >= 1100;
    const buttons = [page.getByRole('button', { name: 'Scroll to top' }), page.getByRole('button', { name: /Debug Panel$/ })];
    const covers = (one, other) => one.x < other.x + other.width && other.x < one.x + one.width && one.y < other.y + other.height && other.y < one.y + one.height;
    /** What can be read or clicked: the lines of text and the links, or in the sidebar the block with its scroll bar. */
    const parts = () => block(page).evaluate((node, whole) => {
      const visible = node.getBoundingClientRect();
      if (whole) return [visible.toJSON()];
      const range = document.createRange();
      const texts = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      const found = [];
      while (texts.nextNode()) { range.selectNodeContents(texts.currentNode); found.push(...range.getClientRects()); }
      return [...found, ...[...node.querySelectorAll('a, svg')].map(item => item.getBoundingClientRect())].map(box => box.toJSON());
    }, inSidebar);
    const scroller = page.locator('main').filter({ has: page.locator('.sv-side') });

    for (const panel of ['closed', 'open']) {
      if (panel === 'open') await page.getByRole('button', { name: 'Show Debug Panel' }).click();
      for (const offset of [0.1, 0.5, 0.9]) {
        // Bring each part of the block to the height of the buttons; in the sidebar it stays there by itself.
        await block(page).evaluate((node, part) => {
          const main = node.closest('main'), box = node.getBoundingClientRect();
          main.scrollTop = Math.max(320, main.scrollTop + box.top + box.height * part - (window.innerHeight - 60));
        }, offset);
        await expect(buttons[0]).toBeVisible();
        const boxes = await parts();
        for (const button of buttons) {
          const box = await button.boundingBox();
          expect(boxes.filter(item => covers(item, box)), (await button.getAttribute('title')) + ' at ' + offset + ', panel ' + panel).toEqual([]);
        }
        if (panel === 'open' && inSidebar) {
          const logs = await page.getByRole('complementary', { name: 'Debug tools' }).locator('> div').boundingBox();
          expect(boxes.filter(item => covers(item, logs)), 'the open debug panel').toEqual([]);
          expect(logs.x, 'the panel stays in the window').toBeGreaterThanOrEqual(0);
        }
      }
    }
    expect(await scroller.evaluate(node => node.scrollWidth - node.clientWidth), 'no sideways scrolling').toBeLessThanOrEqual(0);
  });
}

test('a ZIP of reference files starts one check with the document, not a batch', async ({ page }) => {
  await mockCheck(page);
  const started = [];
  page.on('request', request => { if (request.method() === 'POST' && request.url().includes('/api/check')) started.push(request); });
  await page.goto('/');
  await page.locator('.sv-dropzone input[type="file"]').setInputFiles({ name: 'paper.docx', mimeType: 'application/octet-stream', buffer: Buffer.from('paper') });
  await page.getByRole('button', { name: 'Attach files' }).click();
  const dialog = page.getByRole('dialog', { name: 'Reference files' });
  const zip = Buffer.from(await zipFile('sources.zip', { 'a.pdf': 'a', 'data.xlsx': 'b', 'c.html': 'c' }).arrayBuffer());
  await dialog.getByLabel('Choose reference files').setInputFiles({ name: 'sources.zip', mimeType: 'application/zip', buffer: zip });
  await expect(dialog.getByRole('alert')).toContainText('data.xlsx: Only PDF, DOCX and HTML files can be attached.');
  await dialog.getByRole('button', { name: 'Remove a.pdf' }).click();
  await expect(dialog.getByRole('listitem')).toHaveCount(1);
  await dialog.getByRole('button', { name: 'Done' }).click();
  await page.getByRole('button', { name: 'Check references' }).click();
  await expect.poll(() => started.length).toBe(1);
  expect(new URL(started[0].url()).pathname).toBe('/api/check');
  const body = started[0].postDataBuffer().toString('latin1');
  expect(body).toContain('name="reference_files"; filename="sources.zip"');
  expect(body).toMatch(/name="reference_skip"\r\n\r\n\{"0":\[0,1\]\}/);
});
