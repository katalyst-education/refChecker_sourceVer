import { describe, expect, it, vi } from 'vitest'
import { documentWidths, readDocumentWidths, saveDocumentWidths, WIDTHS_KEY } from './documentWidths'

describe('document pane widths', () => {
  it('keeps the original percentage and clamp, including the 18px gap in the percentage base', () => {
    expect(documentWidths(1293, {}).card.now).toBeCloseTo(332.48)
    expect(documentWidths(969, {}).card.now).toBe(300)
    expect(documentWidths(1647, {}).card.now).toBe(372)
    expect(documentWidths(969, {}).legend.now).toBe(272)
  })

  it('keeps the old paper width at 1100px when there is no room for 420px', () => {
    const { card, legend } = documentWidths(969, {})
    expect(card).toEqual({ min: 260, max: 300, now: 300 })
    expect(legend).toEqual({ min: 220, max: 272, now: 272 })
    expect(969 - card.now - legend.now).toBe(397)
  })

  it('reclamps without mutating preferences and restores them when space returns', () => {
    const preferences = { card: 800, legend: 640 }
    expect(documentWidths(969, preferences)).toEqual({
      legend: { min: 220, max: 312, now: 312 }, card: { min: 260, max: 260, now: 260 },
    })
    expect(documentWidths(1647, preferences)).toEqual({
      legend: { min: 220, max: 640, now: 640 }, card: { min: 260, max: 587, now: 587 },
    })
    const budget = 1860
    const { card, legend } = documentWidths(budget, preferences)
    expect(card).toEqual({ min: 260, max: 800, now: 800 })
    expect(legend).toEqual({ min: 220, max: 640, now: 640 })
    expect(budget - card.now - legend.now).toBe(420)
    expect(preferences).toEqual({ card: 800, legend: 640 })
  })

  it('retains the clearance for an untouched default card when widening the legend', () => {
    expect(documentWidths(969, { legend: 640 })).toEqual({
      legend: { min: 220, max: 272, now: 272 }, card: { min: 260, max: 300, now: 300 },
    })
  })
})

describe('document width preferences', () => {
  it('round-trips only overrides in a versioned key, preserving the other on reset', () => {
    const storage = { getItem: vi.fn(), setItem: vi.fn() }
    saveDocumentWidths({ card: null, legend: 320 }, storage)
    expect(WIDTHS_KEY).toMatch(/v1$/)
    expect(storage.setItem).toHaveBeenCalledWith(WIDTHS_KEY, '{"legend":320}')
    storage.getItem.mockReturnValue(storage.setItem.mock.calls[0][1])
    expect(readDocumentWidths(storage)).toEqual({ legend: 320 })
  })

  it('accepts both new maxima in storage', () => {
    const storage = { getItem: vi.fn(), setItem: vi.fn() }
    saveDocumentWidths({ card: 800, legend: 640 }, storage)
    expect(storage.setItem).toHaveBeenCalledWith(WIDTHS_KEY, '{"card":800,"legend":640}')
    storage.getItem.mockReturnValue(storage.setItem.mock.calls[0][1])
    expect(readDocumentWidths(storage)).toEqual({ card: 800, legend: 640 })
  })

  it('ignores malformed and out-of-range values independently', () => {
    for (const raw of ['{broken', 'null', '[]', '{"card":801,"legend":"260"}', '{"card":1e999,"legend":219}']) {
      expect(readDocumentWidths({ getItem: () => raw })).toEqual({})
    }
    expect(readDocumentWidths({ getItem: () => '{"card":561.5,"legend":641,"junk":12}' })).toEqual({ card: 561.5 })
    expect(readDocumentWidths({ getItem: () => '{"card":259,"legend":421}' })).toEqual({ legend: 421 })
  })

  it('handles unavailable storage', () => {
    const blocked = () => { throw new Error('Forbidden') }
    expect(readDocumentWidths({ getItem: blocked })).toEqual({})
    expect(() => saveDocumentWidths({ card: 420 }, { setItem: blocked })).not.toThrow()
  })
})
