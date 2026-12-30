import { render } from '@testing-library/react'
import DocumentView from './DocumentView'

// jsdom has no layout: model the canvas geometry the measurement reads.
function withGeometry({ contextHeight, cardHeight, rowTop = 600, rowHeight = 30 }, run) {
  const gap = 8
  const proto = HTMLElement.prototype
  const saved = ['offsetHeight', 'offsetTop'].map(key => [key, Object.getOwnPropertyDescriptor(proto, key)])
  const rect = proto.getBoundingClientRect
  proto.getBoundingClientRect = function () {
    return this.tagName === 'LI' ? new DOMRect(0, rowTop, 400, rowHeight) : new DOMRect(0, 0, 1200, 3000)
  }
  Object.defineProperty(proto, 'offsetHeight', { configurable: true, get() {
    if (this.classList.contains('sv-detail-slot')) return contextHeight + (contextHeight ? gap : 0) + cardHeight
    if (this.tagName === 'ARTICLE') return cardHeight
    return this.dataset.context != null ? contextHeight : 0
  } })
  Object.defineProperty(proto, 'offsetTop', { configurable: true, get() {
    return this.tagName === 'ARTICLE' && contextHeight ? contextHeight + gap : 0
  } })
  try {
    return run()
  } finally {
    proto.getBoundingClientRect = rect
    for (const [key, descriptor] of saved) {
      if (descriptor) Object.defineProperty(proto, key, descriptor)
      else delete proto[key]
    }
  }
}

function renderCanvas(contextHeight) {
  const entryRefs = { current: {} }
  const { container } = render(
    <DocumentView narrow={false} anchorId="r" cardKey="r" entryRefs={entryRefs}
      paper={<ol><li ref={node => { entryRefs.current.r = node }}>Row</li></ol>}
      card={<div className="sv-detail-slot">{contextHeight > 0 && <div data-context="" />}<article>Card</article></div>} />,
  )
  const aside = container.querySelector('.sv-canvas__aside')
  const top = parseFloat(aside.style.marginBlockStart) + 18
  const line = parseFloat(container.querySelector('.sv-connector').style.insetBlockStart)
  return { top, line }
}

describe('DocumentView: details slot beside the selected entry', () => {
  const center = 600 + 30 / 2

  it('keeps the connector on the card when long citing passages sit above it', () => {
    withGeometry({ contextHeight: 320, cardHeight: 500 }, () => {
      const { top, line } = renderCanvas(320)
      const cardTop = top + 320 + 8
      expect(top + line).toBe(center)
      // The line meets the card itself (below its top edge), not the passages.
      expect(line - (cardTop - top)).toBeGreaterThanOrEqual(24)
      expect(line - (cardTop - top)).toBeLessThanOrEqual(500)
      expect(cardTop).toBe(center - 24)
    })
  })

  it('keeps the previous card lead when the passages are short', () => {
    withGeometry({ contextHeight: 40, cardHeight: 500 }, () => {
      const { top, line } = renderCanvas(40)
      expect(top).toBe(center - 230)
      expect(top + line).toBe(center)
    })
  })

  it('keeps the previous placement without passages', () => {
    withGeometry({ contextHeight: 0, cardHeight: 120 }, () => {
      const { top } = renderCanvas(0)
      expect(top).toBe(center - 80)
    })
  })
})
