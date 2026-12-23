import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import DeepSearchBlock from './DeepSearchBlock'

const on = { cancel: vi.fn(), deepSearch: vi.fn(), dismissSearch: vi.fn(), verifyAgain: vi.fn(), suggest: vi.fn() }

describe('DeepSearchBlock source count', () => {
  it('counts searched sources with the shared wording while running', () => {
    render(<DeepSearchBlock state={{ kind: 'running', total: 12, done: 3 }} format="apa" on={on} />)
    expect(screen.getByText('3 of 12 active sources searched.')).toBeVisible()
  })

  it('names the searched sources when nothing better was found', () => {
    render(<DeepSearchBlock state={{ kind: 'none', total: 12 }} format="apa" on={on} />)
    expect(screen.getByText('12 active sources searched, no better match found.')).toBeVisible()
  })
})

describe('DeepSearchBlock match', () => {
  const show = fields => render(<DeepSearchBlock format="apa" on={on}
    state={{ kind: 'better', total: 12, reference: { title: 'Example Domain', status: 'verified', ...fields } }} />)

  it('claims a matching record only for a database', () => {
    show({ matched_database: 'CrossRef' })
    expect(screen.getByText('12 active sources searched. CrossRef has a record that matches this reference.')).toBeVisible()
  })

  it('says what was checked when only the cited page answered', () => {
    show({ matched_database: 'Web Page', verified_via_website: true })
    expect(screen.getByText('12 active sources searched. The cited link responds. The title was matched roughly at most. Authors, year and venue were not confirmed.')).toBeVisible()
  })
})
