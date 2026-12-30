import { getStatusColors } from '../../utils/statusColors'
import { sortReferenceCells } from '../../utils/correctionFields'
import './ReferenceStatusRaster.css'

const statusLabels = {
  website_verified: ['✓', 'Website verified'], verified: ['✓', 'Verified'], warning: ['!', 'Warning'], error: ['×', 'Error'],
  suggestion: ['↗', 'Suggestion'], unverified: ['?', 'Unverified'],
  checking: ['…', 'Checking'], pending: ['…', 'Pending'], unchecked: ['–', 'Unchecked'],
}
const statusMeta = (status) => statusLabels[status] || ['–', 'Unknown status']

export default function ReferenceStatusRaster({ rows, selectedId, activeStatus, onSelect, onFilter }) {
  const statuses = [...new Set(rows.map((row) => row.status))]
  return (
    <div className="reference-status-raster">
      <div role="group" aria-label="Filter references by status" className="reference-status-raster__legend">
        {statuses.map((status) => {
          const [symbol, label] = statusMeta(status)
          return <button key={status} type="button" aria-pressed={status === activeStatus}
            onClick={() => onFilter(status === activeStatus ? null : status)}>
            <span aria-hidden="true">{symbol} </span>{label}
          </button>
        })}
      </div>
      {rows.some(row => row.label.sourceNumber == null) && <p>Dotted underline: list position, not a citation number</p>}
      <div role="group" aria-label="Reference status raster" className="reference-status-raster__cells">
        {sortReferenceCells(rows).map(({ id, label: identity, title, status }) => {
          const [symbol, label] = statusMeta(status)
          const { fill, stroke } = getStatusColors(status)
          return <button key={id} type="button" aria-pressed={selectedId === id}
            aria-label={identity.gridName + ': ' + (title || 'Untitled') + ' — ' + label}
            title={identity.fallbackHint} data-dimmed={activeStatus != null && activeStatus !== status}
            style={{ '--raster-fill': fill, '--raster-stroke': stroke }} onClick={() => onSelect(id)}>
            <span aria-hidden="true"><span data-position-label={identity.fallbackHint ? '' : undefined}>{identity.grid}</span> <span>{symbol}</span></span>
          </button>
        })}
      </div>
    </div>
  )
}
