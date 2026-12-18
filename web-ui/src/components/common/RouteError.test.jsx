import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import RouteError from './RouteError'

it('explains a missing check and provides a real link to Recent checks', () => {
  const onBack = vi.fn()
  render(<RouteError check status={404} onBack={onBack} />)
  expect(screen.getByRole('heading', { name: 'Check not found' })).toBeVisible()
  expect(screen.getByRole('alert')).toHaveTextContent('may have been deleted')
  const back = screen.getByRole('link', { name: 'Back to recent checks' })
  expect(back).toHaveAttribute('href', '/')
  fireEvent.click(back)
  expect(onBack).toHaveBeenCalledOnce()
})
