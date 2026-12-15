import { afterEach, describe, expect, it } from 'vitest'
import '../Detail.scss'

// jsdom cascades colors but neither resolves var() nor applies logical border properties,
// so colors are checked as computed token values and the border through the CSSOM rule.
const entry = (classes) => {
  document.body.innerHTML = `<ol><li class="${classes}"><button class="sv-entry__text">Entry</button></li></ol>`
  return document.querySelector('.sv-entry__text')
}
const rule = (selector) => [...document.styleSheets]
  .flatMap(sheet => [...sheet.cssRules])
  .find(item => item.selectorText === selector)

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
})
