import { expect, test } from '@playwright/test';

// A self-contained, wide one-page PDF. No paper fixture, backend or external font request.
function syntheticPdf(texts) {
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [' + texts.map((_, i) => (4 + 2 * i) + ' 0 R').join(' ') + '] /Count ' + texts.length + ' >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ...texts.flatMap((text, i) => {
      const content = 'BT /F1 24 Tf 30 550 Td (' + text + ') Tj ET';
      return [
        '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1100 600] /Resources << /Font << /F1 3 0 R >> >> /Contents ' + (5 + 2 * i) + ' 0 R >>',
        '<< /Length ' + content.length + ' >>\nstream\n' + content + '\nendstream',
      ];
    }),
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = objects.map((body, i) => {
    const offset = pdf.length;
    pdf += (i + 1) + ' 0 obj\n' + body + '\nendobj\n';
    return String(offset).padStart(10, '0') + ' 00000 n \n';
  });
  const xref = pdf.length;
  const size = objects.length + 1;
  pdf += 'xref\n0 ' + size + '\n0000000000 65535 f \n' + offsets.join('');
  return Buffer.from(pdf + 'trailer\n<< /Size ' + size + ' /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n');
}

async function mockCheck(page, check, pdf) {
  await page.route('**/api/**', route => {
    switch (new URL(route.request().url()).pathname) {
      case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
      case '/api/history': return route.fulfill({ json: [{ ...check, results: undefined }] });
      case '/api/history/' + check.id: return route.fulfill({ json: check });
      case '/api/paper-pdf/' + check.id: return pdf(route);
      case '/api/history/' + check.id + '/reextract-errors': return route.fulfill({ json: { operations: [] } });
      case '/api/llm-configs': return route.fulfill({ json: [] });
      default: return route.fulfill({ status: 404, json: {} });
    }
  });
}

async function openCheck(page, title) {
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click();
  await page.getByRole('region', { name: 'Recent checks' }).getByRole('button', { name: title, exact: true }).click();
}

async function openOriginal(page) {
  await page.getByRole('button', { name: 'More views' }).click();
  await page.getByText('Original document', { exact: true }).click();
}

test('original PDF fits its pane while the viewport shrinks and grows', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const ref = { ref_uid: 'wide-ref', entry_number: 1, title: 'Synthetic reference', status: 'verified',
    citation_context: 'Synthetic wide document' };
  const check = { id: 482, paper_title: 'Synthetic wide check', paper_source: 'wide.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: 1, results: [ref] };
  await mockCheck(page, check, route => route.fulfill({ contentType: 'application/pdf', body: syntheticPdf(['Synthetic wide document']) }));
  await page.goto('/');
  await openCheck(page, check.paper_title);
  await openOriginal(page);
  const viewer = page.getByRole('region', { name: 'Passages in document' });
  const canvas = viewer.locator('canvas');
  const geometry = () => canvas.evaluate(el => {
    const scroll = el.parentElement.parentElement.parentElement;
    const css = getComputedStyle(scroll);
    return { page: el.getBoundingClientRect().width, pane: scroll.clientWidth,
      content: scroll.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight), overflow: scroll.scrollWidth - scroll.clientWidth };
  });
  const expectFit = () => expect.poll(async () => {
    const { page: pdfWidth, content, overflow } = await geometry();
    return pdfWidth >= content - 10 && pdfWidth <= content && overflow <= 1;
  }).toBe(true);
  await expectFit();
  const desktop = await geometry();
  for (const width of [1050, 320, 1440]) {
    await page.setViewportSize({ width, height: 850 });
    await expectFit();
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(width);
    if (width === 320) {
      expect((await geometry()).page).toBeLessThan(desktop.page);
      await viewer.getByRole('button', { name: /Find/ }).click();
      await expect(viewer.getByRole('button', { name: 'Close (Esc)' })).toBeInViewport();
      await expect(viewer.getByRole('button', { name: 'Zoom in (+)' })).toBeInViewport();
    }
  }
  await expect.poll(async () => (await geometry()).page).toBeCloseTo(desktop.page, 0);
});


