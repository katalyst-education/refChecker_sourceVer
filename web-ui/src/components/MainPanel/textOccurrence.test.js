import { describe, it, expect } from 'vitest';
import { findTextOccurrence, findTextOccurrenceAcrossBreaks } from './textOccurrence';

const MISSING = { status: 'missing' };
const AMBIGUOUS = { status: 'ambiguous' };

// Asserts a found result and returns the matched slice of the text.
function matchedSlice(text, quote) {
  const result = findTextOccurrence(text, quote);
  expect(result.status).toBe('found');
  expect(Number.isInteger(result.start)).toBe(true);
  expect(Number.isInteger(result.end)).toBe(true);
  expect(result.end).toBeGreaterThan(result.start);
  return text.slice(result.start, result.end);
}

describe('findTextOccurrence', () => {
  describe('exact matches', () => {
    it('returns start and end for a unique exact match', () => {
      const text = 'x The quick brown fox y';
      expect(findTextOccurrence(text, 'The quick brown fox')).toEqual({
        status: 'found',
        start: 2,
        end: 21,
      });
    });

    it('finds a short unique exact quote', () => {
      const text = 'The quick brown fox';
      expect(findTextOccurrence(text, 'fox')).toEqual({ status: 'found', start: 16, end: 19 });
    });

    it('reports repeated exact occurrences as ambiguous', () => {
      const text = 'The quick brown fox. Later: The quick brown fox.';
      expect(findTextOccurrence(text, 'The quick brown fox')).toEqual(AMBIGUOUS);
    });

    it('reports overlapping exact occurrences as ambiguous', () => {
      expect(findTextOccurrence('---------', '--------')).toEqual(AMBIGUOUS);
      expect(findTextOccurrence('na na na na', 'na na na')).toEqual(AMBIGUOUS);
    });

    it('reports an exact match as ambiguous when a whitespace/case variant exists elsewhere', () => {
      const text = 'Alpha beta gamma delta. Then again: alpha  beta\nGAMMA delta.';
      expect(findTextOccurrence(text, 'Alpha beta gamma delta')).toEqual(AMBIGUOUS);
    });

    it('keeps a unique exact match when no variant exists', () => {
      const text = 'Alpha beta gamma delta. Then: alpha beta gamma epsilon.';
      expect(matchedSlice(text, 'Alpha beta gamma delta')).toBe('Alpha beta gamma delta');
    });
  });

  it('does not count partial words in exact or tolerant matching', () => {
    expect(findTextOccurrence('methodology', 'method')).toEqual(MISSING);
    expect(matchedSlice('Waterproof of concepts. Actual proof of concept.', 'proof of concept')).toBe('proof of concept');
    expect(findTextOccurrence('Waterproof  of Concepts', 'proof of concept')).toEqual(MISSING);
    expect(findTextOccurrence('déméthode', 'méthode')).toEqual(MISSING);
  });

  it('uses nearby context only to disambiguate repeated sentences', () => {
    const sentence = 'A study confirms this [1].';
    const text = 'First paragraph. ' + sentence + ' Other results. Later. ' + sentence + ' Final note.';
    expect(findTextOccurrence(text, sentence, { after: 'Final note.' })).toEqual({
      status: 'found', start: text.lastIndexOf(sentence), end: text.lastIndexOf(sentence) + sentence.length,
    });
    expect(findTextOccurrence(text, sentence, { before: 'Truncated context' })).toEqual(AMBIGUOUS);
    expect(findTextOccurrence(text, sentence, { before: 'First paragraph.', after: 'Final note.' })).toEqual(AMBIGUOUS);
  });

  describe('whitespace and case tolerant matches', () => {
    it('matches across differing whitespace and case with exact bounds', () => {
      const text = 'Intro. The quick\n  brown\tfox jumps over. End.';
      const result = findTextOccurrence(text, 'the QUICK brown fox jumps');
      expect(result).toEqual({
        status: 'found',
        start: text.indexOf('The'),
        end: text.indexOf(' over'),
      });
      expect(text.slice(result.start, result.end)).toBe('The quick\n  brown\tfox jumps');
    });

    it('treats non-breaking spaces as whitespace', () => {
      const text = 'alpha\u00a0beta gamma delta';
      expect(findTextOccurrence(text, 'alpha beta gamma delta')).toEqual({
        status: 'found',
        start: 0,
        end: text.length,
      });
    });

    it('tolerates extra whitespace inside the quote itself', () => {
      const text = 'see: one two three four.';
      expect(matchedSlice(text, '  one   two\nthree four  ')).toBe('one two three four');
    });

    it('reports repeated tolerant occurrences as ambiguous', () => {
      const text = 'The Quick brown fox. And the quick  brown fox.';
      expect(findTextOccurrence(text, 'the quick brown fox')).toEqual(AMBIGUOUS);
    });

    it('reports overlapping tolerant occurrences as ambiguous', () => {
      expect(findTextOccurrence('Na na  na\nna', 'na na na')).toEqual(AMBIGUOUS);
    });

    it('does not use the tolerant fallback below 3 tokens', () => {
      expect(findTextOccurrence('The fox jumps high', 'FOX JUMPS')).toEqual(MISSING);
    });

    it('does not use the tolerant fallback below 8 characters', () => {
      expect(findTextOccurrence('x A B C y', 'a b c')).toEqual(MISSING);
    });

    it('uses the full phrase beyond 16 tokens for a precise end', () => {
      const words = Array.from({ length: 20 }, (_, i) => 'w' + i);
      const body = words.join('\n');
      const text = 'start ' + body + ' end';
      expect(findTextOccurrence(text, words.join(' '))).toEqual({
        status: 'found',
        start: 6,
        end: 6 + body.length,
      });
    });

    it('is missing when the text diverges after the first 16 tokens', () => {
      const words = Array.from({ length: 20 }, (_, i) => 'w' + i);
      const text = 'start ' + words.slice(0, 16).join('\n') + '\nzzz other end';
      expect(findTextOccurrence(text, words.join(' '))).toEqual(MISSING);
    });
  });

  describe('offsets', () => {
    it('returns UTF-16 offsets after astral characters', () => {
      const text = '\uD83D\uDE00\uD83D\uDE00 intro: The quick  brown\nfox jumps';
      const result = findTextOccurrence(text, 'the quick brown fox');
      expect(result).toEqual({
        status: 'found',
        start: text.indexOf('The'),
        end: text.indexOf(' jumps'),
      });
      expect(result.start).toBe(12);
    });

    it('returns UTF-16 offsets for an exact match containing astral characters', () => {
      const text = 'a \uD83D\uDE00 smile \uD83D\uDE00 here';
      const quote = '\uD83D\uDE00 smile \uD83D\uDE00';
      expect(findTextOccurrence(text, quote)).toEqual({
        status: 'found',
        start: 2,
        end: 2 + quote.length,
      });
    });
  });

  describe('ellipsis handling', () => {
    const text = 'The quick brown fox jumps over the lazy dog.';
    const expected = { status: 'found', start: 4, end: 25 };

    it('strips trailing three dots', () => {
      expect(findTextOccurrence(text, 'quick brown fox jumps...')).toEqual(expected);
    });

    it('strips a trailing ellipsis character', () => {
      expect(findTextOccurrence(text, 'quick brown fox jumps\u2026')).toEqual(expected);
    });

    it('strips leading and paired clip markers without changing offsets', () => {
      expect(findTextOccurrence(text, '…quick brown fox jumps')).toEqual(expected);
      expect(findTextOccurrence(text, '…quick brown fox jumps…')).toEqual(expected);
      expect(findTextOccurrence(text, '... quick brown fox jumps …')).toEqual(expected);
    });

    it('keeps literal punctuation before a generated Unicode clip marker', () => {
      const source = 'He wrote e.g. before the citation.';
      expect(matchedSlice(source, '…wrote e.g.…')).toBe('wrote e.g.');
    });

    it('uses the near edges of clipped neighbours to disambiguate', () => {
      const sentence = 'A citation here.';
      const source = 'First lead. A citation here. First tail. Second lead. A citation here. Second tail.';
      const start = source.lastIndexOf(sentence);
      expect(findTextOccurrence(source, sentence, { before: '…Second lead.', after: 'Second tail.…' }))
        .toEqual({ status: 'found', start, end: start + sentence.length });
    });

    it('does not trust neighbours across omitted parts of the citing sentence', () => {
      const source = 'Actual lead. Additional opening A citation here then elaboration. Unrelated lead. A citation here Unrelated tail.';
      expect(findTextOccurrence(source, '…A citation here…', { before: 'Unrelated lead.', after: 'Unrelated tail.' })).toEqual(AMBIGUOUS);
    });

    it('strips spaced and repeated trailing ellipses', () => {
      expect(findTextOccurrence(text, 'quick brown fox jumps ... \u2026 ')).toEqual(expected);
    });

    it('strips the ellipsis before the tolerant fallback', () => {
      expect(findTextOccurrence(text, 'QUICK  brown fox jumps...')).toEqual(expected);
    });

    it('is missing when only an ellipsis remains', () => {
      expect(findTextOccurrence(text, '...')).toEqual(MISSING);
      expect(findTextOccurrence(text, ' \u2026 ')).toEqual(MISSING);
    });
  });

  describe('escaping', () => {
    it('matches regex metacharacters literally in the tolerant search', () => {
      const text = 'Total cost  (A+B)* is $5.00 [approx] ^ok\d now';
      const quote = 'cost (a+b)* is $5.00 [approx] ^ok\d';
      expect(matchedSlice(text, quote)).toBe('cost  (A+B)* is $5.00 [approx] ^ok\d');
    });

    it('does not treat quote characters as regex syntax', () => {
      expect(findTextOccurrence('abc def ghi', 'a.c d.f g.i')).toEqual(MISSING);
      expect(findTextOccurrence('aaa bbb ccc', 'a+ b+ c+')).toEqual(MISSING);
      expect(findTextOccurrence('one two three', '(one|x) two three')).toEqual(MISSING);
    });

    it('does not throw on unbalanced regex syntax', () => {
      expect(findTextOccurrence('some text here', '((( [[[ ***')).toEqual(MISSING);
      expect(matchedSlice('see ((( [[[  *** end', '((( [[[ ***')).toBe('((( [[[  ***');
    });
  });

  describe('missing and invalid input', () => {
    it('is missing when the quote is not in the text', () => {
      expect(findTextOccurrence('The quick brown fox', 'a slow green turtle')).toEqual(MISSING);
    });

    it('is missing for empty or whitespace-only input', () => {
      expect(findTextOccurrence('some text', '')).toEqual(MISSING);
      expect(findTextOccurrence('some text', '   \n ')).toEqual(MISSING);
      expect(findTextOccurrence('', 'some quote here')).toEqual(MISSING);
    });

    it('is missing for non-string input', () => {
      expect(findTextOccurrence(null, 'quote')).toEqual(MISSING);
      expect(findTextOccurrence('text', undefined)).toEqual(MISSING);
      expect(findTextOccurrence(42, 42)).toEqual(MISSING);
    });

    it('is missing when the quote is longer than the text', () => {
      expect(findTextOccurrence('short', 'short but longer quote')).toEqual(MISSING);
    });
  });

  describe('length bound', () => {
    it('accepts a quote of exactly 700 characters', () => {
      const quote = 'x'.repeat(700);
      const text = 'pre ' + quote + ' post';
      expect(findTextOccurrence(text, quote)).toEqual({ status: 'found', start: 4, end: 704 });
    });

    it('reports an overlong quote as missing even when it is present', () => {
      const quote = 'x'.repeat(701);
      const text = 'pre ' + quote + ' post';
      expect(findTextOccurrence(text, quote)).toEqual(MISSING);
    });

    it('reports an overlong multi-token quote as missing instead of matching a prefix', () => {
      const quote = Array.from({ length: 200 }, (_, i) => 'tok' + i).join(' ');
      expect(quote.length).toBeGreaterThan(700);
      const text = 'pre ' + quote + ' post';
      expect(findTextOccurrence(text, quote)).toEqual(MISSING);
    });

    it('applies the bound after stripping the trailing ellipsis', () => {
      const quote = 'x'.repeat(700);
      const text = 'pre ' + quote + ' post';
      expect(findTextOccurrence(text, quote + '...')).toEqual({
        status: 'found',
        start: 4,
        end: 704,
      });
    });
  });

  it('is stateless across repeated calls', () => {
    const text = 'Intro. The quick\n brown fox jumps over.';
    const first = findTextOccurrence(text, 'the quick brown fox');
    const second = findTextOccurrence(text, 'the quick brown fox');
    expect(first.status).toBe('found');
    expect(second).toEqual(first);
    expect(second).not.toBe(first);
  });
});

