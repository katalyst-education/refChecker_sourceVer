import { render, screen } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import AppHeader from '../Shell/AppHeader'
import StartPage from './StartPage'

// The list has its own tests; here only the page outline matters.
vi.mock('./RecentChecks', () => ({ default: () => <section aria-label="Recent checks" /> }))

describe('StartPage', () => {
  it('gives the page its own primary heading', () => {
    render(
      <>
        <AppHeader section="checks" onNavigate={() => {}} />
        <StartPage input={<div>input</div>} />
      </>,
    )
    const title = screen.getByRole('heading', { level: 1, name: 'Check a document' })
    expect(screen.getAllByRole('heading', { level: 1 })).toEqual([title])
  })
})
