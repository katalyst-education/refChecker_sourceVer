import { test, expect } from '@playwright/test';
import { zipFile } from '../src/test/zipFile.js';
import { detailCheck, detailReferences } from '../src/spikes/detail-fixture.mjs';

const check = { ...detailCheck(detailReferences()), processed_refs: 36 };
const LIMITS = { files: 100, file_bytes: 25 * 1024 * 1024, total_bytes: 500 * 1024 * 1024 };
const match = (state, reason, ...candidates) => ({ state, reason, candidates });
const file = (id, name, type, reference, found) => ({ id, name, type, size: 900 * id, archive: null, added_at: '2026-12-28 08:00:00', reference, match: found });

/** A server that stores assignments, with one file per kind of match. */
async function mockCheck(page) {
  const files = [
    file(1, 'Kitchenham_2007_Guidelines_for_literature_reviews.pdf', 'PDF', 'r17', match('assigned', 'Title and author match.', 'r17')),
    file(2, 'Liu_2024_Lost_in_the_middle.html', 'HTML', null, match('uncertain', 'The title matches, but the year does not.', 'r19')),
    file(3, 'Notes.docx', 'DOCX', null, match('none', 'No reference with this title or identifier was found.')),
  ];
  await page.route('**/api/**', route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/history') return route.fulfill({ json: [check] });
    if (path === '/api/history/40') return route.fulfill({ json: check });
    if (path === '/api/history/40/reextract-errors') return route.fulfill({ json: { operations: [] } });
    if (path === '/api/check/40/attachments') return route.fulfill({ json: { files, limits: LIMITS } });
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
    await page.getByRole('button', { name: check.paper_title, exact: true }).click();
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
