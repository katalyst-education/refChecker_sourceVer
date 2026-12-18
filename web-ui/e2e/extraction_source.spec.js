import { expect, test } from '@playwright/test';
import { openRecentCheck } from './helpers.js';

const docx = {
  id: 42,
  paper_title: 'synthetic.docx',
  paper_source: 'uploads/session_synthetic.docx.txt',
  source_type: 'file',
  original_filename: 'synthetic.docx',
  session_id: 'synthetic-session',
  timestamp: '2026-12-15T12:00:00Z',
  total_refs: 0,
  results: [],
};
const completed = { ...docx, status: 'completed', bibliography_source_kind: 'text', extraction_method: 'text' };

async function mockApi(page, initialCheck) {
  let check = initialCheck;
  let socket;
  await page.routeWebSocket(`**/api/ws/${docx.session_id}`, ws => { socket = ws; });
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [] });
    if (path === '/api/history') return route.fulfill({ json: check ? [check] : [] });
    if (path === '/api/history/42' && check) return route.fulfill({ json: check });
    if (path === '/api/check' && route.request().method() === 'POST') {
      check = { ...docx, status: 'in_progress' };
      return route.fulfill({ json: { check_id: docx.id, session_id: docx.session_id } });
    }
    return route.fulfill({ status: 404 });
  });
  return async () => {
    await expect.poll(() => !!socket).toBe(true);
    check = completed;
    socket.send(JSON.stringify({
      type: 'completed', check_id: docx.id, session_id: docx.session_id, total_refs: 0, extraction_method: 'text',
    }));
  };
}

const extractionLine = page => page.getByText(/^Extraction:/);

async function openCheckDetails(page) {
  await page.getByRole('button', { name: 'More views' }).click();
  await page.getByRole('menuitem', { name: 'Check details' }).click();
}

test('DOCX keeps its upload label when a live check completes', async ({ page }) => {
  const finish = await mockApi(page);
  await page.goto('/');
  await page.getByRole('tabpanel', { name: 'Upload file' }).locator('input[type="file"]').setInputFiles({
    name: docx.original_filename,
    mimeType: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    // The start route is mocked; no parser or external lookup runs.
    buffer: Buffer.from('Synthetic upload payload'),
  });
  await page.getByRole('button', { name: 'Check references' }).click();
  await openCheckDetails(page);
  await expect(extractionLine(page)).toHaveText('Extraction: Uploaded file');
  await finish();
  await expect(page.getByText('Check completed', { exact: true })).toBeVisible();
  await expect(extractionLine(page)).toHaveText('Extraction: Uploaded file');
  await expect(extractionLine(page).getByRole('link')).toHaveAttribute('href', '/api/file/42');
});

test('completed DOCX is still labeled as an upload when opened from History', async ({ page }) => {
  await mockApi(page, completed);
  await page.goto('/');
  await openRecentCheck(page, docx.paper_title);
  await openCheckDetails(page);
  await expect(extractionLine(page)).toHaveText('Extraction: Uploaded file');
  await expect(extractionLine(page).getByRole('link')).toHaveAttribute('href', '/api/file/42');
});
