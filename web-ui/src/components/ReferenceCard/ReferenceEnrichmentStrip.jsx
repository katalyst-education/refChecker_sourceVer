import { openExternal, isTauri } from '../../utils/tauriBridge'

/**
 * Display-only strip rendered under each verified reference showing
 * the OpenAlex / Crossref / S2 enrichment payload.
 *
 * Layout matches the SciSpace-style multi-row card the user requested:
 *
 *   [Journal Article]  Venue, Volume: 32, Issue: 10, Pages: 2541-2556. Oct 1, 2021
 *   Citing Patents: 0 · Citing Scholarly Works: 0 · Reference Count: 51
 *   [OpenAlex W…] [PMID] [PMC]
 *   Additional Info: [Funding] [Affiliation] [Field of Study]
 *
 * Quiet: when nothing useful is present (e.g. references that
 * verified via DBLP only) the component renders nothing.
 */
export default function ReferenceEnrichmentStrip({ enrichment }) {
  if (!enrichment || typeof enrichment !== 'object') return null

  const {
    cited_by_count,
    reference_count,
    citing_patents_count,
    is_open_access,
    openalex_id,
    pubmed_id,
    pmc_id,
    mag_id,
    publication_type,
    venue,
    publication_date,
    fields_of_study = [],
    has_funding,
    funders = [],
    has_affiliation,
    biblio,
  } = enrichment

  // Honest publication date: a display-ready string from the backend.
  // Guard against empty / placeholder values so a content-free date never
  // gates an otherwise-empty strip (R01/K2). Used both for the gate below
  // and for the Row-1 render so the two stay in lock-step.
  const pubDateRaw = (typeof publication_date === 'string' ? publication_date.trim() : '')
  const hasPubDate = !!pubDateRaw && !/^(n\/?a|none|null|unknown)$/i.test(pubDateRaw)

  const hasAnyBadge = (
    cited_by_count != null ||
    reference_count != null ||
    citing_patents_count != null ||
    is_open_access != null ||
    openalex_id || pubmed_id || pmc_id || mag_id ||
    publication_type ||
    venue ||
    hasPubDate ||
    (Array.isArray(fields_of_study) && fields_of_study.length > 0) ||
    has_funding ||
    has_affiliation ||
    (biblio && (biblio.volume || biblio.issue || biblio.first_page))
  )
  if (!hasAnyBadge) return null

  const PUB_TYPE_LABEL = {
    'journal-article': 'Journal Article',
    'proceedings-article': 'Conference Proceedings',
    'proceedings': 'Conference Proceedings',
    'book': 'Book',
    'book-chapter': 'Book Chapter',
    'dissertation': 'Dissertation',
    'preprint': 'Preprint',
    'posted-content': 'Preprint',
    'report': 'Report',
    'review': 'Review',
    'editorial': 'Editorial',
  }
  const prettyPubType = publication_type
    ? (PUB_TYPE_LABEL[publication_type.toLowerCase()] || publication_type)
    : null

  // Row-1 metadata line: bibliographic detail ONLY (Volume / Issue /
  // Pages). The venue name is intentionally NOT repeated here — the
  // main reference-card section above already shows the venue (often
  // as an acronym like "ANZ J Surg") and its hover surfaces the
  // OpenAlex-resolved full name. Showing both as plain text below
  // produced visible duplication that the user flagged.
  const bibBits = []
  if (biblio?.volume) bibBits.push(`Volume: ${biblio.volume}`)
  if (biblio?.issue) bibBits.push(`Issue: ${biblio.issue}`)
  if (biblio?.first_page && biblio?.last_page) {
    bibBits.push(`Pages: ${biblio.first_page}-${biblio.last_page}`)
  } else if (biblio?.first_page) {
    bibBits.push(`Page: ${biblio.first_page}`)
  }
  const metaLine = bibBits.join(', ')

  // Row-2 counters (inline text, not chips — matches the target screenshot).
  // R35: when an OpenAlex Work id is present the count tiles become real
  // drill-down links (Citations → the works citing this one; Reference Count
  // → this work's OpenAlex page). With no id they stay plain text — but EVERY
  // tile now carries a title for parity with Citations (no inert, unexplained
  // numbers). Citing Patents is always informational (no per-patent list).
  const counters = []
  if (typeof citing_patents_count === 'number') {
    counters.push({
      label: 'Citing Patents',
      value: citing_patents_count.toLocaleString('en-US'),
      title: 'Patents that cite this work (OpenAlex). Informational — not a drill-down.',
    })
  }
  if (typeof cited_by_count === 'number') {
    counters.push({
      label: 'Citations',
      value: cited_by_count.toLocaleString('en-US'),
      title: 'Times this work is cited by other scholarly works (OpenAlex / Semantic Scholar / Crossref)',
      href: openalex_id
        ? `https://openalex.org/works?filter=cites:${openalex_id}`
        : null,
      linkTitle: 'See the works citing this paper on OpenAlex',
    })
  }
  if (typeof reference_count === 'number') {
    counters.push({
      label: 'Reference Count',
      value: reference_count.toLocaleString('en-US'),
      title: 'References this work itself cites',
      href: openalex_id ? `https://openalex.org/${openalex_id}` : null,
      linkTitle: 'Open this work on OpenAlex to see its reference list',
    })
  }

  const hasIdRow = !!(openalex_id || pubmed_id || pmc_id || mag_id)
  const hasAdditional = has_funding || has_affiliation || (Array.isArray(fields_of_study) && fields_of_study.length > 0)

  return (
    <div className="flex flex-col gap-1.5 mt-2 text-[11px]" style={{ color: 'var(--color-text-secondary)' }}>
      {/* Row 1: "Type:" label + publication type chip + bibliographic
          detail. The type chip used to float alone with no context; now
          it's labelled "Type:" so the user can tell what it means at
          a glance. Year is NOT repeated here — main metadata above. */}
      {(prettyPubType || metaLine || hasPubDate) && (
        <div className="flex flex-wrap items-center gap-2">
          {prettyPubType && (
            <>
              <span style={{ color: 'var(--color-text-muted)' }}>Type:</span>
              <PubTypeChip>{prettyPubType}</PubTypeChip>
            </>
          )}
          {metaLine && (
            <span style={{ color: 'var(--color-text-secondary)' }}>{metaLine}</span>
          )}
          {/* Real full publication date (e.g. "Oct 1, 2021"). Rendered as
              plain text — it is NOT a link/button (no dead-button risk) and
              shows only when the backend supplied a real value (R01/K2). */}
          {hasPubDate && (
            <span style={{ color: 'var(--color-text-muted)' }}>
              Published: <span style={{ color: 'var(--color-text-secondary)' }}>{pubDateRaw}</span>
            </span>
          )}
        </div>
      )}

      {/* Row 2: inline counters. Each tile carries a title (R35 parity); when
          an OpenAlex id is present, Citations / Reference Count become real
          drill-down links rendered via CountValue (an <a> in Tauri-safe form),
          otherwise the value stays plain <strong> text. */}
      {counters.length > 0 && (
        <div className="flex flex-wrap items-center" style={{ color: 'var(--color-text-muted)' }}>
          {counters.map((c, i) => (
            <span key={c.label} className="flex items-center" title={c.title || undefined}>
              {i > 0 && <span className="mx-2">·</span>}
              <span>{c.label}: </span>
              <CountValue value={c.value} href={c.href} linkTitle={c.linkTitle} />
            </span>
          ))}
        </div>
      )}

      {/* Row 3: external identifiers. */}
      {hasIdRow && (
        <div className="flex flex-wrap items-center gap-1.5">
          {openalex_id && (
            <PillLink href={`https://openalex.org/${openalex_id}`} icon="🅾" title="Open in OpenAlex">
              {openalex_id}
            </PillLink>
          )}
          {pubmed_id && (
            <PillLink href={`https://pubmed.ncbi.nlm.nih.gov/${pubmed_id}/`} icon="🅿" title="Open in PubMed">
              PMID {pubmed_id}
            </PillLink>
          )}
          {pmc_id && (
            <PillLink
              href={`https://www.ncbi.nlm.nih.gov/pmc/articles/PMC${pmc_id.replace(/^PMC/i, '')}/`}
              icon="📄"
              title="Open in PubMed Central"
            >
              PMC {pmc_id.replace(/^PMC/i, '')}
            </PillLink>
          )}
        </div>
      )}

      {/* Row 4: Additional Info — yellow/orange status pills */}
      {hasAdditional && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="font-medium" style={{ color: 'var(--color-text-muted)' }}>Additional Info:</span>
          {has_funding && (
            <InfoPill title={funders.length ? `Funded by ${funders.join('; ')}` : 'Funded'}>
              $ Funding
            </InfoPill>
          )}
          {has_affiliation && (
            <InfoPill title="Author institutions on file">
              🏛 Affiliation
            </InfoPill>
          )}
          {Array.isArray(fields_of_study) && fields_of_study.slice(0, 3).map(fos => (
            <InfoPill key={fos} title="Field of Study">
              🔬 {fos}
            </InfoPill>
          ))}
          {is_open_access === true && (
            <InfoPill title="Open Access" variant="success">
              🔓 Open Access
            </InfoPill>
          )}
        </div>
      )}
    </div>
  )
}

