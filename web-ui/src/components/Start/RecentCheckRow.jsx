import { useId } from 'react'
import CheckOverflowMenu from './CheckOverflowMenu'
import StatusStrip from './StatusStrip'
import { relativeTime } from './checkSummary'
import { ChevronRightIcon, LayersIcon, LinkIcon, TextAlignLeftIcon, UploadIcon, WarningAltIcon } from './StartIcons'

const SOURCES = {
  batch: [LayersIcon, 'Bulk'],
  file: [UploadIcon, 'Uploaded'],
  text: [TextAlignLeftIcon, 'Pasted text'],
  url: [LinkIcon, 'URL'],
}

/** One row of the Recent-checks list (Figma 47:699 §10); the whole row opens the check. */
export default function RecentCheckRow({ title, source, timestamp, summary, description, menuOpen, onMenuOpenChange, actions, now }) {
  const statusId = useId()
  const [SourceIcon, sourceLabel] = SOURCES[source] || SOURCES.file
  const time = relativeTime(timestamp, now)
  return (
    <li className={'sv-recent__row sv-recent__row--' + description.tone} data-menu-open={menuOpen || undefined}>
      <div className="sv-recent__info">
        <h3 className="sv-recent__title">
          <button type="button" className="no-hover-fx sv-recent__open" aria-describedby={statusId} onClick={actions.open}>{title}</button>
        </h3>
        <p className="sv-recent__meta">
          <SourceIcon size={13} />
          <span>{sourceLabel}{time && <> · <time dateTime={String(timestamp)}>{time}</time></>}</span>
        </p>
      </div>
      <div className="sv-recent__strip"><StatusStrip counts={summary.counts} /></div>
      <div className="sv-recent__status" id={statusId}>
        {description.tone === 'progress' && <span className="sv-spinner" aria-hidden="true" />}
        <p>
          <span className="sv-recent__headline">{description.headline}</span>
          {description.detail && <span className="sv-recent__detail">{description.detail}</span>}
          {summary.incompleteLists > 0 && (
            <span className="sv-recent__incomplete">
              <WarningAltIcon size={14} />
              <span>{source !== 'batch' ? 'List may be incomplete'
                : summary.incompleteLists === 1 ? '1 list may be incomplete' : summary.incompleteLists + ' lists may be incomplete'}</span>
            </span>
          )}
        </p>
      </div>
      <CheckOverflowMenu title={title} open={menuOpen} onOpenChange={onMenuOpenChange} actions={actions} />
      <span className="sv-recent__chevron" aria-hidden="true"><ChevronRightIcon size={18} /></span>
    </li>
  )
}
