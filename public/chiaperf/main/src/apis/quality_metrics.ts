// Pure scoring helpers for the ChiaPerf quality stories. Kept free of DOM and
// Prompt API dependencies so they can be unit tested outside the browser.

export const MULTIPLE_CHOICE_LABELS = Object.freeze(
  ['A', 'B', 'C', 'D'] as const);

export interface TranscriptErrorCount {
  errors: number;
  referenceWords: number;
}

export function mean(values: readonly number[]): number {
  if (!values || values.length === 0) return 0;
  return values.reduce((a, b) => a + b, 0) / values.length;
}

// --- Multiple choice (MMLU / MMMU) ---

// Extracts the chosen letter from a model response. Handles responses
// constrained to a JSON object (`{"letter_answer": "B"}`) as well as free-form
// text such as `B`, `(B)`, `B. Paris` or `The answer is B`. Returns null when
// no choice can be found.
export function parseMultipleChoice(response: string): string | null {
  if (typeof response !== 'string') return null;
  let text = response.trim();
  try {
    const parsed: unknown = JSON.parse(text);
    if (
      parsed &&
      typeof parsed === 'object' &&
      'letter_answer' in parsed &&
      typeof parsed.letter_answer === 'string'
    ) {
      text = parsed.letter_answer.trim();
    }
  } catch {
    // Not JSON; fall through to free-form parsing.
  }
  const leading = /^\(?([ABCD])(?:[).:\s]|$)/.exec(text);
  if (leading) return leading[1];
  const stated = /answer(?: is)?\s*:?\s*\(?([ABCD])\b/i.exec(text);
  if (stated) return stated[1].toUpperCase();
  return null;
}

// --- LibriSpeech (word error rate) ---

// Lowercases, folds Unicode, drops punctuation (keeping in-word apostrophes)
// and splits hyphenated words, so references and hypotheses are compared on
// words only. This is lighter than Whisper's EnglishTextNormalizer (no number,
// spelling or contraction normalization), so the WER is meant for tracking
// regressions between runs, not for comparing with published results.
export function normalizeTranscript(text: string | null | undefined): string[] {
  return String(text ?? '')
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[\u2018\u2019\u02bc]/g, '\'')
    .replace(/[-\u2010-\u2015]/g, ' ')
    .replace(/[^\p{L}\p{N}'\s]/gu, ' ')
    .replace(/(^|\s)'+|'+(?=\s|$)/g, '$1')
    .split(/\s+/)
    .filter(Boolean);
}

export function wordEditDistance(
  reference: readonly string[],
  hypothesis: readonly string[]
): number {
  let prev = Array.from({ length: hypothesis.length + 1 }, (_, j) => j);
  for (let i = 1; i <= reference.length; i++) {
    const curr = [i];
    for (let j = 1; j <= hypothesis.length; j++) {
      const substitution =
        prev[j - 1] + (reference[i - 1] === hypothesis[j - 1] ? 0 : 1);
      curr.push(Math.min(substitution, prev[j] + 1, curr[j - 1] + 1));
    }
    prev = curr;
  }
  return prev[hypothesis.length];
}

// Returns the edit count and reference length for one utterance so callers
// can compute corpus-level WER as sum(errors) / sum(referenceWords).
export function transcriptErrors(
  reference: string,
  hypothesis: string
): TranscriptErrorCount {
  const ref = normalizeTranscript(reference);
  const hyp = normalizeTranscript(hypothesis);
  return { errors: wordEditDistance(ref, hyp), referenceWords: ref.length };
}

export function corpusWordErrorRate(
  perUtterance: readonly TranscriptErrorCount[]
): number {
  const errors = perUtterance.reduce((a, u) => a + u.errors, 0);
  const words = perUtterance.reduce((a, u) => a + u.referenceWords, 0);
  return words > 0 ? errors / words : 0;
}

// --- QuAC-style token F1 ---
// Modeled on the official scorer's normalize_answer, f1_score and
// leave_one_out_max (https://s3.amazonaws.com/my89public/quac/scorer.py),
// but not identical to it; see quacF1().

// Reduces a free-form model response to a short answer: first line only, with
// common lead-ins and wrapping quotes removed.
export function extractShortAnswer(response: string | null | undefined): string {
  const firstLine = String(response ?? '').trim().split('\n')[0] ?? '';
  return firstLine
    .replace(/^\s*(?:the\s+)?answer\s*(?:is)?\s*:?\s*/i, '')
    .replace(/^["'`*]+|["'`*]+$/g, '')
    .trim();
}

const QUAC_ARTICLES = new Set(['a', 'an', 'the']);
const QUAC_CANNOT_ANSWER = 'cannotanswer';

function normalizeQuacAnswer(text: string | null | undefined): string[] {
  const tokens = String(text ?? '')
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}\s]/gu, ' ')
    .split(/\s+/)
    .filter(token => token && !QUAC_ARTICLES.has(token));
  if (tokens.length === 2 && tokens[0] === 'cannot' && tokens[1] === 'answer') {
    return [QUAC_CANNOT_ANSWER];
  }
  return tokens;
}

function tokenF1(prediction: string, reference: string): number {
  const pred = normalizeQuacAnswer(prediction);
  const ref = normalizeQuacAnswer(reference);
  const predNoAns = pred.length === 1 && pred[0] === QUAC_CANNOT_ANSWER;
  const refNoAns = ref.length === 1 && ref[0] === QUAC_CANNOT_ANSWER;
  if (predNoAns || refNoAns) {
    return predNoAns && refNoAns ? 1 : 0;
  }
  if (pred.length === 0 && ref.length === 0) return 1;
  if (pred.length === 0 || ref.length === 0) return 0;

  const refCounts = new Map<string, number>();
  for (const token of ref) {
    refCounts.set(token, (refCounts.get(token) ?? 0) + 1);
  }
  let common = 0;
  for (const token of pred) {
    const count = refCounts.get(token) ?? 0;
    if (count > 0) {
      common++;
      refCounts.set(token, count - 1);
    }
  }
  return common > 0 ? (2 * common) / (pred.length + ref.length) : 0;
}

// QuAC-style F1: the leave-one-annotator-out max token F1 across reference
// answers. Unlike the official scorer, every turn counts (no min_f1 filter),
// punctuation becomes a space instead of being removed, and the
// CANNOTANSWER majority rule is not applied. Use it to track regressions
// between runs, not to compare with published QuAC F1.
export function quacF1(
  prediction: string,
  answers: readonly string[]
): number {
  if (!answers || answers.length === 0) return 0;
  if (answers.length === 1) return tokenF1(prediction, answers[0]);
  const scores = answers.map(answer => tokenF1(prediction, answer));
  const leaveOneOut = scores.map((_, i) => {
    let best = 0;
    for (let j = 0; j < scores.length; j++) {
      if (j !== i && scores[j] > best) best = scores[j];
    }
    return best;
  });
  return mean(leaveOneOut);
}
