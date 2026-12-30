export default function RecentChecksLink({ onBack }) {
  return (
    <a href="/" className="underline" onClick={event => {
      if (!onBack || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      event.preventDefault()
      onBack()
    }}>Back to recent checks</a>
  )
}
