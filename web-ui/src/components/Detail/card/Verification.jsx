import { useId, useState } from 'react'
import { collectReferenceLinks, formatReferenceLinkType } from '../../../utils/referenceLinks'
import { LaunchIcon } from '../DetailIcons'
import Toggle from './Toggle'
import { citingPassages, matchSource } from '../detailModel'

const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many)

/** VERIFICATION: match source and links (§7); passages are above the card. */
export default function Verification({ row }) {
  const { ref } = row
  const [linksOpen, setLinksOpen] = useState(false)
  const linksId = useId()
  const passages = citingPassages(ref)
  const links = collectReferenceLinks(ref)
  const source = matchSource(ref)
  return (
    <div className="sv-card__verification">
      <h4 className="sv-card__section-label">Verification</h4>
      <dl className="sv-rows">
        <div className="sv-row"><dt>Match source</dt><dd>{source ? <strong>{source}</strong> : <span className="sv-none">none</span>}</dd></div>
        {!passages.length && <div className="sv-row"><dt>Context</dt><dd><span className="sv-none">none</span></dd></div>}
      </dl>
      <dl className="sv-rows sv-rows--links">
        <div className="sv-row"><dt>Links</dt><dd>{links.length
          ? <Toggle open={linksOpen} onToggle={() => setLinksOpen(v => !v)} controls={linksId} chevronWhenClosed={false}
            show={'Show ' + plural(links.length, 'link', 'links')} hide={'Hide ' + plural(links.length, 'link', 'links')} />
          : <span className="sv-none">none</span>}</dd></div>
      </dl>
      {linksOpen && (
        <ul id={linksId} className="sv-links">
          {links.map(link => (
            <li key={link.url} className="sv-links__row">
              <span className="sv-links__label">{formatReferenceLinkType(link.type) || 'Link'}</span>
              <a href={link.url} target="_blank" rel="noopener noreferrer" className="sv-links__url">{link.url.replace(/^https?:\/\//, '')}</a>
              <LaunchIcon size={12} />
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
