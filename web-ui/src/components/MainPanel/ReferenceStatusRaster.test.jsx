import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import ReferenceStatusRaster from './ReferenceStatusRaster'
import { referenceLabel } from '../../utils/correctionFields'

it('filters by status without disabling the dimmed numbered references', () => {
  const onSelect = vi.fn()
  const onFilter = vi.fn()
  render(<ReferenceStatusRaster rows={[
    { id: 'uid-alpha', label: referenceLabel({ entry_number: 7 }), title: 'First citation', status: 'warning' },
    { id: 'uid-beta', label: referenceLabel({ entry_number: 7 }), title: 'Second citation', status: 'verified' },
  ]} selectedId="uid-alpha" activeStatus="warning" onSelect={onSelect} onFilter={onFilter} />)
  const raster = within(screen.getByRole('group', { name: 'Reference status raster' }))
  const first = raster.getByRole('button', { name: 'Reference 7: First citation — Warning' })
  const second = raster.getByRole('button', { name: 'Reference 7: Second citation — Verified' })
  expect(first).toHaveAttribute('aria-pressed', 'true')
  expect(second).toHaveAttribute('data-dimmed', 'true')
  expect(second).toBeEnabled()
  fireEvent.click(second)
  expect(onSelect).toHaveBeenCalledWith('uid-beta')
  const legend = within(screen.getByRole('group', { name: 'Filter references by status' }))
  const warning = legend.getByRole('button', { name: 'Warning' })
  expect(warning).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(warning)
  expect(onFilter).toHaveBeenCalledWith(null)
  fireEvent.click(legend.getByRole('button', { name: 'Verified' }))
  expect(onFilter).toHaveBeenCalledWith('verified')
})
