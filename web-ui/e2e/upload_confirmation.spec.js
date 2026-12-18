import { expect, test } from '@playwright/test';

const paper = { name: 'synthetic.txt', mimeType: 'text/plain', content: 'Synthetic bibliography fixture' };
const otherPaper = { ...paper, name: 'second.txt' };
const unsupported = { ...paper, name: 'unsupported.png', mimeType: 'image/png' };
const folder = { id: 8, name: 'Synthetic course', check_count: 0 };

async function openUpload(page, pendingResponse) {
  const starts = [];
  await page.route('**/api/**', async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === 'POST' && /^\/api\/check(?:\/|$)/.test(path)) {
      starts.push(request);
      await pendingResponse;
      // Keep the form mounted so request counts can be checked after submission.
      return route.fulfill({ status: 400, json: { detail: 'Synthetic endpoint; no scan is run' } });
    }
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/history' || path === '/api/llm-configs') return route.fulfill({ json: [] });
    if (path === '/api/folders') return route.fulfill({ json: [folder] });
    return route.fulfill({ status: 404 });
  });
  await page.goto('/');
  const submit = page.getByRole('button', { name: 'Check references' });
  await expect(submit).toBeDisabled();
  return { starts, submit };
}

async function dropAt(page, destination, files) {
  await destination.scrollIntoViewIfNeeded();
  const dataTransfer = await page.evaluateHandle(fixtures => {
    const transfer = new DataTransfer();
    for (const { content, name, mimeType } of fixtures) {
      transfer.items.add(new File([content], name, { type: mimeType }));
    }
    return transfer;
  }, files);
  try {
    await page.locator('body').dispatchEvent('dragenter', { dataTransfer });
    await expect(page.getByText('Drop a paper to verify')).toBeVisible();
    // Target the element a pointer actually hits, not the obscured dropzone.
    await destination.evaluate((element, transfer) => {
      const { x, y, width, height } = element.getBoundingClientRect();
      const clientX = x + width / 2;
      const clientY = y + height / 2;
      for (const type of ['dragenter', 'dragover', 'drop']) {
        document.elementFromPoint(clientX, clientY).dispatchEvent(new DragEvent(type, {
          bubbles: true, cancelable: true, dataTransfer: transfer, clientX, clientY,
        }));
      }
    }, dataTransfer);
    await expect(page.getByText('Drop a paper to verify')).toHaveCount(0);
  } finally {
    await dataTransfer.dispose();
  }
}

async function submitAndReadMultipart(page, submit, starts, path) {
  expect(starts.map(request => new URL(request.url()).pathname)).toEqual([]);
  await submit.click();
  await expect(page.getByRole('alert')).toContainText('Could not start the check');
  expect(starts.map(request => new URL(request.url()).pathname)).toEqual([path]);
  return readMultipart(starts[0]);
}

function readMultipart(request) {
  const contentType = request.headers()['content-type'];
  expect(contentType).toMatch(/^multipart\/form-data; boundary=/);
  return new Response(request.postDataBuffer(), { headers: { 'Content-Type': contentType } }).formData();
}

for (const method of ['dropzone', 'upload-tab drop', 'picker']) {
  test(`single-file ${method} waits for confirmation and sends the selected file`, async ({ page }) => {
    const { starts, submit } = await openUpload(page);
    const panel = page.getByRole('tabpanel', { name: 'Upload file' });
    if (method === 'picker') {
      await panel.locator('input[type="file"]').setInputFiles({
        name: paper.name, mimeType: paper.mimeType, buffer: Buffer.from(paper.content),
      });
    } else if (method === 'dropzone') {
      await dropAt(page, panel.locator('.sv-dropzone'), [unsupported, paper]);
    } else {
      await dropAt(page, page.getByRole('tab', { name: 'Upload file' }), [unsupported, paper]);
    }

    await expect(panel.getByText(paper.name, { exact: true })).toBeVisible();
    await expect(panel.getByRole('button', { name: 'Choose different file' })).toBeVisible();
    // Both selection methods leave time to choose a destination.
    await page.getByLabel('Add to folder').selectOption({ label: folder.name });
    const form = await submitAndReadMultipart(page, submit, starts, '/api/check');
    expect(form.get('source_type')).toBe('file');
    expect(form.get('target_folder_id')).toBe(String(folder.id));
    expect(form.get('file').name).toBe(paper.name);
    expect(form.get('file').type).toBe(paper.mimeType);
    expect(await form.get('file').text()).toBe(paper.content);
  });
}

test('an empty file is refused before a check can start', async ({ page }) => {
  const { starts, submit } = await openUpload(page);
  const panel = page.getByRole('tabpanel', { name: 'Upload file' });
  await panel.locator('input[type="file"]').setInputFiles({ name: 'empty.txt', mimeType: 'text/plain', buffer: Buffer.alloc(0) });
  await expect(panel.getByRole('alert')).toHaveText('The file is empty. Choose a file with content.');
  await expect(submit).toBeDisabled();
  expect(starts).toEqual([]);
});

test('dropping over the bulk zone keeps every file and waits for batch confirmation', async ({ page }) => {
  const { starts } = await openUpload(page);
  await page.getByRole('tab', { name: 'Bulk' }).click();
  await dropAt(page, page.locator('.sv-dropzone--bulk'), [paper, otherPaper]);
  await expect(page.getByText('2 files ready')).toBeVisible();
  await page.getByLabel('Add to folder').selectOption({ label: folder.name });
  const submit = page.getByRole('button', { name: 'Check 2 files' });
  const form = await submitAndReadMultipart(page, submit, starts, '/api/check/batch/files');
  expect(form.getAll('files').map(file => file.name)).toEqual([paper.name, otherPaper.name]);
  expect(form.get('target_folder_id')).toBe(String(folder.id));
});

test('a drop outside the input card stages the file and waits for confirmation', async ({ page }) => {
  const { starts, submit } = await openUpload(page);
  await dropAt(page, page.getByRole('button', { name: 'Settings', exact: true }), [paper]);
  const panel = page.getByRole('tabpanel', { name: 'Upload file' });
  await expect(panel.getByText(paper.name, { exact: true })).toBeVisible();
  const form = await submitAndReadMultipart(page, submit, starts, '/api/check');
  expect(form.get('file').name).toBe(paper.name);
  expect(form.has('target_folder_id')).toBe(false);
});

test('a drop on the disabled zone does not replace a pending upload', async ({ page }) => {
  let releaseResponse;
  const pendingResponse = new Promise(resolve => { releaseResponse = resolve; });
  const { starts, submit } = await openUpload(page, pendingResponse);
  const zone = page.getByRole('tabpanel', { name: 'Upload file' }).locator('.sv-dropzone');
  try {
    await dropAt(page, zone, [paper]);
    expect(starts).toHaveLength(0);
    await submit.click();
    await expect(page.getByRole('button', { name: 'Starting…' })).toBeDisabled();
    await dropAt(page, zone, [otherPaper]);
    await expect(zone.getByText(paper.name, { exact: true })).toBeVisible();
  } finally {
    releaseResponse();
  }
  await expect(page.getByRole('alert')).toContainText('Could not start the check');
  expect(starts).toHaveLength(1);
});
