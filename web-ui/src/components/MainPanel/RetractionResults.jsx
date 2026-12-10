import { useEffect, useState } from 'react'
import { getCheckRetractions } from '../../utils/api'
import { isTauri, openExternal } from '../../utils/tauriBridge'

export default function RetractionResults({ checkId, references }) {
  const [snapshot, setSnapshot] = useState(null)

  useEffect(() => {
    let active = true
    let timer

    async function readResults() {
      try {
        const { data } = await getCheckRetractions(checkId)
        if (!active) return
        const retracted = data.results?.filter(reference => reference.status === 'retracted') ?? []
        setSnapshot({ checkId, references, retracted })
        if (data.pending > 0) timer = setTimeout(readResults, 1500)
      } catch {
        // Keep any previously confirmed findings available if a refresh fails.
      }
    }

    readResults()
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [checkId, references])

  if (!snapshot || snapshot.checkId !== checkId || snapshot.references !== references || !snapshot.retracted.length) {
    return null
  }
  const { retracted } = snapshot

  return (
    <section aria-label="Retracted references" className="mb-3 rounded-lg border p-3 text-sm"
      style={{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }}>
      <div role="alert">
        <h3 className="font-semibold" style={{ color: 'var(--color-error)' }}>
          {retracted.length} {retracted.length === 1 ? 'reference flagged' : 'references flagged'} as retracted by OpenAlex.
        </h3>
      </div>
      <ul className="mt-2 max-h-80 space-y-1 overflow-y-auto text-xs">
        {retracted.map((reference, position) => {
          const href = `https://doi.org/${encodeURI(reference.doi)}`
          return (
            <li key={position}>
              [{reference.index}] {reference.title || reference.openalex_title || reference.doi}
              <a href={href} target="_blank" rel="noopener noreferrer" className="ml-1.5 underline"
                style={{ color: 'var(--color-accent)' }}
                onClick={event => {
                  if (isTauri()) {
                    event.preventDefault()
                    openExternal(href)
                  }
                }}>DOI ↗</a>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
