import { afterEach, describe, expect, it } from 'vitest'
import '../../../styles/sv-tokens.scss'
import '../Detail.scss'

// jsdom cascades colors but neither resolves var() nor applies logical border properties,
// so colors are checked as computed token values and the border through the CSSOM rules.
const entry = (classes) => {
  document.body.innerHTML = `<section class="sv-paper"><ol class="sv-paper__entries"><li class="${classes}"><button class="no-hover-fx sv-entry__text">Entry</button></li></ol></section>`
  return document.querySelector('.sv-entry__text')
}
const rules = () => [...document.styleSheets].flatMap(sheet => [...sheet.cssRules])
const rule = (selector) => rules().find(item => item.selectorText === selector)

// Minimal cascade over the CSSOM for the logical values jsdom drops: the inline-start
// edge, its padding, the hanging indent, the selection frame and the fill. Specificity
// is the number of classes and pseudo-classes of the best matching selector.
const specificity = (selector) => (selector.match(/[.:]/g) || []).length
const resolved = (classes) => {
  const element = entry(classes)
  const matching = rules().flatMap((item, order) => {
    if (!item.selectorText?.includes('sv-entry')) return []
    const hits = item.selectorText.split(/,(?![^(]*\))/).map(part => part.trim()).filter(part => element.matches(part))
    return hits.length ? [{ item, order, weight: Math.max(...hits.map(specificity)) }] : []
  }).sort((a, b) => a.weight - b.weight || a.order - b.order)
  const state = { edge: {}, frame: '0px', padStart: '0px', padBlock: '0px', indent: '0px', background: 'none', color: '' }
  for (const { item } of matching) {
    for (const property of item.style) {
      const value = item.style.getPropertyValue(property)
      const [width, style, ...color] = value.split(/\s+/)
      if (property === 'border') {
        state.frame = width
        state.edge = { width, style: style || 'none', color: color.join(' ') }
      }
      if (property === 'border-inline-start') state.edge = { width, style, color: color.join(' ') }
      if (property === 'border-inline-start-color' || property === 'border-color') state.edge = { ...state.edge, color: value }
      if (property === 'padding') { state.padBlock = width; state.padStart = value.split(/\s+/)[3] ?? width }
      if (property === 'padding-inline-start') state.padStart = value
      if (property === 'padding-block') state.padBlock = value
      if (property === 'text-indent') state.indent = value
      if (property === 'background') state.background = value
      if (property === 'color') state.color = value
    }
  }
  return state
}
const px = (value) => parseFloat(value)

