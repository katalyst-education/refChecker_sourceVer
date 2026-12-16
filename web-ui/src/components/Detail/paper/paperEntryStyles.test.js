import { afterEach, describe, expect, it } from 'vitest'
import '../../../styles/sv-tokens.scss'
import '../Detail.scss'

// jsdom cascades colors but neither resolves var() nor applies logical border properties,
// so colors are checked as computed token values and the border through the CSSOM rule.
const entry = (classes) => {
  document.body.innerHTML = `<section class="sv-paper"><ol class="sv-paper__entries"><li class="${classes}"><button class="no-hover-fx sv-entry__text">Entry</button></li></ol></section>`
  return document.querySelector('.sv-entry__text')
}
const rule = (selector) => [...document.styleSheets]
  .flatMap(sheet => [...sheet.cssRules])
  .find(item => item.selectorText === selector)

const resolveColor = (tokens, value) => {
  expect(value).toMatch(/^var\(--[\w-]+\)$/)
  return tokens.getPropertyValue(value.slice(4, -1)).trim()
}
const luminance = (hex) => {
  expect(hex).toMatch(/^#[0-9a-f]{6}$/i)
  const [r, g, b] = hex.slice(1).match(/../g).map(channel => parseInt(channel, 16) / 255)
    .map(c => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4)
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

afterEach(() => { document.body.innerHTML = '' })

describe('paper entry styles', () => {
  it('shows verified references in paper text, selected or not', () => {
    expect(getComputedStyle(entry('sv-entry sv-entry--not-checked')).color).toBe('var(--sv-text-helper)')
    expect(getComputedStyle(entry('sv-entry sv-entry--verified')).color).toBe('var(--sv-paper-text)')
    expect(getComputedStyle(entry('sv-entry sv-entry--verified is-selected')).color).toBe('var(--sv-paper-text)')
  })

  it('marks verified references with the success color on the existing 3px rule', () => {
    expect(rule('.sv-entry__text').style.getPropertyValue('border-inline-start')).toBe('3px solid transparent')
    expect(rule('.sv-entry--verified .sv-entry__text').style.getPropertyValue('border-inline-start-color')).toBe('var(--sv-success)')
  })

  it('dims only the unselected unverified entry and keeps its hover underline', () => {
    expect(getComputedStyle(entry('sv-entry sv-entry--unverified')).color).toBe('var(--sv-text-helper)')
    expect(getComputedStyle(entry('sv-entry sv-entry--unverified is-selected')).color).toBe('var(--sv-paper-text)')
    expect(rule('.sv-entry__text:hover .sv-entry__body').style.getPropertyValue('text-decoration')).toBe('underline')
  })

  it.each([':root', '.dark'])('meets AA on the bibliography surface in %s', theme => {
    const tokens = rule(theme).style
    const unselected = getComputedStyle(entry('sv-entry sv-entry--unverified'))
    const selected = getComputedStyle(entry('sv-entry sv-entry--unverified is-selected'))
    // Both buttons are transparent; hovering only underlines the text, so the
    // light/dark .sv-paper surface is the backdrop in all three states.
    expect(unselected.backgroundColor).toBe('rgba(0, 0, 0, 0)')
    expect(selected.backgroundColor).toBe('rgba(0, 0, 0, 0)')
    const background = luminance(resolveColor(tokens, rule('.sv-paper').style.getPropertyValue('background')))
    const contrast = (value) => {
      const foreground = luminance(resolveColor(tokens, value))
      return (Math.max(foreground, background) + 0.05) / (Math.min(foreground, background) + 0.05)
    }
    expect(contrast(unselected.color)).toBeGreaterThanOrEqual(4.5)
    expect(contrast(unselected.color)).toBeLessThan(contrast(selected.color))
  })
})
