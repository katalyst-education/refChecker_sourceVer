import { fireEvent, render, screen, within } from '@testing-library/react'
import { useAuthStore } from '../stores/useAuthStore'
import { useDebugStore } from '../stores/useDebugStore'
import DebugPanel from './DebugPanel'

afterEach(() => {
  useAuthStore.setState(useAuthStore.getInitialState())
  useDebugStore.setState(useDebugStore.getInitialState())
})

it('keeps the debug toggle and tools within the same named complementary landmark', () => {
  useAuthStore.setState({ multiuser: false })
  useDebugStore.setState({ isVisible: false })
  render(<DebugPanel />)
  const tools = screen.getByRole('complementary', { name: 'Debug tools' })
  Object.defineProperty(Element.prototype, 'scrollIntoView', { configurable: true, value: vi.fn() })
  try {
    fireEvent.click(within(tools).getByRole('button', { name: 'Show Debug Panel' }))
    expect(within(tools).getByRole('button', { name: 'Hide Debug Panel' })).toBeVisible()
  } finally {
    delete Element.prototype.scrollIntoView
  }
})

it('does not expose a debug landmark to a multi-user non-admin', () => {
  useAuthStore.setState({ multiuser: true, user: { is_admin: false } })
  render(<DebugPanel />)
  expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Show Debug Panel' })).not.toBeInTheDocument()
})
