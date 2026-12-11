import { useId, useState } from 'react'
import { collectReferenceLinks, formatReferenceLinkType } from '../../../utils/referenceLinks'
import { LaunchIcon } from '../DetailIcons'
import Toggle from './Toggle'
import { citingPassages, matchSource } from '../detailModel'

const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many)

function Quote({ text, marker }) {
  const at = marker ? text.indexOf(marker) : -1
  if (at < 0) return <p className="sv-passage__quote">{text}</p>
  return (
    <p className="sv-passage__quote">
      {text.slice(0, at)}<mark className="sv-passage__mark">{marker}</mark>{text.slice(at + marker.length)}
    </p>
  )
}

const location = (ctx, i) => [ctx.section && 'Section ' + ctx.section, ctx.page && 'page ' + ctx.page].filter(Boolean).join(' · ') || 'Passage ' + (i + 1)

/** VERIFICATION: match source, citing passages and links (§7). */
export default function Verification({ row, onViewInDocument }) {
  const { ref } = row
  const [contextOpen, setContextOpen] = useState(false)
  const [linksOpen, setLinksOpen] = useState(false)
  const contextId = useId()
  const linksId = useId()
  const passages = citingPassages(ref)
  const links = collectReferenceLinks(ref)
  const source = matchSource(ref)
  const marker = '[' + row.number + ']'
  return (
    <div className="sv-card__verification">
      <h4 className="sv-card__section-label">Verification</h4>
      <dl className="sv-rows">
        <div className="sv-row"><dt>Match source</dt><dd>{source ? <strong>{source}</strong> : <span className="sv-none">none</span>}</dd></div>
        <div className="sv-row"><dt>Context</dt><dd>{passages.length
          ? <Toggle open={contextOpen} onToggle={() => setContextOpen(v => !v)} controls={contextId} chevronWhenClosed={false}
            show={'Show ' + plural(passages.length, 'citing passage', 'citing passages')}
            hide={'Hide ' + plural(passages.length, 'citing passage', 'citing passages')} />
          : <span className="sv-none">none</span>}</dd></div>
      </dl>
      {contextOpen && (
        <ol id={contextId} className="sv-passages">
          {passages.map((ctx, i) => (
            <li key={i} className="sv-passage">
              <Quote text={(ctx.sentence || ctx.text).trim()} marker={ctx.marker || marker} />
              <div className="sv-passage__foot">
                <span>{location(ctx, i)}</span>
                <button type="button" className="no-hover-fx sv-dlink" onClick={() => onViewInDocument(ctx, i)}>View in document</button>
              </div>
            </li>
          ))}
        </ol>
      )}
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
