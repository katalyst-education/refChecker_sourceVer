import { afterEach, describe, it, expect, vi } from 'vitest'
import { applyStatusFilter, buildReferenceSummary } from './referenceStatus'
import { classifyCorrectionReference, hasActionableCorrection } from './correctionUtils'
import { exportResultsAsJsonl, exportResultsAsPlainText, filterIssuesForStyle, getCorrectionCandidate } from './formatters'
import { formatDate, formatAuthors, truncate, formatFileSize, getStatusColors, formatReference, displayReferenceValue, exportReferenceAsBibtex, exportReferenceAsStyle, exportResultsAsMarkdown, normalizeAuthors, isEtAlSentinel, hasEtAlSentinel, plural, countLabel } from './formatters'

describe('supported correction patches', () => {
  const source = { title: 'A source citation', authors: ['Alice Author'], volume: '12', year: 2024 }

  it.each(['volume', 'issue', 'pages', 'article_number', 'edition', 'publisher', 'series'])(
    'withholds a stale %s candidate when the finding requires review', field => {
      const ref = { ...source, warnings: [{ error_type: field, correction_supported: false,
        [`ref_${field}_correct`]: 'Review replacement' }], corrected_reference: { [field]: 'Review replacement' } }
      expect(getCorrectionCandidate(ref)).toEqual({})
      expect(exportReferenceAsBibtex(ref)).not.toContain('Review replacement')
    },
  )

  it('exports a supported volume fix while retaining review-only authors', () => {
    const ref = { ...source, corrected_reference: { volume: '13', authors: ['Unsupported Author'] },
      warnings: [{ error_type: 'author', correction_supported: false,
        metadata_classification: 'author_list_unverified', ref_authors_correct: 'Unsupported Author' }] }
    expect(getCorrectionCandidate(ref)).toEqual({ volume: '13' })
    const output = exportReferenceAsBibtex(ref)
    expect(output).toContain('volume = {13}')
    expect(output).toContain('Alice Author')
    expect(output).not.toContain('Unsupported Author')
  })

  it('withholds disputed identities throughout the correction preview', () => {
    const ref = { ...source, corrected_reference: { title: 'Unsupported title', volume: '13' },
      candidate_identity_assessment: { conflicting_identifiers: ['doi'] },
      errors: [{ error_type: 'title', ref_title_correct: 'Unsupported title' }],
      warnings: [{ error_type: 'volume', ref_volume_correct: '13' }] }
    expect(getCorrectionCandidate(ref)).toEqual({})
    expect(exportReferenceAsBibtex(ref)).not.toContain('Unsupported title')
    expect(exportReferenceAsBibtex(ref)).toContain('volume = {12}')
  })

  it('preserves source fields awaiting an extraction review', () => {
    const ref = { ...source, extraction_provenance: { review: { volume: { parsed: '12', source: 'Uncertain' } } },
      corrected_reference: { volume: '13' }, warnings: [{ error_type: 'volume', ref_volume_correct: '13' }] }
    expect(getCorrectionCandidate(ref)).toEqual({})
    expect(exportReferenceAsBibtex(ref)).toContain('volume = {12}')
  })
})

