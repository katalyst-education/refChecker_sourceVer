import { useEffect, useMemo, useState } from 'react'
import { useDocViewerStore } from '../../stores/useDocViewerStore'
import DocumentViewer from '../MainPanel/DocumentViewer'
import { buildCitationViewerSpans } from '../../utils/citationViewer'

/** Opens the native document viewer for "View in document" from a citation preview. */
export default function CitationViewerHost({ checkId, sourceType, paperSource }) {
  const request = useDocViewerStore(s => s.citation)
  const clear = useDocViewerStore(s => s.clearCitation)
  const [target, setTarget] = useState(null)
  useEffect(() => {
    if (request?.text) setTarget(request)
  }, [request?.seq]) // eslint-disable-line react-hooks/exhaustive-deps
  const spans = useMemo(() => buildCitationViewerSpans(target), [target])
  if (!target?.text || checkId == null || checkId === -1) return null
  return (
    <DocumentViewer checkId={checkId} spans={spans} focusSpanIndex={0} sourceType={sourceType} paperSource={paperSource || ''}
      onClose={() => { setTarget(null); clear() }} />
  )
}