const resolveColor = (tokens, value) => {
  expect(value).toMatch(/^var\(--[\w-]+\)$/)
  const name = value.slice(4, -1)
  // .dark overrides only some tokens; the others are inherited from :root.
  return (tokens.getPropertyValue(name) || rule(':root').style.getPropertyValue(name)).trim()
}
const luminance = (hex) => {
  expect(hex).toMatch(/^#[0-9a-f]{6}$/i)
  const [r, g, b] = hex.slice(1).match(/../g).map(channel => parseInt(channel, 16) / 255)
    .map(c => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

const STATUSES = ['not-checked', 'verified', 'corrected', 'warning', 'error', 'unverified']

afterEach(() => { document.body.innerHTML = '' })

describe('paper entry styles', () => {
  it('shows verified references in paper text, selected or not', () => {
    expect(getComputedStyle(entry('sv-entry sv-entry--not-checked')).color).toBe('var(--sv-text-helper)')
    expect(getComputedStyle(entry('sv-entry sv-entry--verified')).color).toBe('var(--sv-paper-text)')
    expect(getComputedStyle(entry('sv-entry sv-entry--verified is-selected')).color).toBe('var(--sv-paper-text)')
  })

  it('keeps the verified and corrected edges on the existing 3px rule', () => {
    expect(rule('.sv-entry__text').style.getPropertyValue('border-inline-start')).toBe('3px solid transparent')
    expect(resolved('sv-entry sv-entry--verified').edge).toEqual({ width: '3px', style: 'solid', color: 'var(--sv-success)' })
    expect(resolved('sv-entry sv-entry--verified').background).toBe('none')
    expect(resolved('sv-entry sv-entry--corrected').edge).toEqual({ width: '3px', style: 'solid', color: 'var(--sv-corrected)' })
    expect(resolved('sv-entry sv-entry--corrected').background).toBe('var(--sv-corrected-bg)')
  })

  it('sets unverified entries on the page surface with a dashed 4px edge in secondary text', () => {
    const unverified = resolved('sv-entry sv-entry--unverified')
    expect(unverified.edge).toEqual({ width: '4px', style: 'dashed', color: 'var(--sv-text-secondary)' })
    expect(unverified.background).toBe('var(--sv-bg)')
    expect(getComputedStyle(entry('sv-entry sv-entry--unverified')).color).toBe('var(--sv-text-secondary)')
    expect(getComputedStyle(entry('sv-entry sv-entry--unverified is-selected')).color).toBe('var(--sv-paper-text)')
    expect(rule('.sv-entry__text:hover .sv-entry__body').style.getPropertyValue('text-decoration')).toBe('underline')
  })

  it.each([
    ['warning', 'var(--sv-warning)', 'var(--sv-warning-bg)'],
    ['error', 'var(--sv-error)', 'var(--sv-error-banner-bg)'],
  ])('tints %s entries permanently behind a solid 4px edge', (status, edge, tint) => {
    const unselected = resolved(`sv-entry sv-entry--${status}`)
    expect(unselected.edge).toEqual({ width: '4px', style: 'solid', color: edge })
    expect(unselected.background).toBe(tint)
    expect(getComputedStyle(entry(`sv-entry sv-entry--${status}`)).color).toBe('var(--sv-paper-text)')
  })

  it.each(STATUSES)('keeps the %s entry text in place across edge widths and selection', status => {
    for (const classes of [`sv-entry sv-entry--${status}`, `sv-entry sv-entry--${status} is-selected`]) {
      const { edge, padStart, indent, frame, padBlock } = resolved(classes)
      // Continuation lines start 34px in, the [n] label 4px in, the first line 4px down.
      expect(px(edge.width) + px(padStart), classes).toBe(34)
      expect(px(edge.width) + px(padStart) + px(indent), classes).toBe(4)
      expect(px(frame) + px(padBlock), classes).toBe(4)
    }
  })

  it.each([
    ['not-checked', 'var(--sv-border-strong-01)'], ['verified', 'var(--sv-success)'], ['corrected', 'var(--sv-corrected)'],
    ['warning', 'var(--sv-tag-yellow)'], ['error', 'var(--sv-error)'], ['unverified', 'var(--sv-border-strong-01)'],
  ])('frames a selected %s entry with a solid 2px rule on its unselected fill', (status, frame) => {
    const unselected = resolved(`sv-entry sv-entry--${status}`)
    const selected = resolved(`sv-entry sv-entry--${status} is-selected`)
    expect(unselected.frame).toBe('0px')
    expect(selected.frame).toBe('2px')
    expect(selected.edge).toEqual({ width: '2px', style: 'solid', color: frame })
    expect(selected.background).toBe(unselected.background)
    expect(selected.color).toBe('var(--sv-paper-text)')
  })

  describe.each([':root', '.dark'])('contrast in %s', theme => {
    const contrast = (a, b) => {
      const tokens = rule(theme).style
      const [x, y] = [luminance(resolveColor(tokens, a)), luminance(resolveColor(tokens, b))]
      return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05)
    }
    const paper = () => rule('.sv-paper').style.getPropertyValue('background')

    it('keeps unverified text and its dashed edge readable on paper and on its tint', () => {
      const { edge, background } = resolved('sv-entry sv-entry--unverified')
      const text = getComputedStyle(entry('sv-entry sv-entry--unverified')).color
      for (const surface of [paper(), background]) {
        expect(contrast(text, surface)).toBeGreaterThanOrEqual(4.5)
        expect(contrast(edge.color, surface)).toBeGreaterThanOrEqual(3)
      }
      // Still quieter than the selected entry (paper text) on the same tint, whose frame stays visible.
      expect(contrast(text, background)).toBeLessThan(contrast('var(--sv-paper-text)', background))
      expect(contrast(resolved('sv-entry sv-entry--unverified is-selected').edge.color, background)).toBeGreaterThanOrEqual(3)
    })

    it.each(['warning', 'error'])('keeps %s text readable on its tint', status => {
      const { background } = resolved(`sv-entry sv-entry--${status}`)
      expect(contrast(getComputedStyle(entry(`sv-entry sv-entry--${status}`)).color, background)).toBeGreaterThanOrEqual(4.5)
    })

    // The always-on tint no longer marks a selected warning, so its frame must carry the selection.
    it('keeps the selected warning frame visible on its tint', () => {
      const selected = resolved('sv-entry sv-entry--warning is-selected')
      expect(contrast(selected.edge.color, selected.background)).toBeGreaterThanOrEqual(3)
    })

    it('keeps the error edge visible on paper and on its tint', () => {
      const { edge, background } = resolved('sv-entry sv-entry--error')
      for (const surface of [paper(), background]) expect(contrast(edge.color, surface)).toBeGreaterThanOrEqual(3)
    })
  })
})