/**
 * Round "Journal Article" / "Conference Proceedings" type chip — sits
 * at the start of row 1, matching the screenshot's blue-link style.
 */
function PubTypeChip({ children }) {
  return (
    <span
      className="px-1.5 py-0.5 rounded font-medium"
      style={{
        background: 'var(--color-info-bg)',
        color: 'var(--color-info)',
        border: '1px solid var(--color-border)',
        whiteSpace: 'nowrap',
      }}
    >
      {children}
    </span>
  )
}

/**
 * Row-2 count value (R35). When `href` is supplied the number is a real
 * drill-down link to OpenAlex; otherwise it's plain bold text. The link is
 * Tauri-safe — in the desktop shell a left-click is intercepted and routed
 * through `openExternal` so it opens in the system browser, not the webview.
 * No href ⇒ no <a>, so a count with no OpenAlex id is never a dead link.
 */
function CountValue({ value, href, linkTitle }) {
  if (!href) {
    return (
      <strong className="ml-1" style={{ color: 'var(--color-text-primary)' }}>{value}</strong>
    )
  }
  const handleClick = (e) => {
    if (!isTauri()) return
    e.preventDefault()
    try { openExternal(href) } catch { /* fall through to default nav */ }
  }
  return (
    <a
      href={href}
      onClick={handleClick}
      target="_blank"
      rel="noopener noreferrer"
      title={linkTitle || ''}
      className="ml-1 font-semibold hover:underline"
      style={{ color: 'var(--color-link, #3b82f6)', textDecoration: 'none' }}
    >
      {value}
    </a>
  )
}

