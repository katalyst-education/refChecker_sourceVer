import { useRef, useState } from 'react'
import { AddIcon } from './DetailIcons'
import ListNamePopover from './ListNamePopover'

/**
 * References | Chat & summarize | list tabs | "+" (§2). Arrow keys move
 * between tabs; "+" opens the New list popover (§14).
 */
export default function CheckTabs({ tab, onTab, lists, countFor, canCreateList, listMutations, onListCreated }) {
  const [creating, setCreating] = useState(false)
  const addRef = useRef(null)
  const tabs = [
    { key: 'references', label: 'References' },
    { key: 'chat', label: 'Chat & summarize' },
    ...lists.map(list => ({ key: 'list:' + list.id, label: list.name, count: countFor(list.id) })),
  ]
  const onKeyDown = (event, index) => {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
    if (!step) return
    event.preventDefault()
    const next = tabs[(index + step + tabs.length) % tabs.length]
    onTab(next.key)
    event.currentTarget.parentElement.querySelector('[data-tab="' + next.key + '"]')?.focus()
  }
  const create = async name => {
    const result = await listMutations.run('create', { name })
    if (!result.ok) return
    setCreating(false)
    onListCreated(result.list)
  }
  return (
    <div className="sv-dtabs-wrap">
      <div className="sv-dtabs" role="tablist" aria-label="Check views">
        {tabs.map((item, index) => (
          <button key={item.key} type="button" role="tab" data-tab={item.key} aria-selected={tab === item.key}
            tabIndex={(tab ?? 'references') === item.key ? 0 : -1} className="no-hover-fx sv-tab" onClick={() => onTab(item.key)}
            onKeyDown={event => onKeyDown(event, index)}>
            {item.label}
            {item.count != null && <span className="sv-tab__count">{item.count}</span>}
          </button>
        ))}
      </div>
      {canCreateList && (
        <span className="sv-tab-add">
        <button ref={addRef} type="button" className={'no-hover-fx sv-tab sv-tab--add' + (creating ? ' is-open' : '')}
          aria-label="New list" aria-expanded={creating} onClick={() => { listMutations.setError(''); setCreating(open => !open) }}>
          <AddIcon size={16} />
        </button>
        {creating && (
          <ListNamePopover action="create" busy={listMutations.busy} error={listMutations.error} className="sv-pop--new-list"
            onSubmit={create} onClose={() => setCreating(false)} returnFocus={addRef} />
        )}
        </span>
      )}
    </div>
  )
}
