import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import Button from './Button'
import IconButton from './IconButton'
import LabelSizer from './LabelSizer'

// R33 — unified button styling: the shared token system. R52 — click-state
// stability: no state changes a control's width/height/radius/border. jsdom does
// not run layout (getBoundingClientRect returns 0), so we assert the *geometry-
// bearing style declarations* are present and invariant across states — that IS
// what guarantees the rendered box can't reflow.

describe('Button — pill geometry (R33/R52)', () => {
  it('pill size pins height, radius, padding and box-sizing from the shared tokens', () => {
    render(<Button size="pill" variant="outline">Summarize this article</Button>)
    const btn = screen.getByRole('button')
    expect(btn.style.height).toBe('var(--control-h)')
    expect(btn.style.minHeight).toBe('var(--control-h)')
    expect(btn.style.borderRadius).toBe('var(--control-radius)')
    expect(btn.style.padding).toBe('0 var(--control-pad-x)')
    expect(btn.style.boxSizing).toBe('border-box')
    expect(btn.className).toContain('rc-control') // the focus-visible ring
  })

  it('uses the themed fill and border for outline actions', () => {
    render(<Button size="pill" variant="outline">Summarize this article</Button>)
    const button = screen.getByRole('button')
    expect(button.style.backgroundColor).toBe('var(--outline-fill)')
    expect(button.style.border).toBe('var(--control-border)')
  })

  it('loading swaps ONLY the icon slot to a spinner — the geometry-bearing styles are identical to rest', () => {
    const icon = <svg data-testid="icon" />
    const { rerender } = render(
      <Button size="pill" variant="outline" icon={icon}>Summary ready</Button>,
    )
    const idle = screen.getByRole('button')
    const idleGeom = [idle.style.height, idle.style.minHeight, idle.style.borderRadius, idle.style.padding, idle.style.boxSizing]
    expect(screen.getByTestId('icon')).toBeInTheDocument()

    rerender(
      <Button size="pill" variant="outline" icon={icon} loading>Summarizing…</Button>,
    )
    const busy = screen.getByRole('button')
    const busyGeom = [busy.style.height, busy.style.minHeight, busy.style.borderRadius, busy.style.padding, busy.style.boxSizing]
    // Geometry is byte-for-byte identical busy vs idle (R52 — no reflow on click).
    expect(busyGeom).toEqual(idleGeom)
    // The icon is replaced by the spinner; the icon slot itself never changes size.
    expect(screen.queryByTestId('icon')).toBeNull()
    expect(busy.querySelector('.animate-spin')).toBeTruthy()
  })

  it('disabled keeps the variant fill/border and only dims (never swaps to grey)', () => {
    const { rerender } = render(<Button size="pill" variant="danger">x</Button>)
    const fill = screen.getByRole('button').style.backgroundColor
    rerender(<Button size="pill" variant="danger" disabled>x</Button>)
    const dis = screen.getByRole('button')
    expect(dis.style.backgroundColor).toBe(fill)         // same fill, not grey
    expect(dis.style.opacity).toBe('0.6')                // dimmed only
    expect(dis.style.backgroundColor).not.toContain('bg-tertiary')
  })
})

describe('IconButton — fixed square (R52)', () => {
  it('is a fixed 28×28 square by default, 22×22 with size="sm", radius from token', () => {
    const { rerender } = render(<IconButton><svg /></IconButton>)
    const md = screen.getByRole('button')
    expect(md.className).toContain('rc-iconbtn')
    expect(md.className).not.toContain('rc-iconbtn-sm')
    expect(md.className).toContain('rc-control')

    rerender(<IconButton size="sm"><svg /></IconButton>)
    expect(screen.getByRole('button').className).toContain('rc-iconbtn-sm')
  })

})

describe('LabelSizer — reserves the longest-label width (R52, BUTTON_DESIGN §3.1)', () => {
  it('renders every candidate as a hidden, non-reflowing, aria-hidden sizer plus the live label', () => {
    const candidates = ['Summarize this article', 'Summarizing…', 'Summary ready']
    render(<LabelSizer candidates={candidates}>Summarizing…</LabelSizer>)
    // The live label is visible exactly once (the visible overlay).
    const visible = document.querySelector('span[style*="text-align: left"]')
    expect(visible.textContent).toBe('Summarizing…')
    // Every candidate is present as a hidden sizer so the box is as wide as the
    // longest real string — never narrower, so swaps can't shrink/grow it.
    const hidden = Array.from(document.querySelectorAll('span[aria-hidden="true"]'))
    expect(hidden.map((s) => s.textContent)).toEqual(candidates)
    hidden.forEach((s) => {
      expect(s.style.visibility).toBe('hidden')
      expect(s.style.whiteSpace).toBe('nowrap')   // each candidate occupies space, can't wrap
    })
  })
})
