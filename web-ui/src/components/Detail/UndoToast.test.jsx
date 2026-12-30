import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import UndoToast from './UndoToast'

it.each([[false, 'Undo'], [true, 'Undo check removal']])('names the scope of undo after library removal (%s)', (libraryRemoved, action) => {
  const onUndo = vi.fn()
  render(<UndoToast label={{ sourceNumber: 1, entry: '[1]' }} libraryRemoved={libraryRemoved} onUndo={onUndo} />)

  fireEvent.click(screen.getByRole('button', { name: action }))

  expect(onUndo).toHaveBeenCalledOnce()
})
