/**
 * Shared steps for the UI tests.
 *
 * The input card has no single-paper URL field: a check starts from an
 * uploaded file, pasted text, or a bulk list. The mocked tests start theirs
 * with a small text file, which never leaves the browser because `/api/check`
 * is answered by the test's own route handler.
 */

/** Put a small bibliography file into the "Upload File" drop zone. */
export async function choosePaperFile(page, name = 'paper.txt') {
  await page.locator('input[type="file"]').first().setInputFiles({
    name,
    mimeType: 'text/plain',
    buffer: Buffer.from('[1] A. Author, "A cited work," Journal, 2020.\n'),
  });
}

/** Start a real scan of one arXiv ID or URL through the "Bulk" tab (live runs). */
export async function startUrlCheck(page, source) {
  await page.getByRole('button', { name: 'Bulk', exact: true }).click();
  await page.getByPlaceholder(/Enter one URL or ArXiv ID per line/i).fill(source);
  await page.getByRole('button', { name: 'Check 1 Paper' }).click();
}
