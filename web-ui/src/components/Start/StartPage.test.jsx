import { render, screen } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import AppHeader from '../Shell/AppHeader'
import StartPage from './StartPage'

// The list has its own tests; here only the page outline matters.
vi.mock('./RecentChecks', () => ({ default: () => <section aria-label="Recent checks" /> }))

describe('StartPage', () => {
  it('titles the page with an h2 below the single h1 of the header', () => {
    render(
      <>
        <AppHeader section="checks" onNavigate={() => {}} />
        <StartPage input={<div>input</div>} />
      </>,
    )
    expect(screen.getByRole('heading', { level: 2, name: 'Check a document' })).toBeTruthy()
    const h1 = screen.getAllByRole('heading', { level: 1 })
    expect(h1).toHaveLength(1)
    expect(h1[0].textContent).toBe('SourceVerifier')
  })
})
