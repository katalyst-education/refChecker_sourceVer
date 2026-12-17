import { render } from '@testing-library/react'
import LegacyReferenceDetails from './LegacyReferenceDetails'

const rowActions = vi.hoisted(() => ({ props: null }))
vi.mock('../ReferenceCard/ReferenceCard', () => ({ default: () => null }))
vi.mock('../MainPanel/ReferenceActionsBar', () => ({
  ReferenceRowActions: props => { rowActions.props = props; return null },
}))

const refs = new Proxy({ selectedCheckId: 7, canRemoveOrRestore: true }, {
  get: (target, key) => (key in target ? target[key] : vi.fn()),
})
const row = status => ({ status, position: 1, raw: { index: 1, ref_uid: 'u1' }, ref: { status } })

describe('LegacyReferenceDetails', () => {
  it('drops Edit and Remove for a reference a finished check never checked', () => {
    render(<LegacyReferenceDetails row={row('not-checked')} refs={refs} lists={[]} isComplete inProgress={false} total={2} />)
    expect(rowActions.props.onRemove).toBeUndefined()
    expect(rowActions.props.onEditMetadata).toBeUndefined()
  })

  it('keeps Edit and Remove for checked references', () => {
    render(<LegacyReferenceDetails row={row('verified')} refs={refs} lists={[]} isComplete inProgress={false} total={2} />)
    expect(rowActions.props.onRemove).toBeTypeOf('function')
    expect(rowActions.props.onEditMetadata).toBeTypeOf('function')
  })
})