describe('findTextOccurrenceAcrossBreaks', () => {
  it('bridges a line-break hyphen and maps offsets back to the original text', () => {
    const text = 'Intro. The method was estab- lished in prior work. End.';
    const result = findTextOccurrenceAcrossBreaks(text, 'The method was established in prior work');
    expect(result.status).toBe('found');
    expect(text.slice(result.start, result.end)).toBe('The method was estab- lished in prior work');
  });

  it('keeps real compounds and does not bridge before capitals', () => {
    expect(findTextOccurrenceAcrossBreaks('A Hilbert- Schmidt operator is used here.', 'HilbertSchmidt operator is used').status).toBe('missing');
  });

  it('bridges a clipped quote while preserving a suspended hyphen and UTF-16 offsets', () => {
    const text = '😀 Intro. The pre- and post-test method was estab- lished in prior work. End.';
    const clip = 'pre- and post-test method was estab- lished';
    expect(findTextOccurrenceAcrossBreaks(text, '…pre- and post-test method was established…')).toEqual({
      status: 'found', start: text.indexOf(clip), end: text.indexOf(clip) + clip.length,
    });
  });

  it('prefers the exact match and keeps ambiguity', () => {
    const text = 'We reuse the dataset here. We reuse the dataset here.';
    expect(findTextOccurrenceAcrossBreaks(text, 'We reuse the dataset here')).toEqual({ status: 'ambiguous' });
  });

  it('finds a sentence continuing across a page joined by a line break', () => {
    const text = ['Page one ends with the cited', 'sentence on page two.'].join('\n');
    expect(findTextOccurrenceAcrossBreaks(text, 'the cited sentence on page two').status).toBe('found');
  });
});
