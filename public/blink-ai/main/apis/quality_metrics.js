// Pure scoring helpers for the blink-ai quality stories. Kept free of DOM and
// Prompt API dependencies so they can be unit tested outside the browser.

export const MULTIPLE_CHOICE_LABELS = Object.freeze(['A', 'B', 'C', 'D']);

export function mean(values) {
  if (!values || values.length === 0) return 0;
  return values.reduce((a, b) => a + b, 0) / values.length;
}

// --- Multiple choice (MMLU / MMMU) ---

// Extracts the chosen letter from a model response. Handles responses
// constrained to a JSON object (`{"letter_answer": "B"}`) as well as free-form
// text such as `B`, `(B)`, `B. Paris` or `The answer is B`. Returns null when
// no choice can be found.
export function parseMultipleChoice(response) {
  if (typeof response !== 'string') return null;
  let text = response.trim();
  try {
    const parsed = JSON.parse(text);
    if (typeof parsed?.letter_answer === 'string') {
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
export function normalizeTranscript(text) {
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

export function wordEditDistance(reference, hypothesis) {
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
export function transcriptErrors(reference, hypothesis) {
  const ref = normalizeTranscript(reference);
  const hyp = normalizeTranscript(hypothesis);
  return { errors: wordEditDistance(ref, hyp), referenceWords: ref.length };
}

export function corpusWordErrorRate(perUtterance) {
  const errors = perUtterance.reduce((a, u) => a + u.errors, 0);
  const words = perUtterance.reduce((a, u) => a + u.referenceWords, 0);
  return words > 0 ? errors / words : 0;
}
