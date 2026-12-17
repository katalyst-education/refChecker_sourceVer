// WCAG contrast of themed colours for unit tests. jsdom neither resolves var()
// nor lays out, so components are checked by the colour values they set and
// the token values come straight from the stylesheet sources (light :root,
// .dark on top of it).
import indexCss from '../index.css?raw'
import svTokens from '../styles/sv-tokens.scss?raw'

const declarations = (source, selector) => {
  const text = source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '').replace(/\s\/\/.*$/gm, '')
  const start = text.search(new RegExp('^' + selector.replace('.', '\\.') + '\\s*\\{', 'm'))
  if (start < 0) return {}
  const body = text.slice(text.indexOf('{', start) + 1, text.indexOf('\n}', start))
  return Object.fromEntries([...body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)].map(([, name, value]) => [name, value.trim()]))
}

const light = { ...declarations(indexCss, ':root'), ...declarations(svTokens, ':root') }
export const THEMES = {
  light,
  dark: { ...light, ...declarations(indexCss, '.dark'), ...declarations(svTokens, '.dark') },
}

/** Resolve a CSS colour (hex, rgb() or var() chain) to [r, g, b]; throws on anything else. */
export function resolveColor(theme, value) {
  let current = String(value).trim()
  for (let depth = 0; depth < 10; depth += 1) {
    const reference = current.match(/^var\(\s*(--[\w-]+)\s*(?:,\s*(.+))?\)$/)
    if (!reference) break
    current = (THEMES[theme][reference[1]] ?? reference[2] ?? '').trim()
  }
  if (current === 'white') current = '#ffffff'
  const short = current.match(/^#([0-9a-f])([0-9a-f])([0-9a-f])$/i)
  if (short) current = '#' + short.slice(1).map(c => c + c).join('')
  const hex = current.match(/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i)
  if (hex) return hex.slice(1).map(part => parseInt(part, 16))
  const rgb = current.match(/^rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)$/)
  if (rgb) return rgb.slice(1).map(Number)
  throw new Error(`Cannot resolve opaque colour "${value}" in ${theme} theme`)
}

const luminance = (channels) => {
  const [r, g, b] = channels.map(c => c / 255).map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

/** WCAG 2 contrast ratio of two colours in the given theme ('light' | 'dark'). */
export function contrast(theme, foreground, background) {
  const [hi, lo] = [luminance(resolveColor(theme, foreground)), luminance(resolveColor(theme, background))].sort((a, b) => b - a)
  return (hi + 0.05) / (lo + 0.05)
}
