import { useEffect, useState } from 'react'
import { decideReferenceWarning, getCitationComparisons } from '../../utils/api'
import { toApiReferenceId, referenceRowIdentity, referenceMatchesIdentity } from '../../utils/referenceIdentity'
import { useCheckStore } from '../../stores/useCheckStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import './CitationChoice.css'

const fields = [['title', 'Title'], ['authors', 'Authors'], ['year', 'Year'], ['venue', 'Venue'], ['doi', 'DOI'], ['arxiv_id', 'arXiv ID']]

function readable(value) {
  const text = Array.isArray(value) ? value.join(', ') : String(value ?? '')
  const element = document.createElement('textarea')
  element.innerHTML = text
  return element.value
}

function ChangedValue({ value, other, changed }) {
  if (!value) return <span className="citation-choice-empty">Missing</span>
  if (!changed) return value
  // Highlight the differing words while keeping shared context easy to read.
  const words = value.split(/(\s+)/)
  const otherWords = other.split(/(\s+)/)
  let start = 0
  while (start < words.length && start < otherWords.length && words[start] === otherWords[start]) start++
  let end = words.length
  let otherEnd = otherWords.length
  while (end > start && otherEnd > start && words[end - 1] === otherWords[otherEnd - 1]) { end--; otherEnd-- }
  return <>{words.slice(0, start).join('')}<mark>{words.slice(start, end).join('')}</mark>{words.slice(end).join('')}</>
}

export default function CitationChoice({ reference, warning, checkId, index }) {
  const [comparison, setComparison] = useState(warning.current_citation && warning.previous_citation ? warning : null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState('')
  const refId = toApiReferenceId(reference, index)
  useEffect(() => {
    if (warning.current_citation && warning.previous_citation) return
    if (!checkId) return
    let active = true
    getCitationComparisons(checkId, refId).then(response => {
      if (!active) return
      const match = response.data.find(item => item.cached_identity === warning.cached_identity)
      if (match) setComparison(match)
      else setError('Comparison changed. Refresh this check.')
    }).catch(err => {
      if (active) setError(err.response?.data?.detail || 'Could not load citations. Try again.')
    })
    return () => { active = false }
  }, [checkId, refId, warning.cached_identity, warning.current_citation, warning.previous_citation])
  const load = async () => {
    setBusy(true)
    setError('')
    try {
      const response = await getCitationComparisons(checkId, refId)
      const match = response.data.find(item => item.cached_identity === warning.cached_identity)
      if (!match) throw new Error('Comparison changed. Refresh this check.')
      setComparison(match)
    } catch (err) {
      setError(err.response?.data?.detail || err.message || 'Could not load citations. Try again.')
    } finally { setBusy(false) }
  }
  const choose = async decision => {
    setBusy(true)
    setError('')
    try {
      const response = await decideReferenceWarning(checkId, refId, {
        warning_type: 'cache_inconsistency', decision,
        cached_identity: warning.cached_identity,
        expected_id: reference.id ?? null, expected_index: reference.index ?? null,
        expected_title: reference.title ?? null,
      })
      const updated = response.data.reference
      const identity = referenceRowIdentity(reference, index)
      const state = useCheckStore.getState()
      if (state.currentCheckId === checkId) {
        const pos = state.references.findIndex((r, i) => referenceMatchesIdentity(r, i, identity))
        if (pos >= 0) state.updateReference(pos, updated)
      }
      useHistoryStore.getState().replaceHistoryReference(checkId, updated,
        refs => refs.findIndex((r, i) => referenceMatchesIdentity(r, i, identity)))
      setSaved(decision === 'both' ? 'Both citations accepted.' : 'Preferred citation saved.')
    } catch (err) {
      setError(err.response?.data?.detail || 'Could not save your choice. Try again.')
    } finally { setBusy(false) }
  }
  if (saved) return <p role="status">{saved}</p>
  const rows = comparison ? fields.map(([field, label]) => {
    const current = readable(comparison.current_citation[field]).trim()
    const previous = readable(comparison.previous_citation[field]).trim()
    return { field, label, current, previous, changed: current !== previous }
  }).filter(row => row.current || row.previous) : []
  const differences = rows.filter(row => row.changed).length
  return <section className="citation-choice" aria-label="Compare citation versions">
    <div className="citation-choice-heading">
      <div><h4>Compare citation versions</h4><p>Choose the citation you prefer, or accept both versions.</p></div>
      {comparison && <span className="citation-choice-count">{differences} {differences === 1 ? 'field differs' : 'fields differ'}</span>}
    </div>
    {!comparison ? <div className="citation-choice-footer">
      {checkId && !error && <p role="status">Loading citations…</p>}
      {error && <button type="button" disabled={busy || !checkId} onClick={load}>Try again</button>}
    </div> : <>
      <div className="citation-choice-table-wrap">
        <table aria-label="Citation versions">
          <thead><tr><th scope="col">Citation details</th><th scope="col">Current citation<span>In this document</span></th><th scope="col">Earlier citation<span>From a previous check</span></th></tr></thead>
          <tbody>{rows.map(({ field, label, current, previous, changed }) =>
            <tr key={field} className={changed ? 'citation-choice-different' : ''}>
              <th scope="row">{label}{changed && <span className="citation-choice-diff-label">Different</span>}</th>
              <td><ChangedValue value={current} other={previous} changed={changed} /></td>
              <td><ChangedValue value={previous} other={current} changed={changed} /></td>
            </tr>)}</tbody>
          <tfoot>
            <tr>
              <td><button type="button" aria-label="Both citations are valid" disabled={busy || !checkId} onClick={() => choose('both')}>Accept both</button></td>
              <td><button type="button" aria-label="Use current citation" disabled={busy || !checkId} onClick={() => choose('current')}>Use current</button></td>
              <td><button type="button" aria-label="Use earlier citation" disabled={busy || !checkId} onClick={() => choose('previous')}>Use earlier</button></td>
            </tr>
          </tfoot>
        </table>
      </div>
      <div className="citation-choice-footer">
      <p>Your choice is remembered for future comparisons.</p>
      {comparison.preferred_citation && <p>Saved preference: {Object.values(comparison.preferred_citation).map(readable).filter(Boolean).join(' · ')}</p>}
      </div>
    </>}
    {!checkId && <p className="citation-choice-message">Choices become available once this check is saved.</p>}
    {busy && <p className="citation-choice-message" role="status">Saving…</p>}
    {error && <p className="citation-choice-message" role="alert">{error}</p>}
  </section>
}