describe('complete author-list differences', () => {
  const actual = ['Sibaz Medcdof Ahmad', 'Cbeez Siu Luarh', 'K. Sapuej', 'Sazeud H. Zuedo']
  const authorDiff = {
    status: 'different', cited_authors: ['S. Ahmad'], actual_authors: actual,
    matched: [{ cited: 'S. Ahmad', cited_position: 1, actual: actual[0], actual_position: 1 }],
    missing: actual.slice(1).map((name, index) => ({ name, position: index + 2 })),
    extra: [], substitutions: [], order_changes: [],
    cited_truncated: false, actual_truncated: false,
  }
  const authorFinding = {
    error_type: 'author',
    error_details: 'Author count mismatch: 1 cited vs 4 correct. Missing authors: Cbeez Siu Luarh; K. Sapuej; Sazeud H. Zuedo.',
    actual_value: actual.join('; '), author_list_diff: authorDiff,
    metadata_classification: 'author_list_mismatch', correction_supported: false,
  }

  it.each(['mla', 'ieee', 'apa'])('keeps source omissions visible under %s style', style => {
    const ref = { authors: ['S. Ahmad'], verified_authors: actual, author_list_diff: authorDiff }
    expect(filterIssuesForStyle([authorFinding], ref, style)).toEqual([authorFinding])
  })

  it('retains a complete comparison when only the reference carries its payload', () => {
    const issue = { error_type: 'author', error_details: 'Author count mismatch: 1 cited vs 4 correct' }
    const ref = { authors: ['S. Ahmad'], verified_authors: actual, author_list_diff: authorDiff }
    expect(filterIssuesForStyle([issue], ref, 'mla')).toEqual([issue])
  })

  it.each([
    [false, false], [false, true], [true, false], [true, true],
  ])('preserves the cited author list in review-only previews (saved=%s, confirmation=%s)', (saved, confirmation) => {
    const ref = {
      title: 'Role of mixing duration', year: 2018,
      authors: ['S. Ahmad'], cited_metadata: { authors: ['S. Ahmad'] },
      warnings: [{ ...authorFinding, requires_user_confirmation: confirmation }],
      corrected_reference: saved ? { authors: actual } : null,
    }
    for (const rendered of [exportReferenceAsBibtex(ref), exportReferenceAsStyle(ref, 'ieee')]) {
      expect(rendered).toContain('Ahmad')
      expect(rendered).not.toContain('Luarh')
      expect(rendered).not.toContain('Sapuej')
      expect(rendered).not.toContain('Zuedo')
    }
    expect(hasActionableCorrection(ref, 'ieee')).toBe(false)
  })

  it('uses cited metadata when a whole-list comparison is uncertain', () => {
    const ref = {
      title: 'Thesis', year: 2012, authors: ['Database Contributor'],
      cited_metadata: { authors: ['Printed Author'] },
      author_list_diff: { ...authorDiff, status: 'uncertain' },
      corrected_reference: { title: 'Confirmed thesis title', authors: ['Replacement Contributor'] },
      warnings: [{ error_type: 'author', error_details: 'Author 1 mismatch', actual_value: 'Replacement Contributor' }],
    }
    const rendered = exportReferenceAsBibtex(ref)
    expect(rendered).toContain('Printed Author')
    expect(rendered).toContain('Confirmed thesis title')
    expect(rendered).not.toContain('Replacement Contributor')
    expect(rendered).not.toContain('Database Contributor')
  })

  it('retains every named difference in the Markdown report', () => {
    const markdown = exportResultsAsMarkdown({
      paperTitle: 'Audit', stats: {},
      references: [{ title: 'Role of mixing duration', authors: ['S. Ahmad'], warnings: [authorFinding] }],
    })
    expect(markdown).toContain('Missing authors: Cbeez Siu Luarh; K. Sapuej; Sazeud H. Zuedo.')
  })
})

