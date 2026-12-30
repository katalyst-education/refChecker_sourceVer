import { useEffect, useRef } from 'react'

/** Modal confirmation/input dialog in the start-page style (native <dialog>). */
export default function StartDialog({ title, submitLabel = title, closeLabel = 'Cancel', danger = false, busy = false, canSubmit = true, error, onClose, onSubmit, children }) {
  const ref = useRef(null)
  const cancel = useRef(null)
  const opener = useRef(document.activeElement)
  useEffect(() => {
    const dialog = ref.current
    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal()
      else dialog.setAttribute('open', '')
    }
    return () => {
      if (typeof dialog.close === 'function') dialog.close()
      else dialog.removeAttribute('open')
      // The dialog is out of the page by now, so the browser does not return focus itself.
      if (!document.activeElement || document.activeElement === document.body) opener.current?.focus()
    }
  }, [])
  // The confirmation button was disabled during the request and lost the focus.
  useEffect(() => {
    const focused = document.activeElement
    if (error && !busy && (!ref.current.contains(focused) || focused.disabled)) cancel.current.focus()
  }, [error, busy])
  return (
    <dialog ref={ref} className="sv-dialog" aria-labelledby="sv-dialog-title"
      onCancel={(event) => { event.preventDefault(); if (!busy) onClose() }}>
      <form onSubmit={(event) => { event.preventDefault(); if (!busy && canSubmit) onSubmit() }}>
        <h2 id="sv-dialog-title" className="sv-dialog__title">{title}</h2>
        <div className="sv-dialog__body">
          {error && <p role="alert" className="sv-dialog__error">{error}</p>}
          {children}
        </div>
        <div className="sv-dialog__actions">
          <button ref={cancel} type="button" className="no-hover-fx sv-button sv-button--secondary" disabled={busy} onClick={onClose}>{closeLabel}</button>
          <button type="submit" className={'no-hover-fx sv-button ' + (danger ? 'sv-button--danger' : 'sv-button--primary')} disabled={busy || !canSubmit}>{submitLabel}</button>
        </div>
      </form>
    </dialog>
  )
}
