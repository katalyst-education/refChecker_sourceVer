// Failure classes stored for failed checks (backend/check_failures.py).
const FAILURE_CLASSES = {
  unreadable_file: {
    label: 'Unreadable file',
    explanation: 'The file could not be read. It may be damaged or not match its file type. Save it again, for example as DOCX, PDF or TXT, and start a new check.',
  },
  document_too_large: {
    label: 'Text too large',
    explanation: 'The text part of this document is larger than 32 MB when unpacked. Save the document as PDF or split it, and start a new check.',
  },
  source_unavailable: {
    label: 'Source not reachable',
    explanation: 'The URL or arXiv ID could not be fetched. Check that it is correct and publicly available, then start a new check.',
  },
  timeout: {
    label: 'Timeout',
    explanation: 'The check took too long and was stopped. Try again later.',
  },
  other: { label: 'Other', explanation: null },
}

/** Stored class key; older checks stored raw Python exception names, which count as "other". */
export function failureClassKey(value) {
  const key = String(value ?? '').toLowerCase()
  return Object.hasOwn(FAILURE_CLASSES, key) ? key : 'other'
}

export const failureClassLabel = (value) => FAILURE_CLASSES[failureClassKey(value)].label

/** What happened and what to do next, or null when the cause is unknown. */
export const failureClassExplanation = (value) => FAILURE_CLASSES[failureClassKey(value)].explanation
