// Spans for the native document viewer when a card asks to show a citation:
// the citing passage, plus the reference-list entry when the title is known.
export function buildCitationViewerSpans(citationTarget) {
  if (!citationTarget?.text) return []
  const hasRefTitle = !!citationTarget.refTitle
  const spans = [{
    quote: citationTarget.text,
    ...(citationTarget.citationContext && { citationContext: citationTarget.citationContext }),
    status: citationTarget.status,
    refId: citationTarget.refId,
    refTitle: citationTarget.refTitle,
    label: citationTarget.label,
    refEntryIndex: hasRefTitle ? 1 : undefined,
  }]
  if (hasRefTitle) {
    spans.push({
      quote: citationTarget.refTitle,
      refId: citationTarget.refId,
      refTitle: citationTarget.refTitle,
      label: 'Reference-list entry',
      kind: 'ref-entry',
    })
  }
  return spans
}
