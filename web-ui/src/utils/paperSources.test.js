import { describe, expect, it } from 'vitest'
import { parseBulkSources } from './paperSources'

describe('parseBulkSources', () => {
  it('accepts HTTP(S) URLs and arXiv identifiers, ignoring blank lines', () => {
    const text = [
      '2401.12345',
      '',
      '2309.12345v2',
      'arXiv:2303.18223',
      'hep-th/9901001',
      'https://arxiv.org/abs/2312.00001',
      '  https://example.org/paper.pdf  ',
    ].join('\n')

    expect(parseBulkSources(text)).toEqual({
      sources: ['2401.12345', '2309.12345v2', 'arXiv:2303.18223', 'hep-th/9901001', 'https://arxiv.org/abs/2312.00001', 'https://example.org/paper.pdf'],
      problems: [],
    })
  })

  it('names each line that is neither a URL nor an arXiv ID', () => {
    const { sources, problems } = parseBulkSources('not a url\n2401.12345\nhttp://\nftp://example.org/x')

    expect(sources).toEqual(['2401.12345'])
    expect(problems).toEqual([
      { line: 1, value: 'not a url', reason: 'Not a URL (http:// or https://) or an arXiv ID' },
      { line: 3, value: 'http://', reason: 'The URL has no valid host name' },
      { line: 4, value: 'ftp://example.org/x', reason: 'Not a URL (http:// or https://) or an arXiv ID' },
    ])
  })

  it('refuses http(s) URLs without "//" like the server does', () => {
    const { sources, problems } = parseBulkSources('http:/example.com/a\nhttps:example.com\nHTTPS://example.com/ok')

    expect(sources).toEqual(['HTTPS://example.com/ok'])
    expect(problems).toEqual([
      { line: 1, value: 'http:/example.com/a', reason: 'The URL has no valid host name' },
      { line: 2, value: 'https:example.com', reason: 'The URL has no valid host name' },
    ])
  })
})