test('deep map selection reveals its bibliography entry, including repeated selection', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const results = Array.from({ length: 95 }, (_, i) => ({ ref_uid: 'deep-' + i, entry_number: i + 1,
    title: 'Synthetic reference ' + (i + 1), status: 'warning', warnings: [{ warning_type: 'year' }],
    citation_context: 'This is a distinct synthetic passage [' + (i + 1) + '].' }));
  const check = { id: 483, paper_title: 'Synthetic deep check', paper_source: 'deep.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: results.length, results };
  await mockCheck(page, check);
  await page.goto('/');
  await openCheck(page, check.paper_title);
  const paper = page.getByRole('region', { name: 'Document' });
  const grid = page.getByRole('list', { name: 'References by status' });
  const target = paper.getByRole('button', { name: /^\[84\].*Synthetic reference 84/ });
  const cell = grid.getByRole('button', { name: /^Reference 84:/ });
  await grid.getByRole('button', { name: /^Reference 1:/ }).click();
  await cell.click();
  await expect(target).toBeInViewport();
  await expect(target).toHaveAttribute('aria-pressed', 'true');
  await expect(paper.getByRole('heading', { name: 'References', exact: true })).not.toBeInViewport();
  // Scroll away while retaining the same selected row, then click it again.
  await paper.getByRole('heading', { name: 'References', exact: true }).scrollIntoViewIfNeeded();
  await expect(target).not.toBeInViewport();
  await cell.click();
  await expect(target).toBeInViewport();
});

test('deep PDF selection survives reload and delayed rendering, with A to B to B focus', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const texts = ['First synthetic passage', 'Uncited synthetic page', 'Deep synthetic passage', 'Final synthetic page'];
  const results = [0, 2].map((pos, i) => ({ ref_uid: 'pdf-' + i, entry_number: i + 1,
    title: 'Synthetic PDF reference ' + i, status: 'verified', citation_context: texts[pos] }));
  const check = { id: 484, paper_title: 'Synthetic PDF race check', paper_source: 'deep.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: results.length, results };
  let allowPdf;
  await mockCheck(page, check, async route => {
    await new Promise(resolve => { allowPdf = resolve; });
    await route.fulfill({ contentType: 'application/pdf', body: syntheticPdf(texts) });
  });
  await page.goto('/');
  for (let attempt = 0; attempt < 2; attempt++) {
    await openCheck(page, check.paper_title);
    await openOriginal(page);
    const viewer = page.getByRole('region', { name: 'Passages in document' });
    const raster = page.getByRole('group', { name: 'Reference status raster' });
    const cellA = raster.getByRole('button', { name: /^Reference 1:/ });
    const cellB = raster.getByRole('button', { name: /^Reference 2:/ });
    const markA = viewer.locator('[data-span="0"]').first();
    const markB = viewer.locator('[data-span="1"]').first();
    await cellA.click();
    if (attempt === 1) await cellB.click();
    await expect.poll(() => typeof allowPdf).toBe('function');
    allowPdf();
    allowPdf = undefined;
    if (attempt === 0) {
      await expect(markA).toBeInViewport();
      await cellB.click();
    }
    await expect(markB).toBeInViewport();
    await expect(markA).not.toBeInViewport();
    await cellB.click();
    await expect(markB).toBeInViewport();
    if (attempt === 0) await page.reload();
  }
});

test('reference map distinguishes returned results, list filters and reported total', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const results = Array.from({ length: 196 }, (_, i) => ({ ref_uid: 'map-' + i, entry_number: i + 1,
    title: 'Synthetic map reference ' + (i + 1), status: i < 12 ? 'warning' : 'verified',
    warnings: i < 12 ? [{ warning_type: 'year' }] : [], ...(i < 6 && { review_list: 'sample' }) }));
  const check = { id: 485, paper_title: 'Synthetic map counts', paper_source: 'map.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: 262, processed_refs: 196, results,
    reference_lists: [{ id: 'sample', name: 'Sample list' }] };
  await mockCheck(page, check);
  await page.goto('/');
  await openCheck(page, check.paper_title);
  const map = page.getByRole('complementary', { name: 'References overview' });
  const grid = map.getByRole('list', { name: 'References by status', exact: true });
  await expect(map.getByRole('heading', { name: '196 of 262 references available' })).toBeVisible();
  await expect(grid.getByRole('button')).toHaveCount(196);
  await map.getByRole('button', { name: /^Warning/ }).click();
  await expect(map.getByText('12 of 196 available references match the status filter')).toBeVisible();
  await expect(grid.getByRole('button')).toHaveCount(196);
  await expect(grid.locator('button:enabled')).toHaveCount(12);
  await map.getByRole('button', { name: 'Show all' }).click();
  await page.getByRole('tab', { name: /^Sample list/ }).click();
  await expect(map.getByText('6 of 196 available references are in this list')).toBeVisible();
  await expect(grid.getByRole('button')).toHaveCount(196);
  await expect(grid.locator('button:enabled')).toHaveCount(6);
});