describe('formatters', () => {
  it.each([
    [false, false], [false, true], [true, false], [true, true],
  ])('preserves cited thesis authors when contributor roles need review (saved=%s, confirmation=%s)', (saved, confirmation) => {
    const ref = {
      title: 'Nidobipzda Sevajucoecen von Dünnschichtsolarzellen',
      authors: ['S. E. Gioßujcödjil'],
      year: 2012,
      warnings: [{
        error_type: 'author',
        error_details: 'Contributor roles need review.',
        actual_value: ['Stefan Ewald Gioßujcödjil', 'Carsten Agert', 'Jüpfol Parisi'],
        ref_authors_correct: 'Stefan Ewald Gioßujcödjil, Carsten Agert, Jüpfol Parisi',
        metadata_classification: 'contributor_role_unverified',
        correction_supported: false,
        requires_user_confirmation: confirmation,
      }],
      corrected_reference: saved ? { authors: ['Stefan Ewald Gioßujcödjil', 'Carsten Agert', 'Jüpfol Parisi'] } : null,
    }

    for (const rendered of [exportReferenceAsBibtex(ref, 0), exportReferenceAsStyle(ref, 'ieee')]) {
      expect(rendered).toContain('Gioßujcödjil')
      expect(rendered.includes('Agert')).toBe(false)
      expect(rendered.includes('Parisi')).toBe(false)
    }
    expect(hasActionableCorrection(ref, 'ieee')).toBe(false)
  })

  it('uses the cited authors when the contributor assessment is uncertain', () => {
    const ref = {
      title: 'Thesis', year: 2012,
      authors: ['S. E. Gioßujcödjil', 'Carsten Agert'],
      cited_metadata: { authors: ['S. E. Gioßujcödjil'] },
      contributor_assessment: { status: 'uncertain' },
      corrected_reference: { authors: ['Carsten Agert'], title: 'Confirmed thesis title' },
      warnings: [{ error_type: 'author', error_details: 'Author 1 mismatch', actual_value: 'Carsten Agert' }],
    }
    const rendered = exportReferenceAsBibtex(ref, 0)
    expect(rendered).toContain('Gioßujcödjil')
    expect(rendered).toContain('Confirmed thesis title')
    expect(rendered.includes('Agert')).toBe(false)
  })

  it('retains cited names for unsupported author corrections without a role classification', () => {
    const ref = {
      title: 'Thesis', authors: ['S. E. Gioßujcödjil'], year: 2012,
      warnings: [{ error_type: 'author', error_details: 'Author 1 mismatch', actual_value: 'Carsten Agert', correction_supported: false }],
    }
    expect(exportReferenceAsStyle(ref, 'ieee')).toContain('Gioßujcödjil')
    expect(exportReferenceAsStyle(ref, 'ieee').includes('Agert')).toBe(false)
  })

  it('keeps a saved author disagreement visible under IEEE with a longer database author list', () => {
    const authors = ['M. Hugtes', 'K. Agioc', 'A. Musovof']
    const actual = 'Sta, I., Jrigbo, M., Hupke, M., Baudluj, M. F., Julvu, R., Kegtccu, M., Kiwkolcus, M., Emceaiuu, H.'
    const error = {
      error_type: 'author',
      error_details: `no matching authors:\n       cited:  ${authors.join(', ')}\n       actual: ${actual}`,
      actual_value: actual,
    }
    const saved = { title: 'Structural and ondatah properties of teromoir doocozo fukgd', authors, status: 'error', errors: [error], warnings: [] }
    const reopened = JSON.parse(JSON.stringify(saved))
    const row = { ...reopened, errors: filterIssuesForStyle(reopened.errors, reopened, 'ieee') }

    expect(row.errors).toEqual([error])
    expect(classifyCorrectionReference(row, true).has('error')).toBe(true)
    expect(applyStatusFilter([row], ['error'], true)).toEqual([row])
    expect(buildReferenceSummary({ references: [row], isComplete: true }).references.errors).toBe(1)
    expect(JSON.parse(exportResultsAsJsonl({ references: [row] }))).toMatchObject({
      status: 'error', error_count: 1, errors: [error.error_details],
    })
  })

  it('suppresses a count-only warning when the cited names match the leading authors', () => {
    const issue = { warning_type: 'author', warning_details: 'Author count mismatch: 1 cited vs 3 correct' }
    const ref = { authors: ['J. Smith', 'et al.'], verified_authors: ['John Smith', 'Mary Chen', 'S. Arcij'] }

    expect(filterIssuesForStyle([issue], ref, 'mla')).toEqual([])
    expect(filterIssuesForStyle([issue], { ...ref, authors: ['M. Chen', 'et al.'] }, 'mla')).toEqual([issue])
  })

  describe('exportResultsAsMarkdown', () => {
    it('marks website-verified references as verified', () => {
      const markdown = exportResultsAsMarkdown({
        paperTitle: 'Test paper',
        stats: {},
        references: [{
          title: 'Website-verified reference',
          status: 'verified',
          verified_via_website: true,
          verified_url: 'https://example.org/source',
        }],
      })

      expect(markdown).toContain('Website-verified reference ✅')
      expect(markdown).not.toContain('Website-verified reference ❓')
    })
  })

  it.each([
    ['Markdown', exportResultsAsMarkdown, '**Authors:**'],
    ['plain text', exportResultsAsPlainText, 'Authors:'],
  ])('keeps the cited author truncation marker in %s', (_format, exportReport, label) => {
    const report = exportReport({
      stats: {},
      references: [{ title: 'Axioms', authors: ['A. Rivers', 'B. Park et al.', 'et al'] }],
    })

    expect(report.split('\n').find(line => line.includes(label))?.trim())
      .toBe(label + ' A. Rivers, B. Park, et al.')
  })

  describe('plural / countLabel', () => {
    it('uses the singular at exactly 1 and the plural everywhere else', () => {
      expect(plural(1, 'reference')).toBe('reference')
      expect(plural(0, 'reference')).toBe('references')
      expect(plural(2, 'reference')).toBe('references')
    })

    it('accepts an explicit plural for irregular forms', () => {
      expect(plural(1, 'an error', 'errors')).toBe('an error')
      expect(plural(3, 'an error', 'errors')).toBe('errors')
    })

    it('treats numeric strings like numbers (counts often arrive from JSON)', () => {
      expect(plural('1', 'ref')).toBe('ref')
      expect(plural('4', 'ref')).toBe('refs')
    })

    it('countLabel pairs the number with the right form', () => {
      expect(countLabel(1, 'Suggestion')).toBe('1 Suggestion')
      expect(countLabel(2, 'Suggestion')).toBe('2 Suggestions')
      expect(countLabel(0, 'reference')).toBe('0 references')
    })

    it('countLabel formats large numbers for readability', () => {
      expect(countLabel(1234, 'citation')).toBe('1,234 citations')
    })

    it('countLabel treats missing counts as zero rather than printing NaN', () => {
      expect(countLabel(undefined, 'ref')).toBe('0 refs')
      expect(countLabel(null, 'ref')).toBe('0 refs')
    })
  })

  describe('formatDate', () => {
    afterEach(() => {
      vi.useRealTimers()
    })

    it('should format ISO date string', () => {
      const result = formatDate('2024-01-08T10:30:00')
      expect(result).toBeTruthy()
      expect(typeof result).toBe('string')
    })

    it('should handle today date', () => {
      const now = new Date()
      const result = formatDate(now)
      expect(result).toContain('Today')
    })

    it('labels the previous calendar date as yesterday even when it is less than 24 hours ago', () => {
      vi.useFakeTimers()
      vi.setSystemTime(new Date(2026, 6, 14, 9, 0, 0))

      const result = formatDate(new Date(2026, 6, 13, 16, 0, 0))

      expect(result).toContain('Yesterday')
      expect(result).not.toContain('Today')
    })

    it('labels an earlier time on the same calendar date as today', () => {
      vi.useFakeTimers()
      vi.setSystemTime(new Date(2026, 6, 14, 23, 30, 0))

      expect(formatDate(new Date(2026, 6, 14, 0, 15, 0))).toContain('Today')
    })

    it('should handle invalid dates', () => {
      expect(formatDate('not a date')).toBe('Invalid Date')
    })
  })

  describe('formatAuthors', () => {
    it.each([
      [['A. Rivers', 'et al.'], 'A. Rivers et al.'],
      [['A. Rivers', 'B. Park et. al.', 'et al.'], 'A. Rivers, B. Park, et al.'],
      ['["A. Rivers", "et al. "]', 'A. Rivers et al.'],
      [['others'], 'et al.'],
    ])('exports one truncation marker for %j', (authors, expected) => {
      expect(formatAuthors(authors)).toBe(expected)
    })

    it('does not duplicate the sentinel when a long list is truncated', () => {
      const authors = Array.from({ length: 11 }, (_, i) => 'Author ' + (i + 1))
      const cited = [...authors, 'et al.']
      expect(formatAuthors(cited)).toBe(authors.slice(0, 10).join(', ') + ', et al.')
      expect(formatAuthors(cited, true)).toBe('Author 1 et al.')
    })

    it('should format two authors with and', () => {
      const authors = ['John Smith', 'Jane Doe']
      expect(formatAuthors(authors)).toBe('John Smith and Jane Doe')
    })

    it('should handle single author', () => {
      expect(formatAuthors(['John Smith'])).toBe('John Smith')
    })

    it('should handle three+ authors by showing all', () => {
      const authors = ['John Smith', 'Jane Doe', 'Bob Johnson']
      expect(formatAuthors(authors)).toBe('John Smith, Jane Doe, Bob Johnson')
    })

    it('should handle three+ authors with et al when truncate=true', () => {
      const authors = ['John Smith', 'Jane Doe', 'Bob Johnson']
      expect(formatAuthors(authors, true)).toBe('John Smith et al.')
    })

    it('should handle empty array', () => {
      expect(formatAuthors([])).toBe('Unknown authors')
    })

    it('should handle null/undefined', () => {
      expect(formatAuthors(null)).toBe('Unknown authors')
      expect(formatAuthors(undefined)).toBe('Unknown authors')
    })
  })

  describe('truncate', () => {
    it('should not truncate short strings', () => {
      expect(truncate('Hello', 10)).toBe('Hello')
    })

    it('should truncate long strings with ellipsis', () => {
      const longText = 'This is a very long string that needs truncation'
      const result = truncate(longText, 20)
      expect(result.length).toBeLessThanOrEqual(20)
      expect(result).toContain('...')
    })

    it('should handle null/undefined', () => {
      expect(truncate(null, 10)).toBeNull()
      expect(truncate(undefined, 10)).toBeUndefined()
    })

    it('should use default max length', () => {
      const text = 'A'.repeat(100)
      const result = truncate(text)
      expect(result.length).toBeLessThanOrEqual(50)
    })
  })

  describe('formatFileSize', () => {
    it('should format 0 bytes', () => {
      expect(formatFileSize(0)).toBe('0 Bytes')
    })

    it('should format bytes', () => {
      expect(formatFileSize(500)).toBe('500 Bytes')
    })

    it('should format KB', () => {
      expect(formatFileSize(1024)).toBe('1 KB')
    })

    it('should format MB', () => {
      expect(formatFileSize(1024 * 1024)).toBe('1 MB')
    })
  })

  describe('getStatusColors', () => {
    it('should return success colors for verified', () => {
      const result = getStatusColors('verified')
      expect(result.text).toContain('success')
    })

    it('should return error colors for error', () => {
      const result = getStatusColors('error')
      expect(result.text).toContain('error')
    })

    it('should return warning colors for warning', () => {
      const result = getStatusColors('warning')
      expect(result.text).toContain('warning')
    })

    it('should return muted colors for unknown status', () => {
      const result = getStatusColors('unknown')
      expect(result.text).toContain('muted')
    })
  })

  describe('formatReference', () => {
    it('should format reference with all fields', () => {
      const ref = {
        authors: ['John Smith'],
        year: '2020',
        title: 'Test Paper',
        venue: 'Test Journal'
      }
      const result = formatReference(ref)
      expect(result).toContain('John Smith')
      expect(result).toContain('2020')
      expect(result).toContain('Test Paper')
    })

    it('should handle missing fields', () => {
      const ref = { title: 'Test Paper' }
      const result = formatReference(ref)
      expect(result).toContain('Test Paper')
    })

    it('should omit no-date placeholders', () => {
      const ref = {
        authors: ['John Smith'],
        year: 'n.d.',
        title: 'Undated Tool',
        venue: 'N. D.'
      }
      const result = formatReference(ref)
      expect(result).toBe('John Smith "Undated Tool"')
      expect(displayReferenceValue('n.d.')).toBe('')
    })
  })

  describe('exportReferenceAsBibtex — corrected values', () => {
    it('previews and exports the complete supported publication correction payload', () => {
      const corrected = {
        edition: 'Third edition', publisher: 'Selected Press', series: 'Selected Series',
        volume: '4', issue: '5', pages: '239-248', article_number: 'e12345',
      }
      const ref = {
        title: 'Silicon transport handbook', authors: ['A. Author'], year: 2020,
        cited_metadata: {
          edition: 'Second edition', publisher: 'Original Press', series: 'Original Series',
          volume: '1', issue: '2', pages: '239-999', article_number: 'e99999',
        },
        corrected_reference: corrected,
        book_edition_assessment: { status: 'matched' },
        warnings: Object.keys(corrected).map(field => ({
          error_type: field, [`ref_${field}_correct`]: `lower priority ${field}`,
        })),
      }

      const bibtex = exportReferenceAsBibtex(ref)
      for (const [field, value] of Object.entries(corrected)) {
        const key = { issue: 'number', article_number: 'eid' }[field] || field
        expect(bibtex).toContain(`${key} = {${value}}`)
      }
      expect(bibtex).not.toContain('lower priority')
      expect(bibtex).not.toContain('Original Press')
      const preview = exportReferenceAsStyle(ref, 'ieee')
      for (const value of ['Third edition', 'Selected Press', 'Selected Series', 'vol. 4', 'no. 5', 'pp. 239-248', 'article e12345']) {
        expect(preview).toContain(value)
        expect(exportReferenceAsStyle(ref, 'plaintext')).toContain(value)
      }
    })

    it('applies explicit typed publication replacements in historical rows', () => {
      const ref = {
        title: 'An article about silicon transport', authors: ['A. Author'],
        venue: 'Journal of Thin Fukgd', publisher: 'Old Press', series: 'Old Series',
        volume: '1', issue: '2', pages: '239-999', article_number: 'e99999',
        warnings: [
          { error_type: 'publisher', ref_publisher_correct: 'New Press', actual_value: ['Unselected Press'] },
          { error_type: 'series', ref_series_correct: 'New Series' },
          { error_type: 'volume', ref_volume_correct: '65' },
          { error_type: 'issue', ref_issue_correct: '3' },
          { error_type: 'pages', ref_pages_correct: '239-248' },
          { error_type: 'article_number', ref_article_number_correct: 'e12345' },
        ],
      }
      const bibtex = exportReferenceAsBibtex(ref)
      for (const value of ['publisher = {New Press}', 'series = {New Series}', 'volume = {65}',
        'number = {3}', 'pages = {239-248}', 'eid = {e12345}']) expect(bibtex).toContain(value)
      expect(bibtex).not.toContain('Unselected Press')
      const preview = exportReferenceAsStyle(ref, 'ieee')
      expect(preview).toContain('Journal of Thin Fukgd, vol. 65, no. 3, pp. 239-248')
      expect(preview).not.toContain('New Press, vol.')
    })

    it('keeps original publication fields when alternatives lack supported replacements', () => {
      const ref = {
        title: 'Cjvbrah Structures', authors: ['A. Author'], year: 1963,
        edition: 'Display edition', publisher: 'Display Press', series: 'Display Series',
        cited_metadata: { edition: 'Second edition', publisher: 'Original Press', series: 'Original Series', volume: '1' },
        book_edition_assessment: { status: 'unverified' },
        warnings: [
          { error_type: 'edition', actual_value: 'Third edition' },
          { error_type: 'publisher', actual_value: ['Other Press', 'Another Press'] },
          { error_type: 'series', error_details: 'Series mismatch\ncited: Original Series\nactual: Other Series' },
        ],
        authoritative_urls: [{ type: 'doi', url: 'https://doi.org/10.1234/other-edition' }],
      }
      const bibtex = exportReferenceAsBibtex(ref)
      expect(bibtex).toContain('edition = {Second edition}')
      expect(bibtex).toContain('publisher = {Original Press}')
      expect(bibtex).toContain('series = {Original Series}')
      for (const value of ['Display', 'Other Press', 'Other Series', 'Third edition', '10.1234/other-edition']) {
        expect(bibtex).not.toContain(value)
      }
      expect(exportReferenceAsStyle(ref, 'ieee')).toContain('Original Press')
    })

    it('retains explicitly absent citation fields rather than display metadata', () => {
      const ref = {
        title: 'A cited article', edition: 'Third edition', publisher: 'Display Press',
        cited_metadata: { edition: null, publisher: null, series: null, volume: null },
      }
      const bibtex = exportReferenceAsBibtex(ref)
      expect(bibtex).toMatch(/^@article/)
      expect(bibtex).not.toContain('edition =')
      expect(bibtex).not.toContain('publisher =')
    })

    it('leaves fields unchanged when a finding explicitly withholds correction support', () => {
      const ref = {
        title: 'A cited handbook', edition: 'Second edition', publisher: 'Original Press',
        warnings: [{ error_type: 'publisher', ref_publisher_correct: 'Other Press', correction_supported: false }],
      }
      const bibtex = exportReferenceAsBibtex(ref)
      expect(bibtex).toContain('publisher = {Original Press}')
      expect(bibtex).not.toContain('Other Press')
    })

    it('keeps an unverified book catalogue arXiv link out of its citation export', () => {
      const ref = {
        title: 'A cited handbook', edition: 'Second edition', publisher: 'Original Press',
        book_edition_assessment: { status: 'unverified' },
        authoritative_urls: [{ type: 'arxiv', url: 'https://arxiv.org/abs/2401.12345' }],
      }
      expect(exportReferenceAsBibtex(ref)).not.toContain('2401.12345')
      expect(exportReferenceAsStyle(ref, 'ieee')).not.toContain('2401.12345')
    })

    it('keeps cited book details and treats a work-level lookup as review evidence', () => {
      const ref = {
        title: 'Cjvbrah Structures',
        authors: ['R. W. G. Wbtdihk'],
        year: 1963,
        cited_metadata: {
          title: 'Cjvbrah Structures', authors: ['R. W. G. Wbtdihk'], year: 1963,
          edition: '2nd ed.', volume: '1', publisher: 'Interscience Publishers',
        },
        book_edition_assessment: { status: 'unverified', first_publish_year: 1948 },
        warnings: [{
          error_type: 'edition_unverified',
          error_details: 'Edition unverified. The work was first published in 1948.',
        }],
        authoritative_urls: [{ type: 'other', url: 'https://openlibrary.org/works/OL6806991W' }],
      }
      const ieee = exportReferenceAsStyle(ref, 'ieee')
      expect(ieee).toContain('2nd ed., vol. 1, Interscience Publishers, 1963.')
      expect(ieee).not.toContain('1948')
      expect(ieee).not.toContain('openlibrary.org')
      expect(hasActionableCorrection(ref, 'ieee')).toBe(false)
      const bibtex = exportReferenceAsBibtex(ref)
      expect(bibtex).toMatch(/^@book/)
      expect(bibtex).toContain('edition = {2nd ed.}')
      expect(bibtex).toContain('year = {1963}')
    })

    it('previews the same matched candidate that apply_correction will store', () => {
      const ref = {
        title: 'Original cited title',
        authors: ['Original Author'],
        year: 2007,
        venue: 'Original venue',
        warnings: [{ error_type: 'possible_alternative', requires_user_confirmation: true }],
        corrected_reference: {
          title: 'Possible intended title',
          authors: [{ name: 'Candidate Author' }],
          year: 2009,
          venue: 'Candidate venue',
        },
      }

      const bibtex = exportReferenceAsBibtex(ref, 0)

      expect(bibtex).toContain('title = {Possible intended title}')
      expect(bibtex).toContain('author = {Candidate Author}')
      expect(bibtex).toContain('year = {2009}')
      expect(bibtex).toContain('journal = {Candidate venue}')
      expect(bibtex).not.toContain('Original cited title')
    })

    it('keeps full candidate metadata ahead of partial issue values', () => {
      // A lower-priority source may report only one abbreviated author while
      // the selected match has the full authoritative list. Apply Fix merges
      // corrected_reference, so the preview must present that same payload.
      const ref = {
        title: 'BiCA: Effective Biomedical Dense Retrieval with Citation-Aware Hard Negatives',
        authors: ['A. Sinha', 'P. S', 'R. Balaji', 'N. Bhatt'],
        year: 2026,
        venue: 'Proceedings of the AAAI Conference on Artificial Intelligence',
        warnings: [{ error_type: 'author', actual_value: 'P. K. S' }],
        corrected_reference: {
          authors: ['Aarush Sinha', 'Pavan Kizev S', 'Roshan Balaji', 'Nirav Pravinbhai Bhatt'],
          venue: 'Proceedings of the AAAI Conference on Artificial Intelligence',
        },
      }

      const ieee = exportReferenceAsStyle(ref, 'ieee')

      expect(ieee).toContain('A. Sinha, P. K. S, R. Balaji, N. P. Bhatt,')
      expect(ieee).not.toMatch(/^P\. K\. S,/)
    })

    it('replaces only the reported author position when no candidate exists', () => {
      const ref = {
        title: 'BiCA: Effective Biomedical Dense Retrieval with Citation-Aware Hard Negatives',
        authors: ['A. Sinha', 'P. S', 'R. Balaji', 'N. Bhatt'],
        year: 2026,
        venue: 'Proceedings of the AAAI Conference on Artificial Intelligence',
        warnings: [{
          error_type: 'author',
          error_details: 'Author 2 mismatch\n       cited:  P. S\n       actual: Pavan Kizev S',
          actual_value: 'Pavan Kizev S',
        }],
      }

      expect(exportReferenceAsStyle(ref, 'ieee')).toContain(
        'A. Sinha, P. K. S, R. Balaji, N. Bhatt,',
      )
    })

    it.each([false, true])(
      'preserves handbook contributors when an author is missing from a catalogue list',
      (hasSavedCorrection) => {
        const authors = ['J. W. Fjicazh', 'M. J. Wawit', 'G. W. Day', 'A. Fefjsuk', 'B. H. Cvie', 'M. G. Komcc', 'et al.']
        const correctedReference = hasSavedCorrection ? { authors: ['Marvin J. Wawit', ...authors.slice(1)] } : null
        const ref = {
          title: 'Handbook of ondatah materials',
          authors,
          year: 2018,
          venue: 'CRC Press',
          warnings: [{
            error_type: 'author',
            error_details: 'Author 1 mismatch\n       cited: J. W. Fjicazh (not found in author list - et al case)\n       actual: Marvin J. Wawit',
            actual_value: 'Marvin J. Wawit',
          }],
          authoritative_urls: [{ type: 'book', url: 'https://openlibrary.org/works/OL25118960W' }],
          corrected_reference: correctedReference,
        }
        const ieee = exportReferenceAsStyle(ref, 'ieee')
        expect(ieee).toContain(authors.slice(0, -1).join(', '))
        expect(ieee.match(/Wawit/g)).toHaveLength(1)
        expect(hasActionableCorrection(ref, 'ieee')).toBe(false)
        expect(hasActionableCorrection({
          ...ref, corrected_reference: { ...correctedReference, year: 2003 },
        }, 'ieee')).toBe(true)
      },
    )

    it('preserves every compact dotted initial in an as-cited IEEE reference', () => {
      const ref = {
        title: 'BiCA: Effective Biomedical Dense Retrieval with Citation-Aware Hard Negatives',
        authors: ['A. Sinha', 'P.K. S', 'R. Balaji', 'N.P. Bhatt'],
        year: 2026,
        venue: 'Association for the Advancement of Artificial Intelligence',
      }

      expect(exportReferenceAsStyle(ref, 'ieee')).toContain(
        'A. Sinha, P. K. S, R. Balaji, N. P. Bhatt,',
      )
    })

    it('decodes HTML character references in candidate metadata', () => {
      const ref = {
        title: 'Improving radiology report generation systems',
        authors: ['V. Ramesh'],
        year: 2022,
        corrected_reference: { venue: 'ML4H@NeurIPS, &#x32;022' },
      }

      expect(exportReferenceAsStyle(ref, 'ieee')).toContain('ML4H@NeurIPS, 2022')
    })

    it('includes year + venue + DOI named by errors/warnings (no authoritative_urls)', () => {
      // Regression for #53 (R06/R07): warnings name the missing year/venue via
      // typed correction fields, and a doi-type error names the verified DOI.
      // The corrected @article{awcomparison} bibtex must carry year=2018, the
      // venue, AND doi=10.5812/ijem.12104 — with NO ref.doi and NO
      // authoritative_urls to fall back on. The verifier-named DOI wins.
      const ref = {
        title: 'Comparison of osteoporosis pharmacotherapy fracture rates',
        authors: ['Reynolds AW', 'Liu G', 'Kocis PT'],
        // ref.doi intentionally absent — the DOI must come from the error.
        errors: [
          { error_type: 'doi', actual_value: '10.5812/ijem.12104' },
        ],
        warnings: [
          { error_type: 'year', error_details: "Year missing: should include '2018'", ref_year_correct: '2018' },
          { error_type: 'venue', error_details: "Venue missing: should include 'International Journal of Endocrinology and Metabolism'", ref_venue_correct: 'International Journal of Endocrinology and Metabolism' },
        ],
      }
      const bibtex = exportReferenceAsBibtex(ref, 0)
      expect(bibtex).toContain('2018')
      expect(bibtex).toContain('International Journal of Endocrinology and Metabolism')
      expect(bibtex).toContain('doi = {10.5812/ijem.12104}')
    })

    it('R06: a verifier-named DOI wins over the (wrong) cited ref.doi', () => {
      const ref = {
        title: 'Some paper',
        authors: ['Doe J'],
        doi: '10.0000/wrong.cited',
        errors: [{ error_type: 'doi', actual_value: 'https://doi.org/10.1234/correct.5678' }],
      }
      const bibtex = exportReferenceAsBibtex(ref, 0)
      // Emitted DOI is the verified one, normalized off the https://doi.org/ prefix.
      expect(bibtex).toContain('doi = {10.1234/correct.5678}')
      expect(bibtex).not.toContain('10.0000/wrong.cited')
    })

    it('R06: DOI from ref_doi_correct (no actual_value) is emitted in bibtex', () => {
      const ref = {
        title: 'Typed-correction paper',
        authors: ['Roe J'],
        warnings: [{ error_type: 'doi', ref_doi_correct: '10.9999/typed.doi' }],
      }
      const bibtex = exportReferenceAsBibtex(ref, 0)
      expect(bibtex).toContain('doi = {10.9999/typed.doi}')
    })

    it('R06: falls back to authoritative_urls DOI when no doi-type issue exists', () => {
      const ref = {
        title: 'Fallback paper',
        authors: ['Poe J'],
        authoritative_urls: [{ type: 'doi', url: 'https://doi.org/10.5555/from.url' }],
      }
      const bibtex = exportReferenceAsBibtex(ref, 0)
      expect(bibtex).toContain('doi = {10.5555/from.url}')
    })

    it('still honours explicit actual_value when present', () => {
      const ref = {
        title: 'Some paper',
        authors: ['Doe J'],
        errors: [{ error_type: 'year', actual_value: '2020' }],
      }
      const bibtex = exportReferenceAsBibtex(ref, 0)
      expect(bibtex).toContain('2020')
    })
  })

  // R41 / R09: et-al/"and others" truncation sentinels must never render as a
  // fake author chip; normalizeAuthors strips them from the display list.
  describe('normalizeAuthors — et-al sentinel filtering (R41)', () => {
    it('filters a trailing "et al." token from an array', () => {
      expect(normalizeAuthors(['Jane Smith', 'John Doe', 'et al.'])).toEqual(['Jane Smith', 'John Doe'])
    })

    it('filters "and others" / "others" sentinels (any case, trailing punctuation)', () => {
      expect(normalizeAuthors(['A. Author', 'and others'])).toEqual(['A. Author'])
      expect(normalizeAuthors(['A. Author', 'Others'])).toEqual(['A. Author'])
      expect(normalizeAuthors(['A. Author', 'ET AL'])).toEqual(['A. Author'])
    })

    it('filters the sentinel from a comma-separated string', () => {
      expect(normalizeAuthors('Jane Smith, John Doe, et al.')).toEqual(['Jane Smith', 'John Doe'])
    })

    it('keeps real names that merely contain "et" or "al" as substrings', () => {
      expect(normalizeAuthors(['Pete Albers', 'Alan Etheridge'])).toEqual(['Pete Albers', 'Alan Etheridge'])
    })

    it('isEtAlSentinel classifies only standalone truncation tokens', () => {
      expect(isEtAlSentinel('et al.')).toBe(true)
      expect(isEtAlSentinel('and others')).toBe(true)
      expect(isEtAlSentinel('Jane Smith')).toBe(false)
    })
  })

  // R09: detect a trailing et-al sentinel so the UI can offer an "et al. (show
  // N authors)" expand control to the full enriched list.
  describe('hasEtAlSentinel (R09)', () => {
    it.each([
      [['A. Rivers', 'B. Park et al.']],
      ['A. Rivers, B. Park et. al'],
      ['["A. Rivers", "B. Park ET AL."]'],
      [[{ name: 'A. Rivers' }, { name: 'B. Park et al.' }]],
    ])('splits attached suffixes from displayed names (%j)', (authors) => {
      expect(normalizeAuthors(authors)).toEqual(['A. Rivers', 'B. Park'])
      expect(hasEtAlSentinel(authors)).toBe(true)
    })

    it('does not interpret similar names or other abbreviations as suffixes', () => {
      const authors = ['Metal', 'Etal', 'A. Rivers e. a.']
      expect(normalizeAuthors(authors)).toEqual(authors)
      expect(hasEtAlSentinel(authors)).toBe(false)
    })

    it('is true when the raw list ends in an et-al token', () => {
      expect(hasEtAlSentinel(['Jane Smith', 'John Doe', 'et al.'])).toBe(true)
      expect(hasEtAlSentinel('Jane Smith, et al.')).toBe(true)
    })

    it('is false for a complete author list', () => {
      expect(hasEtAlSentinel(['Jane Smith', 'John Doe'])).toBe(false)
      expect(hasEtAlSentinel('Jane Smith, John Doe')).toBe(false)
    })

    it('is false for empty / null input', () => {
      expect(hasEtAlSentinel(null)).toBe(false)
      expect(hasEtAlSentinel([])).toBe(false)
    })
  })
})
