import { useState } from 'react'
import { lookupOclc } from '../../utils/api'
import { formatReferenceLinkType } from '../../utils/referenceLinks'

// Reuse in-flight lookups and their results across mounts.
const worldCatLookups = new Map()

export default function ReferenceLinksList({ links, summary = 'Links', className = '', onLinkClick, worldCatDoi }) {
  if (!Array.isArray(links) || links.length === 0) return null

  return (
    <details className={className}>
      <summary
        className="cursor-pointer select-none font-medium"
        style={{ color: 'var(--color-text-secondary)' }}
      >
        {summary} ({links.length})
      </summary>
      <ul className="mt-2 space-y-1.5">
        {links.map(({ type, url }) => (
          <li
            key={url}
            className="rounded-md px-2 py-1.5"
            style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
          >
            <div className="text-xs" style={{ color: 'var(--color-text-muted)' }}>
              {formatReferenceLinkType(type)}
            </div>
            <ReferenceLink url={url} onLinkClick={onLinkClick} lookupDoi={type === 'worldcat' ? worldCatDoi : undefined} />
          </li>
        ))}
      </ul>
    </details>
  )
}

function ReferenceLink({ url, onLinkClick, lookupDoi }) {
  const [directUrl, setDirectUrl] = useState(null)
  const resolveWorldCat = lookupDoi ? () => {
    let lookup = worldCatLookups.get(lookupDoi)
    if (!lookup) {
      lookup = lookupOclc(lookupDoi)
        .then(response => response?.data?.worldcat_url || null)
        .catch(() => null)
      worldCatLookups.set(lookupDoi, lookup)
    }
    lookup.then(setDirectUrl)
  } : undefined
  const href = directUrl || url

  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      onClick={onLinkClick?.(href)}
      onMouseEnter={resolveWorldCat}
      onFocus={resolveWorldCat}
      className="hover:underline"
      style={{ color: 'var(--color-link)', overflowWrap: 'anywhere', wordBreak: 'break-all' }}
    >
      {href}
    </a>
  )
}
