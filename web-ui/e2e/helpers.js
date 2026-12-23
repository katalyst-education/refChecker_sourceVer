/**
 * Shared steps for the UI tests.
 *
 * The input card has no single-paper URL field: a check starts from an
 * uploaded file, pasted text, or a bulk list. The mocked tests start theirs
 * with a small text file, which never leaves the browser because `/api/check`
 * is answered by the test's own route handler.
 */
import { expect } from '@playwright/test';

/** Put a small bibliography file into the "Upload file" drop zone. */
export async function choosePaperFile(page, name = 'paper.txt') {
  await page.locator('input[type="file"]').first().setInputFiles({
    name,
    mimeType: 'text/plain',
    buffer: Buffer.from('[1] A. Author, "A cited work," Journal, 2020.\n'),
  });
}

/** Start a real scan of one arXiv ID or URL through the "Bulk" tab (live runs). */
export async function startUrlCheck(page, source) {
  await page.getByRole('tab', { name: 'Bulk', exact: true }).click();
  await page.getByRole('button', { name: 'Enter URLs or arXiv IDs instead' }).click();
  await page.getByPlaceholder(/Enter one URL or ArXiv ID per line/i).fill(source);
  await page.getByRole('button', { name: 'Check 1 Paper' }).click();
}

/**
 * The "Recent checks" list on the start page (it replaced the history
 * sidebar). Each row's title is a button that opens the check.
 */
export function recentChecks(page) {
  return page.getByRole('region', { name: 'Recent checks' });
}

/** One row of the Recent-checks list, found by its exact title. */
export function recentCheckRow(page, title) {
  return recentChecks(page).getByRole('listitem').filter({
    has: page.getByRole('button', { name: title, exact: true }),
  });
}

/** Back to the start page (input card + Recent checks) via the header tab. */
export async function showRecentChecks(page) {
  await page.getByRole('navigation', { name: 'SourceVerifier sections' })
    .getByRole('button', { name: 'Recent checks' }).click();
  await expect(recentChecks(page)).toBeVisible();
}

/** Open a check from the Recent-checks list. */
export async function openRecentCheck(page, title) {
  await recentChecks(page).getByRole('button', { name: title, exact: true }).click();
}

/** Open Settings from the left rail (desktop). */
export async function openSettings(page) {
  await page.getByRole('navigation', { name: 'Application' }).getByRole('button', { name: 'Settings' }).click();
}

/** Contrast between the focus ring of a button and its own surface; 0 without a ring of 2px that lies on it. */
export const focusRingContrast = button => button.evaluate(element => {
  const { outlineColor, outlineOffset, outlineStyle, outlineWidth, backgroundColor } = getComputedStyle(element);
  const width = parseFloat(outlineWidth);
  if (outlineStyle !== 'solid' || width < 2 || parseFloat(outlineOffset) > -width) return 0;
  const [darker, lighter] = [outlineColor, backgroundColor].map(color => {
    const [red, green, blue] = color.match(/[\d.]+/g).map(part => {
      const channel = part / 255;
      return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
  }).sort((one, other) => one - other);
  return (lighter + 0.05) / (darker + 0.05);
});
