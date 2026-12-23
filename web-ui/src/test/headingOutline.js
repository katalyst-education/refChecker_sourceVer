import { expect } from 'vitest'

/** Levels of all native headings below `root`, in document order. */
export function headingLevels(root = document.body) {
  return [...root.querySelectorAll('h1, h2, h3, h4, h5, h6')].map(heading => Number(heading.tagName.slice(1)))
}

/**
 * A view has exactly one h1 and never skips a level on the way down
 * (h1 → h3). Pass `below` for a fragment that is rendered under a heading of
 * that level and must not contain an h1 of its own.
 */
export function expectHeadingOutline(root = document.body, { below = 0 } = {}) {
  const levels = headingLevels(root)
  expect(levels.filter(level => level === 1)).toHaveLength(below ? 0 : 1)
  let previous = below
  for (const level of levels) {
    expect(level - previous, 'heading levels ' + levels.join(' → ')).toBeLessThanOrEqual(1)
    previous = level
  }
}
