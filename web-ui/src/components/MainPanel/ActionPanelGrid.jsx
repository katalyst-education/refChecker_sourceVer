import { createContext, useContext, useState } from 'react'

/**
 * Keeps the article tool triggers in place when a panel opens. Each panel
 * renders its details in a shared full-width region below the trigger grid.
 * One panel can be open at a time.
 *
 * Backward-compatible by design: a panel rendered WITHOUT this provider (unit
 * tests, or any legacy stacked usage) sees `useActionGrid() === null` and falls
 * back to its original trigger-then-content-stacked rendering. Grid mode is
 * entirely opt-in via context, so no existing behaviour changes.
 */
const ActionGridContext = createContext(null)

// eslint-disable-next-line react-refresh/only-export-components
export const useActionGrid = () => useContext(ActionGridContext)

export default function ActionPanelGrid({ children, className = 'rc-action-grid' }) {
  // Which panel's details are open (null = all collapsed). Accordion: opening
  // one closes the others. The trigger pills stay put regardless.
  const [openId, setOpenId] = useState(null)
  // The full-width host node the open panel portals its content into. A
  // callback ref into state so the portal re-renders once the node exists.
  const [host, setHost] = useState(null)

  const ctx = {
    host,
    isOpen: (id) => openId === id,
    // Open this panel (closing any other). Used by the primary trigger click.
    open: (id) => setOpenId(id),
    // Toggle this panel — used by a caret / re-click that should collapse it.
    toggle: (id) => setOpenId((cur) => (cur === id ? null : id)),
    close: () => setOpenId(null),
  }

  return (
    <ActionGridContext.Provider value={ctx}>
      <div className={className}>{children}</div>
      {/* Full-width details host. `:empty` collapses it so a closed accordion
          leaves no gap (see index.css .rc-action-grid-content). */}
      <div className="rc-action-grid-content" ref={setHost} />
    </ActionGridContext.Provider>
  )
}
