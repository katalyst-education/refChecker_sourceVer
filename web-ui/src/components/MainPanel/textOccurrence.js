// Locates a citation in viewer text; offsets are UTF-16, with an exclusive end.
// A unique sentence wins even if its independently truncated context is absent.
// For repeats, context is evidence only when it touches one candidate and no other.

const MAX_QUOTE_CHARS = 700;
const MIN_TOLERANT_CHARS = 8;
const MIN_TOLERANT_TOKENS = 3;
// Slack for trailing ellipsis markers before the length bound is applied.
const CLEAN_SLACK_CHARS = 32;

const TRAILING_ELLIPSIS = /[.…\s]+$/;

function missing() {
  return { status: 'missing' };
}

function ambiguous() {
  return { status: 'ambiguous' };
}

function found(start, end) {
  return { status: 'found', start, end };
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

// Returns the cleaned quote, or '' when it is unusable (empty or overlong).
function cleanQuote(rawQuote) {
  const trimmed = rawQuote.trim();
  // Bound the input before running the ellipsis regex on it.
  if (trimmed.length > MAX_QUOTE_CHARS + CLEAN_SLACK_CHARS) return '';
  const cleaned = /(?:\.{3}|…)$/.test(trimmed) ? trimmed.replace(TRAILING_ELLIPSIS, '') : trimmed;
  if (cleaned.length > MAX_QUOTE_CHARS) return '';
  return cleaned;
}

const WORD_START = /^[\p{L}\p{M}\p{N}]/u;
const WORD_END = /[\p{L}\p{M}\p{N}]$/u;
const CONTEXT_WINDOW = 400;

function normalizedContext(value) {
  return value.trim().replace(/\s+/gu, ' ').toLowerCase();
}

// PDF line breaks split words as "estab- lished"; only bridge a hyphen followed
// by whitespace and a lowercase letter, so compounds like "Hilbert-Schmidt" stay.
const LINE_BREAK_HYPHEN = /(?<=\p{L})-\s+(?=\p{Ll})/gu;
let joinedCache = { text: null, joined: null, origin: null };

function withoutLineBreakHyphens(text) {
  if (joinedCache.text === text) return joinedCache;
  let joined = '';
  let origin = null;
  let last = 0;
  for (const match of text.matchAll(LINE_BREAK_HYPHEN)) {
    origin ??= [];
    for (let k = last; k < match.index; k += 1) origin.push(k);
    joined += text.slice(last, match.index);
    last = match.index + match[0].length;
  }
  if (origin) {
    for (let k = last; k <= text.length; k += 1) origin.push(k);
    joined += text.slice(last);
  }
  joinedCache = { text, joined: origin ? joined : null, origin };
  return joinedCache;
}

// Like findTextOccurrence, but a quote missing from the raw text may still match
// once line-break hyphens are bridged. Offsets refer to the original text.
export function findTextOccurrenceAcrossBreaks(text, rawQuote, context) {
  const exact = findTextOccurrence(text, rawQuote, context);
  if (exact.status !== 'missing' || typeof text !== 'string') return exact;
  const { joined, origin } = withoutLineBreakHyphens(text);
  if (!joined) return exact;
  const bridged = findTextOccurrence(joined, rawQuote, context);
  if (bridged.status !== 'found') return bridged;
  return found(origin[bridged.start], origin[bridged.end - 1] + 1);
}

export function findTextOccurrence(text, rawQuote, context) {
  if (typeof text !== 'string' || typeof rawQuote !== 'string' || !text) return missing();
  const quote = cleanQuote(rawQuote);
  if (!quote) return missing();

  const tokens = quote.split(/\s+/);
  const tolerant = quote.length >= MIN_TOLERANT_CHARS && tokens.length >= MIN_TOLERANT_TOKENS;
  // Rule out absent terminal tokens before scanning many shared prefixes.
  if (tolerant && quote.length >= 128 && !new RegExp(escapeRegExp(tokens.at(-1)), 'i').test(text)) return missing();
  const regex = tolerant ? new RegExp(tokens.map(escapeRegExp).join('\\s+'), 'gi') : null;
  const wordStart = WORD_START.test(quote);
  const wordEnd = WORD_END.test(quote);
  const normalizeSnippet = (value) => normalizedContext(typeof value === 'string' ? value.slice(0, CONTEXT_WINDOW) : '');
  const before = normalizeSnippet(context?.before);
  const after = normalizeSnippet(context?.after);

  let first = null;
  let supported = null;
  let count = 0;
  for (let cursor = 0; cursor < text.length;) {
    if (regex) regex.lastIndex = cursor;
    const match = regex?.exec(text);
    const start = regex ? (match?.index ?? -1) : text.indexOf(quote, cursor);
    if (start === -1) break;
    const end = start + (match?.[0].length ?? quote.length);
    cursor = start + 1; // count overlapping occurrences too
    if (wordStart && WORD_END.test(text.slice(Math.max(0, start - 2), start))) continue;
    if (wordEnd && WORD_START.test(text.slice(end, end + 2))) continue;
    const candidate = found(start, end);
    first ??= candidate;
    count += 1;
    if (count > 1 && !before && !after) return ambiguous();
    const beforeMatches = before && normalizedContext(text.slice(Math.max(0, start - CONTEXT_WINDOW), start)).endsWith(before);
    const afterMatches = after && normalizedContext(text.slice(end, end + CONTEXT_WINDOW)).startsWith(after);
    if (beforeMatches || afterMatches) {
      if (supported) return ambiguous();
      supported = candidate;
    }
  }
  if (count < 2) return first ?? missing();
  return supported ?? ambiguous();
}
