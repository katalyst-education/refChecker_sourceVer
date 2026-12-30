import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import StatsSection from './StatsSection'
import HealthBadge from './HealthBadge'
import { contrast } from '../../test/themeContrast'

vi.mock('../../utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

// HealthBadge animates the score with anime.js; stub it so the badge renders
// the final value synchronously and the tooltip counts are stable to assert.
vi.mock('animejs', () => ({
  default: (opts) => {
    if (opts && typeof opts.update === 'function') opts.update()
    if (opts && typeof opts.complete === 'function') opts.complete()
    return { pause: vi.fn() }
  },
}))

vi.mock('../../stores/useCheckStore', () => {
  const state = { statusFilter: [], setStatusFilter: vi.fn() }
  const useCheckStore = (selector) => selector ? selector(state) : state
  useCheckStore.getState = () => state
  return { useCheckStore }
})

// Capture the props the per-article walkthrough "video" (R24) is fed without
// drawing on a (jsdom-less) canvas. Each render records the latest props.
const animationProps = []
vi.mock('../Modals/ShareAnimationCanvas', () => ({
  default: (props) => {
    animationProps.push(props)
    return <div data-testid="stats-video" />
  },
}))

// Helper to build a reference object
const makeRef = (status, { errors = [], warnings = [], ...rest } = {}) => ({
  status,
  errors,
  warnings,
  ...rest,
})

describe('StatsSection warning count excludes refs that also have errors', () => {
  it('should not double-count refs with both errors and warnings', () => {
    // 3 refs with real errors; 2 of those ALSO have warnings
    // 2 refs with warnings-only (no errors)
    // 1 verified ref
    const references = [
      makeRef('error', {
        errors: [{ error_type: 'author', message: 'author mismatch' }],
        warnings: [{ message: 'year is approximate' }],
      }),
      makeRef('error', {
        errors: [{ error_type: 'title', message: 'title mismatch' }],
        warnings: [{ message: 'venue differs' }],
      }),
      makeRef('error', {
        errors: [{ error_type: 'year', message: 'wrong year' }],
      }),
      makeRef('warning', {
        warnings: [{ message: 'year off by 1' }],
      }),
      makeRef('warning', {
        warnings: [{ message: 'venue not found' }],
      }),
      makeRef('verified'),
    ]

    const stats = {
      total_refs: 6,
      processed_refs: 6,
      errors_count: 3,
      warnings_count: 4,
      suggestions_count: 0,
      unverified_count: 0,
    }

    render(
      <StatsSection
        stats={stats}
        isComplete={true}
        references={references}
        paperTitle="Test Paper"
        paperSource="https://example.com/paper"
      />
    )

    // The error badge should show 3 (refs with errors)
    // The warning badge should show 2 (refs with warnings ONLY, not 4)
    // The verified badge should show 1
    const badges = screen.getAllByRole('button')
    // Verified, Errors, Warnings badges (+ Export button)
    // Find the text content of all badge-like buttons
    const badgeTexts = badges.map(b => b.textContent.trim())

    // Verified=1, Errors=3, Warnings=2
    expect(badgeTexts).toContain('1')
    expect(badgeTexts).toContain('3')
    expect(badgeTexts).toContain('2')
    // Warnings should NOT show 4 (inclusive would count refs with both errors+warnings)
    expect(badgeTexts).not.toContain('4')
  })
})

// R16 (F2): the Citation-health badge and the Summary chips must agree —
// HealthBadge.computeScore must bucket refs warnings-ONLY (a ref with both an
// error and a warning is an error ref, not also a warning ref), exactly like
// the StatsSection chips. Before the fix the badge tooltip read 4 warnings
// where the chips showed 2.
describe('HealthBadge counts agree with StatsSection chip counts (R16)', () => {
  // Shared fixture: 3 error refs (2 of them also carry a warning),
  // 2 warning-only refs, 1 verified ref. Chips => Errors 3 · Warnings 2.
  const references = [
    makeRef('error', {
      errors: [{ error_type: 'author', message: 'author mismatch' }],
      warnings: [{ message: 'year is approximate' }],
    }),
    makeRef('error', {
      errors: [{ error_type: 'title', message: 'title mismatch' }],
      warnings: [{ message: 'venue differs' }],
    }),
    makeRef('error', {
      errors: [{ error_type: 'year', message: 'wrong year' }],
    }),
    makeRef('warning', { warnings: [{ message: 'year off by 1' }] }),
    makeRef('warning', { warnings: [{ message: 'venue not found' }] }),
    makeRef('verified'),
  ]

  it('reports the same error/warning ref counts the StatsSection chips show', () => {
    // HealthBadge in isolation — read its tooltip, which spells out the
    // per-status breakdown ("… · N warning(s) · M error(s) …").
    const { container, unmount } = render(<HealthBadge references={references} />)
    const tooltip = container.querySelector('span[title]').getAttribute('title')
    const warnFromBadge = Number(/(\d+)\s+warning/.exec(tooltip)?.[1])
    const errFromBadge = Number(/(\d+)\s+error/.exec(tooltip)?.[1])
    unmount()

    // The badge buckets warnings-only and errors-with-priority, so for this
    // fixture: 3 errors, 2 warnings (NOT 4 — the both-error+warning refs are
    // counted as errors only).
    expect(errFromBadge).toBe(3)
    expect(warnFromBadge).toBe(2)

    // StatsSection chips for the SAME references must match exactly.
    render(
      <StatsSection
        stats={{ total_refs: 6, processed_refs: 6 }}
        isComplete={true}
        references={references}
        paperTitle="Agreement Paper"
        paperSource="https://example.com/agree"
      />
    )
    // Row-1 Errors badge ("N references with errors") and row-1 Warnings
    // badge ("N references with warnings only") — both rows now read
    // "references with <issue>", so the error title appears on the row-2
    // chip too; assert at least one carrier shows the badge's count.
    const errChips = screen.getAllByTitle(/references? with (an error|errors)/i)
    const warnChip = screen.getByTitle(/references? with (a warning|warnings) only/i)
    expect(errChips.some(c => within(c).queryByText(String(errFromBadge)))).toBe(true)
    expect(within(warnChip).getByText(String(warnFromBadge))).toBeTruthy()
  })

  // The common unverified case: a ref whose ONLY error entry is
  // {error_type:'unverified'} ("could not verify / not found"). The chips
  // exclude it from the error bucket (getEffectiveReferenceStatus treats
  // unverified-only errors as NOT errors), so the badge must too. Before the
  // fix, HealthBadge's raw `(errors||[]).length > 0` test counted it as an
  // error ref → badge "1 error" vs chip "0 references with errors".
  it('does not count an unverified-only ref as an error (agrees with chips)', () => {
    const refs = [
      makeRef('error', { errors: [{ error_type: 'author', message: 'author mismatch' }] }),
      makeRef('unverified', { errors: [{ error_type: 'unverified', message: 'not found' }] }),
    ]

    const { container, unmount } = render(<HealthBadge references={refs} />)
    const tooltip = container.querySelector('span[title]').getAttribute('title')
    const errFromBadge = Number(/(\d+)\s+error/.exec(tooltip)?.[1])
    const warnFromBadge = Number(/(\d+)\s+warning/.exec(tooltip)?.[1])
    unmount()

    // 1 genuine error ref, the unverified-only ref is NOT an error.
    expect(errFromBadge).toBe(1)
    expect(warnFromBadge).toBe(0)

    // StatsSection chips for the SAME refs (isComplete=true so the unverified
    // ref finalizes) must match.
    render(
      <StatsSection
        stats={{ total_refs: 2, processed_refs: 2 }}
        isComplete={true}
        references={refs}
        paperTitle="Unverified Paper"
        paperSource="https://example.com/unverified"
      />
    )
    const errChips = screen.getAllByTitle(/references? with (an error|errors)/i)
    expect(errChips.some(c => within(c).queryByText(String(errFromBadge)))).toBe(true)
  })

})

// R48: ONE canonical count/health across the Summary badge AND the report card.
// Both surfaces must read the same buildReferenceSummary buckets so a check can
// never show e.g. badge 30 verified / 8 warn while the report card shows 29 / 9.
// This pins the badge<->report-card agreement (extends R16) including the
// verified-vs-warning boundary that produced the off-by-one.
describe('HealthBadge and StatsSection share one canonical summary (R48)', () => {
  // 2 verified + 1 warning-only + 1 error-with-also-a-warning. Canonical buckets
  // (getEffectiveReferenceStatus precedence): verified 2, warnings 1, errors 1.
  const references = [
    makeRef('verified'),
    makeRef('verified'),
    makeRef('warning', { warnings: [{ message: 'venue differs' }] }),
    makeRef('error', {
      errors: [{ error_type: 'title', message: 'title mismatch' }],
      warnings: [{ message: 'also a warning' }],
    }),
  ]

  it('badge tooltip counts equal the report-card chip counts', () => {
    const { container, unmount } = render(<HealthBadge references={references} />)
    const tooltip = container.querySelector('span[title]').getAttribute('title')
    const verFromBadge = Number(/(\d+)\s+verified/.exec(tooltip)?.[1])
    const warnFromBadge = Number(/(\d+)\s+warning/.exec(tooltip)?.[1])
    const errFromBadge = Number(/(\d+)\s+error/.exec(tooltip)?.[1])
    unmount()

    // Canonical: verified 2, warnings 1 (the error+warning ref is an error ref
    // only), errors 1.
    expect(verFromBadge).toBe(2)
    expect(warnFromBadge).toBe(1)
    expect(errFromBadge).toBe(1)

    render(
      <StatsSection
        stats={{ total_refs: 4, processed_refs: 4 }}
        isComplete={true}
        references={references}
        paperTitle="Canonical Paper"
        paperSource="https://example.com/canonical"
      />
    )
    // Report-card chips read the same canonical buckets.
    const verChip = screen.getByTitle(/references? fully verified/i)
    const warnChip = screen.getByTitle(/references? with (a warning|warnings) only/i)
    const errChips = screen.getAllByTitle(/references? with (an error|errors)/i)
    expect(within(verChip).getByText(String(verFromBadge))).toBeTruthy()
    expect(within(warnChip).getByText(String(warnFromBadge))).toBeTruthy()
    expect(errChips.some(c => within(c).queryByText(String(errFromBadge)))).toBe(true)
  })

  it('renders one citation-health % for the whole report (badge inside the card)', () => {
    // The badge passed in as the StatsSection healthBadge prop is the SAME
    // component instance the standalone badge renders — one source, one %.
    render(
      <StatsSection
        stats={{ total_refs: 4, processed_refs: 4 }}
        isComplete={true}
        references={references}
        paperTitle="Canonical Paper"
        paperSource="https://example.com/canonical"
        healthBadge={<HealthBadge references={references} />}
      />
    )
    const health = screen.getByTitle(/verified .* warning .* error/i)
    expect(health.textContent).toMatch(/Citation health/)
    expect(health.textContent).toMatch(/%/)
  })
})

describe('StatsSection progress count', () => {
  it('uses backend processed_refs instead of deriving progress from status buckets', () => {
    const references = [
      ...Array.from({ length: 24 }, () => makeRef('verified')),
      ...Array.from({ length: 14 }, () => makeRef('error', {
        errors: [{ error_type: 'author', message: 'author mismatch' }],
      })),
      ...Array.from({ length: 8 }, () => makeRef('warning', {
        warnings: [{ message: 'venue differs' }],
      })),
      ...Array.from({ length: 4 }, () => makeRef('unverified', {
        errors: [{ error_type: 'unverified', message: 'not found' }],
      })),
    ]

    render(
      <StatsSection
        stats={{
          total_refs: 59,
          processed_refs: 50,
          refs_verified: 24,
          refs_with_errors: 14,
          refs_with_warnings_only: 8,
          unverified_count: 4,
        }}
        isComplete={false}
        references={references}
        paperTitle="Test Paper"
        paperSource="https://example.com/paper"
      />
    )

    expect(screen.getByText('50/59 checked')).toBeTruthy()
    expect(screen.getByText('of 50')).toBeTruthy()
  })
})

describe('StatsSection issue summary', () => {
  const references = [
    makeRef('error', { errors: [{ error_type: 'author', message: 'author mismatch' }] }),
    makeRef('error', { errors: [{ error_type: 'title', message: 'title mismatch' }] }),
    makeRef('warning', { warnings: [{ message: 'venue differs' }] }),
    makeRef('verified'),
  ]

  it('does not duplicate the reference issue controls in a filter row', () => {
    render(
      <StatsSection
        stats={{ total_refs: 4, processed_refs: 4 }}
        isComplete={true}
        references={references}
        paperTitle="Filter Chip Paper"
        paperSource="https://example.com/chips"
      />
    )
    expect(screen.queryByText('Filter by issue')).toBeNull()
    expect(screen.queryAllByRole('button').filter(b => b.hasAttribute('aria-pressed'))).toHaveLength(0)
  })
})

describe('StatsSection issue controls', () => {
  it('keeps issue filtering available from the reference status buttons', () => {
    const references = [
      makeRef('error', { errors: [{ error_type: 'author', message: 'author mismatch' }] }),
      makeRef('warning', { warnings: [{ message: 'venue differs' }] }),
      makeRef('warning', { warnings: [{ message: 'year differs' }] }),
      makeRef('verified', { suggestions: [{ message: 'add a DOI' }] }),
      makeRef('unverified'),
    ]
    render(
      <StatsSection
        stats={{ total_refs: 5, processed_refs: 5 }}
        isComplete={true}
        references={references}
        paperTitle="Plural Paper"
        paperSource="https://example.com/plural"
      />
    )
    expect(screen.getByTitle('1 reference with an error')).toBeTruthy()
    expect(screen.getByTitle('2 references with warnings only')).toBeTruthy()
    expect(screen.getByTitle('1 reference with a suggestion only')).toBeTruthy()
    expect(screen.getByTitle('1 reference could not be verified')).toBeTruthy()
  })
})

// The animated walkthrough "video" must live ONLY in the Share popup, never
// inline in the Summary stats (reverts R24's stats-page placement per user
// request). The mocked ShareAnimationCanvas renders a `stats-video` testid, so
// asserting its absence guards against the canvas leaking back into this view.
describe('StatsSection does NOT render the walkthrough video inline', () => {
  it('renders no ShareAnimationCanvas in the stats summary', () => {
    animationProps.length = 0
    render(
      <StatsSection
        stats={{ total_refs: 7, processed_refs: 7 }}
        isComplete={true}
        references={[makeRef('verified'), makeRef('error', { errors: [{ error_type: 'year' }] })]}
        paperTitle="Video Paper"
        paperSource="https://example.com/video"
      />
    )
    expect(screen.queryByTestId('stats-video')).toBeNull()
    expect(animationProps.length).toBe(0)
  })
})

// B27: the legacy "Check details" counts and the citation-health score are text
// on the panel / chip surfaces and need WCAG AA (4.5:1) in both themes.
describe('Check details text contrast', () => {
  it.each(['light', 'dark'])('keeps every reference count readable on its chip in %s', theme => {
    const references = [
      makeRef('verified'),
      makeRef('error', { errors: [{ error_type: 'year', message: 'wrong year' }] }),
      makeRef('warning', { warnings: [{ message: 'venue differs' }] }),
      makeRef('verified', { suggestions: [{ message: 'add a DOI' }] }),
      makeRef('unverified'),
    ]
    render(<StatsSection stats={{ total_refs: 5, processed_refs: 5 }} isComplete={true} references={references} />)

    const chips = within(screen.getByRole('region', { name: 'Reference counts' })).getAllByRole('button')
      .filter(chip => chip.querySelector('.font-bold'))
    expect(chips).toHaveLength(5)
    for (const chip of chips) {
      const count = chip.querySelector('.font-bold')
      expect(contrast(theme, count.style.color, 'var(--color-bg-secondary)'), chip.title).toBeGreaterThanOrEqual(4.5)
      fireEvent.mouseEnter(chip)
      const hovered = chip.style.backgroundColor
      if (hovered && hovered !== 'transparent') {
        expect(contrast(theme, count.style.color, hovered), chip.title + ' (hover)').toBeGreaterThanOrEqual(4.5)
      }
      fireEvent.mouseLeave(chip)
    }
  })

  // 10 references: all verified 100, 7 verified 79, 4 verified 58, none verified 30, all errors 0.
  it.each([[10, 0], [7, 0], [4, 0], [0, 0], [0, 10]])('keeps the score readable with %i verified and %i errors', (verified, errors) => {
    const references = Array.from({ length: 10 }, (_, index) => (index < verified ? makeRef('verified')
      : index < verified + errors ? makeRef('error', { errors: [{ error_type: 'year', message: 'wrong year' }] })
        : makeRef('unverified')))
    render(<HealthBadge references={references} />)

    const score = screen.getByText(/^\d+%$/)
    for (const theme of ['light', 'dark']) {
      expect(contrast(theme, score.style.color, 'var(--color-bg-tertiary)'), theme + ' ' + score.textContent).toBeGreaterThanOrEqual(4.5)
    }
  })
})
