export const WIDTHS_KEY = 'sourceverifier.document-widths.v1'
export const DEFAULT_LEGEND_WIDTH = 272
const CARD = { min: 260, max: 1000 }
const LEGEND = { min: 220, max: 1000 }
const PAPER_TARGET = 420

export const clampWidth = (width, { min, max }) => Math.min(max, Math.max(min, width))

// Budget is the three pane widths: measured workspace minus canvas padding and gap.
export function documentWidths(budget, preferences, gap = 18) {
  // Reproduce the original card percentage against the default canvas content box
  // (which includes the gap). Keep that baseline when only the legend is resized.
  const defaultCard = clampWidth((budget + gap - DEFAULT_LEGEND_WIDTH) * 0.32, { min: 300, max: 372 })
  // Just above the stack breakpoint the old paper can be narrower than 420px.
  // Do not change that layout by default, but never let a drag shrink it further.
  const paperMin = Math.min(PAPER_TARGET, Math.max(0, budget - defaultCard - DEFAULT_LEGEND_WIDTH))
  const available = budget - paperMin
  const preferredCard = preferences.card ?? defaultCard
  const legendRoom = (card) => Math.min(LEGEND.max, available - card)
  const legendMin = Math.max(0, Math.min(LEGEND.min, legendRoom(CARD.min)))
  // Under viewport pressure, clamp the legend for a default (or minimally
  // sized custom) card first, then fit the card without rewriting either preference.
  const legendNow = clampWidth(preferences.legend ?? DEFAULT_LEGEND_WIDTH, {
    min: legendMin, max: Math.max(legendMin, legendRoom(preferences.card == null ? defaultCard : CARD.min)),
  })
  const cardMax = Math.max(0, Math.min(CARD.max, available - legendNow))
  const cardMin = Math.min(CARD.min, cardMax)
  const cardNow = clampWidth(preferredCard, { min: cardMin, max: cardMax })
  return {
    card: { min: cardMin, max: cardMax, now: cardNow },
    legend: { min: legendMin, max: Math.max(legendMin, legendRoom(cardNow)), now: legendNow },
  }
}

function sanitize(preferences) {
  const isValid = (width, { min, max }) => Number.isFinite(width) && width >= min && width <= max
  return {
    ...(isValid(preferences?.card, CARD) ? { card: preferences.card } : {}),
    ...(isValid(preferences?.legend, LEGEND) ? { legend: preferences.legend } : {}),
  }
}

// Accessing window.localStorage itself can throw (e.g. opaque origins).
export function readDocumentWidths(storage) {
  try { return sanitize(JSON.parse((storage ?? window.localStorage).getItem(WIDTHS_KEY))) } catch { return {} }
}

export function saveDocumentWidths(preferences, storage) {
  try { (storage ?? window.localStorage).setItem(WIDTHS_KEY, JSON.stringify(sanitize(preferences))) } catch { /* Optional preference */ }
}