function PillLink({ href, children, icon, title }) {
  const handleClick = (e) => {
    if (!isTauri()) return
    e.preventDefault()
    try { openExternal(href) } catch { /* fall through */ }
  }
  return (
    <a
      href={href}
      onClick={handleClick}
      target="_blank"
      rel="noopener noreferrer"
      className="px-2 py-0.5 rounded-full inline-flex items-center gap-1 hover:opacity-80 font-medium transition-opacity"
      style={{
        background: 'var(--color-info-bg)',
        color: 'var(--color-link, #3b82f6)',
        border: '1px solid var(--color-info, #3b82f6)',
        whiteSpace: 'nowrap',
        textDecoration: 'none',
      }}
      title={title || ''}
    >
      {icon && <span aria-hidden="true">{icon}</span>}
      <span>{children}</span>
    </a>
  )
}

/**
 * Bottom-row Additional-Info pill (yellow/amber by default, matching
 * the screenshot's Funding / Affiliation / Field of Study chips).
 */
function InfoPill({ children, title, variant = 'warning' }) {
  const palette = {
    warning: { fg: 'var(--color-warning)', bg: 'var(--color-warning-bg)' },
    success: { fg: 'var(--color-success)', bg: 'var(--color-success-bg)' },
    suggestion: { fg: 'var(--color-suggestion)', bg: 'var(--color-suggestion-bg)' },
  }[variant] || { fg: 'var(--color-warning)', bg: 'var(--color-warning-bg)' }
  return (
    <span
      className="px-2 py-0.5 rounded-full inline-flex items-center gap-1 font-medium"
      style={{
        background: palette.bg,
        color: palette.fg,
        border: `1px solid ${palette.fg}33`,
        whiteSpace: 'nowrap',
      }}
      title={title || ''}
    >
      {children}
    </span>
  )
}
