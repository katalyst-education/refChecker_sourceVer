import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useStyleStore } from '../../stores/useStyleStore'
import { correctionDisplayNumber } from '../../utils/correctionFields'
import { filterIssuesForStyle } from '../../utils/formatters'
import { referenceRowIdentity } from '../../utils/referenceIdentity'
import { getEffectiveReferenceStatus } from '../../utils/referenceStatus'
import CorrectionsView from './CorrectionsView'
import DocumentViewer from './DocumentViewer'
import ReferenceStatusRaster from './ReferenceStatusRaster'
import './PdfReviewWorkspace.css'

function buildReviewRows(references, format) {
  const rows = []
  const spans = []
  references.forEach((ref, position) => {
    if (!ref) return
    const id = referenceRowIdentity(ref, position)
    const displayNumber = correctionDisplayNumber(ref)
    const number = displayNumber === '?' ? position + 1 : displayNumber
    const status = getEffectiveReferenceStatus({ ...ref,
      errors: filterIssuesForStyle(ref.errors, ref, format),
      warnings: filterIssuesForStyle(ref.warnings, ref, format),
    }, true)
    const source = ref._pre_correction ?? ref
    const structured = source.citation_contexts ?? ref.citation_contexts
    const legacy = source.citation_context ?? ref.citation_context
    const contexts = Array.isArray(structured) && structured.length
      ? structured : [{ sentence: legacy }]
    const passages = []
    for (const context of contexts) {
      const quote = typeof context?.sentence === 'string' ? context.sentence.trim() : ''
      if (!quote) continue
      const index = spans.length
      spans.push({ quote, citationContext: context, refId: id, status,
        label: 'Review reference ' + number + ', passage ' + (passages.length + 1), kind: 'citation' })
      passages.push(index)
    }
    rows.push({ id, position, number, title: ref.title, status, passages })
  })
  return { rows, spans }
}

export default function PdfReviewWorkspace({ checkId, references, sourceType, paperSource }) {
  const format = useStyleStore(s => s.format)
  const { rows, spans } = useMemo(() => buildReviewRows(references, format), [references, format])
  const [selection, setSelection] = useState({ id: null, position: null })
  const [passageStatus, setPassageStatus] = useState(null)
  const [activeStatus, setActiveStatus] = useState(null)
  const [jump, setJump] = useState({ id: null, passage: null, sequence: 0 })
  const heading = useRef(null)
  const [focusHeading, setFocusHeading] = useState(0)
  // Legacy keys include the title, so an applied fix can change the key; keep
  // the same list position selected instead of jumping to reference 1.
  const selected = rows.find(row => row.id === selection.id)
    ?? rows.find(row => row.position === selection.position) ?? rows[0]
  const setSelectedId = id => setSelection({ id, position: rows.find(row => row.id === id)?.position ?? null })
  const statusOf = passage => passageStatus?.[passage] ?? null
  const focusSpanIndex = selected?.id === jump.id && selected?.passages.includes(jump.passage)
    ? jump.passage : null

  const focusPassage = (id, passage) => {
    setSelectedId(id)
    setJump(previous => ({ id, passage, sequence: previous.sequence + 1 }))
  }
  const selectRow = (id) => focusPassage(id, rows.find(row => row.id === id)?.passages[0] ?? null)
  const selectFromDocument = useCallback(span => {
    setSelection({ id: span.refId, position: null })
    setJump(previous => ({ ...previous, id: null, passage: null }))
    setFocusHeading(sequence => sequence + 1)
  }, [])
  useLayoutEffect(() => {
    if (focusHeading) heading.current?.focus()
  }, [focusHeading])

  return (
    <section className="document-review" aria-label="Document review">
      <div className="document-review__split">
        <DocumentViewer embedded checkId={checkId} sourceType={sourceType} paperSource={paperSource}
          spans={spans} focusSpanIndex={focusSpanIndex} focusRequest={jump.sequence}
          onJumpToReference={selectFromDocument} onPassageStatus={setPassageStatus} />
        <section className="document-review__reference" aria-label="Selected reference">
          <h2 tabIndex={-1} ref={heading}>{selected
            ? <>Reference {selected.number}: {selected.title || 'Untitled'}</>
            : 'No references to review'}</h2>
          {selected && <>
            {activeStatus && selected.status !== activeStatus && <p>Selected reference is outside this status filter.</p>}
            {selected.passages.length ? <details open>
              <summary>Citation passages ({selected.passages.length})</summary>
              <ol>{selected.passages.map((passage, i) => <li key={passage}>
                <button type="button" aria-pressed={focusSpanIndex === passage && statusOf(passage) === 'found'}
                  aria-describedby={statusOf(passage) && statusOf(passage) !== 'found' ? 'passage-status-' + passage : undefined}
                  onClick={() => focusPassage(selected.id, passage)}>Find passage {i + 1} in document</button>
                {statusOf(passage) === 'missing' && <p id={'passage-status-' + passage} className="document-review__passage-status">Not found in the document text.</p>}
                {statusOf(passage) === 'ambiguous' && <p id={'passage-status-' + passage} className="document-review__passage-status">Appears several times; not highlighted to avoid pointing at the wrong place.</p>}
                <p>{spans[passage].quote}</p>
              </li>)}</ol>
            </details> : <p>No citation passages were extracted for this reference.</p>}
            <CorrectionsView references={references} isCheckComplete focusReferenceKey={selected.id} />
          </>}
        </section>
      </div>
      {rows.length > 0 && <ReferenceStatusRaster rows={rows} selectedId={selected?.id}
        activeStatus={activeStatus} onSelect={selectRow} onFilter={setActiveStatus} />}
    </section>
  )
}
