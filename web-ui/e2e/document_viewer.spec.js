import { expect, test } from '@playwright/test';

// A self-contained, wide one-page PDF. No paper fixture, backend or external font request.
function widePdf() {
  const content = 'BT /F1 24 Tf 30 550 Td (Synthetic wide document) Tj ET';
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1100 600] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    '<< /Length ' + content.length + ' >>\nstream\n' + content + '\nendstream',
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = objects.map((body, i) => {
    const offset = pdf.length;
    pdf += (i + 1) + ' 0 obj\n' + body + '\nendobj\n';
    return String(offset).padStart(10, '0') + ' 00000 n \n';
  });
  const xref = pdf.length;
  pdf += 'xref\n0 6\n0000000000 65535 f \n' + offsets.join('');
  return Buffer.from(pdf + 'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n');
}

test('original PDF fits its pane while the viewport shrinks and grows', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const ref = { ref_uid: 'wide-ref', entry_number: 1, title: 'Synthetic reference', status: 'verified',
    citation_context: 'Synthetic wide document' };
  const check = { id: 482, paper_title: 'Synthetic wide check', paper_source: 'wide.pdf', source_type: 'file',
    timestamp: new Date().toISOString(), status: 'completed', total_refs: 1, results: [ref] };
  await page.route('**/api/**', route => {
    switch (new URL(route.request().url()).pathname) {
      case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
      case '/api/history': return route.fulfill({ json: [check] });
      case '/api/history/482': return route.fulfill({ json: check });
      case '/api/paper-pdf/482': return route.fulfill({ contentType: 'application/pdf', body: widePdf() });
      case '/api/history/482/reextract-errors': return route.fulfill({ json: { operations: [] } });
      case '/api/llm-configs': return route.fulfill({ json: [] });
      default: return route.fulfill({ status: 404, json: {} });
    }
  });
  await page.goto('/');
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click();
  await page.getByRole('region', { name: 'Recent checks' }).getByRole('button', { name: check.paper_title, exact: true }).click();
  await page.getByRole('button', { name: 'More views' }).click();
  await page.getByText('Original document', { exact: true }).click();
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
