import { afterEach, describe, expect, it } from 'vitest'
import '../../../styles/sv-tokens.scss'
import '../Detail.scss'

// jsdom cascades but does not resolve var(); colors are checked as token values,
// and the token values themselves through the CSSOM rules (light :root / .dark).
const rule = (selector) => [...document.styleSheets]
  .flatMap(sheet => [...sheet.cssRules])
  .find(item => item.selectorText === selector)

const selectedIn = (bodyClasses) => {
  document.body.innerHTML = '<div class="sv-paper"><div class="' + bodyClasses + '"><ol class="sv-paper__contexts">'
    + '<li class="sv-paper__context"><span class="sv-paper__context-selected">Cited sentence.</span></li></ol></div></div>'
  return getComputedStyle(document.querySelector('.sv-paper__context-selected'))
}

const luminance = (hex) => {
  const channels = hex.trim().replace('#', '').match(/../g).map(part => parseInt(part, 16) / 255)
    .map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
}
const contrast = (a, b) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

// jsdom keeps the shorthand and the longhand separately; check both.
const decoration = (style) => [style.textDecoration, style.textDecorationLine].join(' ')

afterEach(() => { document.body.innerHTML = '' })

describe('selected citation context styles', () => {
  it('marks the selected context with a highlighter, not an underline', () => {
    const style = selectedIn('sv-paper__body')
    expect(style.backgroundColor).toBe('var(--sv-context-highlight-bg)')
    expect(style.color).toBe('var(--sv-context-highlight-text)')
    expect(decoration(style)).not.toContain('underline')
  })

  it('keeps the rule scoped to paper contexts', () => {
    expect(rule('.sv-paper__context-selected')).toBeUndefined()
    document.body.innerHTML = '<span class="sv-paper__context-selected">Elsewhere</span>'
    expect(getComputedStyle(document.querySelector('span')).backgroundColor).not.toBe('var(--sv-context-highlight-bg)')
  })

  it('leaves a removed reference grey with its quiet underline', () => {
    const style = selectedIn('sv-paper__body sv-paper__body--removed')
    expect(style.backgroundColor).not.toBe('var(--sv-context-highlight-bg)')
    expect(decoration(style)).toContain('underline')
  })

  it('defines a readable yellow highlighter for light and dark themes', () => {
    for (const selector of [':root', '.dark']) {
      const tokens = rule(selector).style
      const bg = tokens.getPropertyValue('--sv-context-highlight-bg')
      const text = tokens.getPropertyValue('--sv-context-highlight-text')
      expect(bg, selector).toMatch(/^\s*#[0-9a-f]{6}\s*$/i)
      // Yellow: red and green clearly above blue.
      const [r, g, b] = bg.trim().slice(1).match(/../g).map(part => parseInt(part, 16))
      expect(r > b + 60 && g > b + 60, selector + ' ' + bg).toBe(true)
      // WCAG AA for body text on the highlighter.
      expect(contrast(bg, text), selector).toBeGreaterThanOrEqual(4.5)
    }
  })
})
