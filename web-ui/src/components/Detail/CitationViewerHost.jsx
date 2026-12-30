import { useEffect, useMemo, useState } from 'react'
import { isCitationOf, useDocViewerStore } from '../../stores/useDocViewerStore'
import DocumentViewer from '../MainPanel/DocumentViewer'
import { buildCitationViewerSpans } from '../../utils/citationViewer'

/** Opens the native document viewer for "View in document" from a citation preview. */
export default function CitationViewerHost({ checkId, sourceType, paperSource }) {
  // Only requests made in this check; another check's request is not ours to show or clear.
  const request = useDocViewerStore(s => (isCitationOf(s.citation, checkId) ? s.citation : null))
  const clear = useDocViewerStore(s => s.clearCitation)
  const [target, setTarget] = useState(null)
  useEffect(() => {
    if (request?.text) setTarget(request)
  }, [request?.seq]) // eslint-disable-line react-hooks/exhaustive-deps
  // Leaving the check ends its request; it must not wait for the next host.
  useEffect(() => () => clear(checkId), [clear, checkId])
  const spans = useMemo(() => buildCitationViewerSpans(target), [target])
  if (!target?.text || checkId == null || checkId === -1) return null
  return (
    <DocumentViewer checkId={checkId} spans={spans} focusSpanIndex={0} sourceType={sourceType} paperSource={paperSource || ''}
      onClose={() => { setTarget(null); clear(checkId) }} />
  )
}
