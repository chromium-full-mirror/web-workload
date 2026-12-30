# ChiaPerf quality datasets

Fixed, seeded subsets used by the `quality_*` stories in
`../main/src/apis/language_model_quality.ts`. Regenerate them with:

```
python3 tools/chiaperf/prepare_quality_datasets.py --num-examples=100 --seed=0
```

The script needs only the Python standard library, `ffmpeg` and `ffprobe`.

| Story                 | Directory                  | Source                  | Split                  | Metric           |
| :-------------------- | :------------------------- | :---------------------- | :--------------------- | :--------------- |
| `quality_mmlu`        | `mmlu/`                    | [cais/mmlu] (`all`)     | test                   | Accuracy, 0-shot |
| `quality_mmmu`        | `mmmu/`                    | [MMMU/MMMU] (30 subj.)  | val, 1-img 4-choice    | Accuracy, 0-shot |
| `quality_librispeech` | `librispeech_test_clean/`  | [LibriSpeech] (OpenSLR) | test-clean             | Corpus WER       |
| `quality_quac`        | `quac/`                    | [QuAC] (`val_v0.2`)     | val (20 dialogues)     | Token F1         |

Notes:

-   MMMU images are re-encoded as JPEG with the longest side capped at
    1024px. Only single-image 4-choice questions are used.
-   LibriSpeech clips are at most 20 seconds long, converted to 16kHz mono
    FLAC. WER compares against the `transcription` field after lowercasing
    and removing punctuation. This is lighter than Whisper's text normalizer,
    so use the WER to track regressions between runs, not to compare with
    published LibriSpeech results.
-   QuAC dialogues have the trailing `CANNOTANSWER` sentinel stripped from
    passages and are evaluated as full multi-turn conversations in a single
    cloned session.

## Licenses

Each dataset directory carries its own `LICENSE` file overriding the
repository's BSD license for that directory:

-   [`mmlu/LICENSE`](mmlu/LICENSE): MIT License.
-   [`mmmu/LICENSE`](mmmu/LICENSE): [Apache 2.0].
-   [`librispeech_test_clean/LICENSE`](librispeech_test_clean/LICENSE):
    [CC BY 4.0].
-   [`quac/LICENSE`](quac/LICENSE): [CC BY-SA 4.0]. The passages are
    excerpts of English Wikipedia articles.

[cais/mmlu]: https://huggingface.co/datasets/cais/mmlu
[MMMU/MMMU]: https://huggingface.co/datasets/MMMU/MMMU
[LibriSpeech]: https://www.openslr.org/12/
[Apache 2.0]: https://www.apache.org/licenses/LICENSE-2.0
[QuAC]: https://quac.ai/
[CC BY 4.0]: https://creativecommons.org/licenses/by/4.0/
[CC BY-SA 4.0]: https://creativecommons.org/licenses/by-sa/4.0/
