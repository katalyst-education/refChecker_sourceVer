import { create } from 'zustand'

/**
 * Cross-component bridge for "open the native document and highlight this
 * passage". A ReferenceCard (deep in the references list) can request that the
 * StatusSection preview overlay open and locate+highlight a citation context in
 * the real PDF — reusing the same PyMuPDF locate machinery as the
 * passage highlights. `seq` makes repeated requests for the same text re-fire.
 *
 * A request carries the `checkId` it was made in. The check-detail host opens
 * and clears only requests of its own check, so a request left behind cannot
 * open in the next check; `clearCitation()` without a check clears any.
 */
const sameCheck = (a, b) => a != null && b != null && String(a) === String(b)

export const isCitationOf = (citation, checkId) => sameCheck(citation?.checkId, checkId)

export const useDocViewerStore = create((set) => ({
  citation: null, // { text, label, checkId, seq }
  requestCitation: (payload) =>
    set((s) => ({ citation: { ...payload, seq: (s.citation?.seq || 0) + 1 } })),
  clearCitation: (checkId) =>
    set((s) => (checkId == null || isCitationOf(s.citation, checkId) ? { citation: null } : s)),
}))
