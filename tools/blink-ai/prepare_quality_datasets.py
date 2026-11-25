#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Builds the fixed evaluation subsets used by the blink-ai quality stories.

Writes JSONL files, media, and per-dataset LICENSE files into
`public/blink-ai/dataset/`:

  mmlu/test.jsonl + LICENSE                  MMLU (cais/mmlu, "all", "test")
  mmmu/val.jsonl + images/*.jpg + LICENSE    MMMU (MMMU/MMMU, validation split)
  librispeech_test_clean/test_clean.jsonl
    + audio/*.flac + LICENSE                 LibriSpeech test-clean

Examples are sampled with a fixed seed so the subsets are reproducible. Only
the Python standard library and the `ffmpeg`/`ffprobe` binaries are required.

Usage:
  python3 tools/blink-ai/prepare_quality_datasets.py [--num-examples=100]
  python3 tools/blink-ai/prepare_quality_datasets.py --datasets=license
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import random
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

SPLITS_API = "https://datasets-server.huggingface.co/splits"
ROWS_API = "https://datasets-server.huggingface.co/rows"
ROWS_API_DELAY_SEC = 1.0

MMLU_REPO = "cais/mmlu"
MMLU_TOTAL_ROWS = 14042

MMMU_REPO = "MMMU/MMMU"

LIBRISPEECH_REPO = "openslr/librispeech_asr"
LIBRISPEECH_TOTAL_ROWS = 2620
AUDIO_SAMPLE_RATE = 16000
# Keep clips short enough for the on-device audio encoder.
AUDIO_MAX_SECONDS = 20

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = REPO_ROOT / "public" / "blink-ai" / "dataset"


def http_get(url: str, retries: int = 10,
             headers: dict[str, str] | None = None) -> bytes:
  request = urllib.request.Request(url, headers=headers or {})
  for attempt in range(retries):
    try:
      with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()
    except Exception as e:  # noqa: BLE001
      if attempt == retries - 1:
        raise
      wait = min(60, 2**attempt)
      print(f"  retrying in {wait}s after error: {e}", file=sys.stderr)
      time.sleep(wait)
  raise AssertionError("unreachable")


def fetch_row(dataset: str, config: str, split: str, index: int) -> dict:
  # The datasets-server rows API is rate limited; pace requests.
  time.sleep(ROWS_API_DELAY_SEC)
  query = urllib.parse.urlencode({
      "dataset": dataset,
      "config": config,
      "split": split,
      "offset": index,
      "length": 1,
  })
  payload = json.loads(http_get(f"{ROWS_API}?{query}"))
  rows = payload["rows"]
  assert len(rows) == 1 and rows[0]["row_idx"] == index, payload
  return rows[0]["row"]


def read_jsonl(path: pathlib.Path) -> list[dict]:
  return [
      json.loads(line)
      for line in path.read_text(encoding="utf-8").splitlines()
      if line.strip()
  ]


def write_jsonl(path: pathlib.Path, records: list[dict]) -> None:
  with path.open("w", encoding="utf-8") as f:
    for record in records:
      f.write(json.dumps(record, ensure_ascii=False) + "\n")
  print(f"Wrote {len(records)} examples to {path}")


def run_ffmpeg(*args: str) -> None:
  subprocess.run(
      ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
      check=True)


def audio_duration_sec(path: pathlib.Path) -> float:
  output = subprocess.run(
      ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
       "default=noprint_wrappers=1:nokey=1", str(path)],
      check=True, capture_output=True, text=True).stdout
  return float(output.strip())


def prepare_mmlu(out_dir: pathlib.Path, num: int, seed: int) -> None:
  print("Preparing MMLU...")
  mmlu_dir = out_dir / "mmlu"
  mmlu_dir.mkdir(parents=True, exist_ok=True)
  indices = sorted(random.Random(seed).sample(range(MMLU_TOTAL_ROWS), num))
  records = []
  for index in indices:
    row = fetch_row(MMLU_REPO, "all", "test", index)
    assert len(row["choices"]) == 4, row
    records.append({
        "id": f"mmlu_test_{index}",
        "subject": row["subject"],
        "question": row["question"],
        "choices": row["choices"],
        "answer": "ABCD"[row["answer"]],
    })
  write_jsonl(mmlu_dir / "test.jsonl", records)


def prepare_mmmu(out_dir: pathlib.Path, num: int, seed: int) -> None:
  print("Preparing MMMU...")
  mmmu_dir = out_dir / "mmmu"
  image_dir = mmmu_dir / "images"
  image_dir.mkdir(parents=True, exist_ok=True)

  splits_query = urllib.parse.urlencode({"dataset": MMMU_REPO})
  splits_payload = json.loads(http_get(f"{SPLITS_API}?{splits_query}"))
  configs = sorted({
      s["config"] for s in splits_payload["splits"]
      if s["split"] == "validation"
  })

  candidates = []
  for config in configs:
    time.sleep(ROWS_API_DELAY_SEC)
    query = urllib.parse.urlencode({
        "dataset": MMMU_REPO,
        "config": config,
        "split": "validation",
        "offset": 0,
        "length": 100,
    })
    payload = json.loads(http_get(f"{ROWS_API}?{query}"))
    assert len(payload["rows"]) == payload["num_rows_total"], (
        f"{config}: fetched {len(payload['rows'])} of "
        f"{payload['num_rows_total']} rows"
    )
    for item in payload["rows"]:
      row = item["row"]
      if row.get("question_type") != "multiple-choice":
        continue
      if row.get("image_1") is None:
        continue
      if any(row.get(f"image_{k}") is not None for k in range(2, 8)):
        continue
      if row.get("answer") not in ("A", "B", "C", "D"):
        continue
      try:
        choices = ast.literal_eval(row["options"])
      except (SyntaxError, ValueError):
        continue
      if (not isinstance(choices, list) or len(choices) != 4
          or any(not isinstance(c, str) or "<image" in c for c in choices)):
        continue
      candidates.append({
          "id": row["id"],
          "subject": config,
          "question": row["question"],
          "choices": choices,
          "answer": row["answer"],
          "image_src": row["image_1"]["src"],
      })

  candidates.sort(key=lambda c: c["id"])
  print(f"  found {len(candidates)} single-image 4-choice candidates across "
        f"{len(configs)} subjects")
  selected = sorted(random.Random(seed).sample(candidates, num),
                    key=lambda c: c["id"])

  records = []
  for c in selected:
    img_name = f"{c['id']}.jpg"
    img_path = image_dir / img_name
    if not img_path.exists():
      raw_path = img_path.with_suffix(".raw")
      try:
        raw_path.write_bytes(http_get(c["image_src"]))
        # Re-encode to a baseline JPEG capped at 1024px on the longest side.
        run_ffmpeg("-i", str(raw_path), "-vf",
                   "scale='min(1024,iw)':'min(1024,ih)':"
                   "force_original_aspect_ratio=decrease",
                   "-q:v", "3", str(img_path))
      finally:
        raw_path.unlink(missing_ok=True)
    records.append({
        "id": c["id"],
        "subject": c["subject"],
        "question": c["question"],
        "choices": c["choices"],
        "image": f"mmmu/images/{img_name}",
        "answer": c["answer"],
    })
  write_jsonl(mmmu_dir / "val.jsonl", records)


def prepare_librispeech(out_dir: pathlib.Path, num: int, seed: int,
                        cache_dir: pathlib.Path) -> None:
  print("Preparing LibriSpeech test-clean...")
  audio_dir = out_dir / "librispeech_test_clean" / "audio"
  audio_dir.mkdir(parents=True, exist_ok=True)
  download_dir = cache_dir / "librispeech_test_clean"
  download_dir.mkdir(parents=True, exist_ok=True)

  # Walk a seeded permutation of the split and keep the first `num` clips
  # that fit the length limit, so the selection is deterministic.
  order = random.Random(seed).sample(range(LIBRISPEECH_TOTAL_ROWS),
                                     LIBRISPEECH_TOTAL_ROWS)
  records = []
  for index in order:
    if len(records) == num:
      break
    row = fetch_row(LIBRISPEECH_REPO, "clean", "test", index)
    raw_path = download_dir / f"{row['id']}.flac"
    if not raw_path.exists():
      raw_path.write_bytes(http_get(row["audio"][0]["src"]))
    duration = audio_duration_sec(raw_path)
    if duration > AUDIO_MAX_SECONDS:
      continue
    flac_name = f"{row['id']}.flac"
    run_ffmpeg("-i", str(raw_path), "-ac", "1", "-ar", str(AUDIO_SAMPLE_RATE),
               str(audio_dir / flac_name))
    records.append({
        "id": f"librispeech_test_clean_{row['id']}",
        "audio": f"librispeech_test_clean/audio/{flac_name}",
        "transcription": row["text"],
        "duration_sec": round(duration, 2),
    })
  records.sort(key=lambda r: r["id"])
  write_jsonl(out_dir / "librispeech_test_clean" / "test_clean.jsonl", records)


CC_BY_4_0 = "https://creativecommons.org/licenses/by/4.0/"

MMLU_LICENSE = """\
"Measuring Massive Multitask Language Understanding" by Dan Hendrycks,
Collin Burns, Steven Basart, Andy Zou, Mantas Mazeika, Dawn Song, and Jacob
Steinhardt.
  https://huggingface.co/datasets/cais/mmlu
  https://github.com/hendrycks/test

Modifications: a 100-example seeded subset of the "all" test split,
reformatted as JSONL.

MIT License

Copyright (c) 2020 Dan Hendrycks

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

LIBRISPEECH_LICENSE = f"""\
Creative Commons Attribution 4.0 International (CC BY 4.0)
{CC_BY_4_0}

"Librispeech: An ASR Corpus Based on Public Domain Audio Books" by Vassil
Panayotov, Guoguo Chen, Daniel Povey, and Sanjeev Khudanpur.
  https://www.openslr.org/12/
  https://huggingface.co/datasets/openslr/librispeech_asr

Modifications: a 100-clip seeded subset of the test-clean split (each clip at
most 20 seconds long), with audio converted to 16kHz mono FLAC and metadata
reformatted as JSONL.
"""


MMMU_LICENSE = """\
"MMMU: A Massive Multi-discipline Multimodal Understanding and Reasoning
Benchmark for Expert AGI" by Xiang Yue, Yuansheng Ni, Kai Zhang, Tianyu Zheng,
Ruoqi Liu, Ge Zhang, Samuel Stevens, Dongfu Jiang, Weiming Ren, Yuxuan Sun,
Cong Wei, Botao Yu, Ruibin Yuan, Renliang Sun, Ming Yin, Boyuan Zheng, Zhenzhu
Yang, Yibo Liu, Wenhao Huang, Huan Sun, Yu Su, and Wenhu Chen.
  https://huggingface.co/datasets/MMMU/MMMU
  https://mmmu-benchmark.github.io/

Modifications: a 100-example seeded subset of single-image 4-choice questions
sampled from the validation split of all 30 subjects, reformatted as JSONL,
with images re-encoded as JPEG with the longest side capped at 1024px.

Apache License
                           Version 2.0, January 2004
                        https://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS
"""


def write_licenses(out_dir: pathlib.Path) -> None:
  for subdir, text in (("mmlu", MMLU_LICENSE), ("mmmu", MMMU_LICENSE),
                       ("librispeech_test_clean", LIBRISPEECH_LICENSE)):
    target_dir = out_dir / subdir
    target_dir.mkdir(parents=True, exist_ok=True)
    license_path = target_dir / "LICENSE"
    license_path.write_text(text, encoding="utf-8")
    print(f"Wrote {license_path}")


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--out-dir", type=pathlib.Path, default=DEFAULT_OUT_DIR)
  parser.add_argument("--cache-dir", type=pathlib.Path,
                      default=pathlib.Path.home() / ".cache" /
                      "blink_ai_quality")
  parser.add_argument("--num-examples", type=int, default=100)
  parser.add_argument("--seed", type=int, default=0)
  parser.add_argument("--datasets",
                      default="mmlu,mmmu,librispeech,license",
                      help="Comma-separated subset of mmlu,mmmu,"
                      "librispeech,license.")
  args = parser.parse_args()
  datasets = set(args.datasets.split(","))
  if datasets & {"mmmu", "librispeech"} and not (
      shutil.which("ffmpeg") and shutil.which("ffprobe")):
    parser.error("ffmpeg and ffprobe are required")

  args.out_dir.mkdir(parents=True, exist_ok=True)
  if "mmlu" in datasets:
    prepare_mmlu(args.out_dir, args.num_examples, args.seed)
  if "mmmu" in datasets:
    prepare_mmmu(args.out_dir, args.num_examples, args.seed)
  if "librispeech" in datasets:
    prepare_librispeech(args.out_dir, args.num_examples, args.seed,
                        args.cache_dir)
  if "license" in datasets:
    write_licenses(args.out_dir)


if __name__ == "__main__":
  main()
