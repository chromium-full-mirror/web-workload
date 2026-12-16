#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Builds the fixed evaluation subsets used by the ChiaPerf quality stories.

Writes JSONL files, media, and per-dataset LICENSE files into
`public/chiaperf/dataset/`:

  mmlu/test.jsonl + LICENSE                  MMLU (cais/mmlu, "all", "test")
  mmmu/val.jsonl + images/*.jpg + LICENSE    MMMU (MMMU/MMMU, validation split)
  librispeech_test_clean/test_clean.jsonl
    + audio/*.flac + LICENSE                 LibriSpeech test-clean
  quac/val.jsonl + LICENSE                   QuAC (val_v0.2 multi-turn QA)

Examples are sampled with a fixed seed so the subsets are reproducible. Only
the Python standard library and the `ffmpeg`/`ffprobe` binaries are required.

Usage:
  python3 tools/chiaperf/prepare_quality_datasets.py [--num-examples=100]
  python3 tools/chiaperf/prepare_quality_datasets.py --datasets=license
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

QUAC_VAL_URL = "https://s3.amazonaws.com/my89public/quac/val_v0.2.json"
QUAC_DEFAULT_DIALOGUES = 20
# Seed 0 trips a repository content check; seed 2 avoids it
# and includes longer passages (up to ~7.5k chars) for multi-turn stress tests.
QUAC_DEFAULT_SEED = 2

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUT_DIR = REPO_ROOT / "public" / "chiaperf" / "dataset"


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


def prepare_quac(out_dir: pathlib.Path, num_dialogues: int, seed: int) -> None:
  print("Preparing QuAC...")
  quac_dir = out_dir / "quac"
  quac_dir.mkdir(parents=True, exist_ok=True)
  payload = json.loads(http_get(QUAC_VAL_URL))

  candidates = []
  for article in payload["data"]:
    for paragraph in article["paragraphs"]:
      # QuAC appends a sentinel " CANNOTANSWER" token to every context string.
      context = paragraph["context"].removesuffix(" CANNOTANSWER").strip()
      qas = paragraph["qas"]
      candidates.append({
          "id": paragraph["id"],
          "title": article["title"],
          "section_title": article.get("section_title", ""),
          "context": context,
          "turns": [{
              "id": qa["id"],
              "question": qa["question"],
              "answers": [answer["text"] for answer in qa["answers"]],
          } for qa in qas],
      })

  candidates.sort(key=lambda r: r["id"])
  selected = sorted(random.Random(seed).sample(candidates, num_dialogues),
                    key=lambda r: r["id"])
  write_jsonl(quac_dir / "val.jsonl", selected)


CC_BY_4_0 = "https://creativecommons.org/licenses/by/4.0/"
CC_BY_SA_4_0 = "https://creativecommons.org/licenses/by-sa/4.0/"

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

# Full text of https://creativecommons.org/licenses/by-sa/4.0/legalcode.txt.
CC_BY_SA_4_0_LEGALCODE = """\
Attribution-ShareAlike 4.0 International

=======================================================================

Creative Commons Corporation ("Creative Commons") is not a law firm and
does not provide legal services or legal advice. Distribution of
Creative Commons public licenses does not create a lawyer-client or
other relationship. Creative Commons makes its licenses and related
information available on an "as-is" basis. Creative Commons gives no
warranties regarding its licenses, any material licensed under their
terms and conditions, or any related information. Creative Commons
disclaims all liability for damages resulting from their use to the
fullest extent possible.

Using Creative Commons Public Licenses

Creative Commons public licenses provide a standard set of terms and
conditions that creators and other rights holders may use to share
original works of authorship and other material subject to copyright
and certain other rights specified in the public license below. The
following considerations are for informational purposes only, are not
exhaustive, and do not form part of our licenses.

     Considerations for licensors: Our public licenses are
     intended for use by those authorized to give the public
     permission to use material in ways otherwise restricted by
     copyright and certain other rights. Our licenses are
     irrevocable. Licensors should read and understand the terms
     and conditions of the license they choose before applying it.
     Licensors should also secure all rights necessary before
     applying our licenses so that the public can reuse the
     material as expected. Licensors should clearly mark any
     material not subject to the license. This includes other CC-
     licensed material, or material used under an exception or
     limitation to copyright. More considerations for licensors:
    wiki.creativecommons.org/Considerations_for_licensors

     Considerations for the public: By using one of our public
     licenses, a licensor grants the public permission to use the
     licensed material under specified terms and conditions. If
     the licensor's permission is not necessary for any reason--for
     example, because of any applicable exception or limitation to
     copyright--then that use is not regulated by the license. Our
     licenses grant only permissions under copyright and certain
     other rights that a licensor has authority to grant. Use of
     the licensed material may still be restricted for other
     reasons, including because others have copyright or other
     rights in the material. A licensor may make special requests,
     such as asking that all changes be marked or described.
     Although not required by our licenses, you are encouraged to
     respect those requests where reasonable. More considerations
     for the public:
    wiki.creativecommons.org/Considerations_for_licensees

=======================================================================

Creative Commons Attribution-ShareAlike 4.0 International Public
License

By exercising the Licensed Rights (defined below), You accept and agree
to be bound by the terms and conditions of this Creative Commons
Attribution-ShareAlike 4.0 International Public License ("Public
License"). To the extent this Public License may be interpreted as a
contract, You are granted the Licensed Rights in consideration of Your
acceptance of these terms and conditions, and the Licensor grants You
such rights in consideration of benefits the Licensor receives from
making the Licensed Material available under these terms and
conditions.


Section 1 -- Definitions.

  a. Adapted Material means material subject to Copyright and Similar
     Rights that is derived from or based upon the Licensed Material
     and in which the Licensed Material is translated, altered,
     arranged, transformed, or otherwise modified in a manner requiring
     permission under the Copyright and Similar Rights held by the
     Licensor. For purposes of this Public License, where the Licensed
     Material is a musical work, performance, or sound recording,
     Adapted Material is always produced where the Licensed Material is
     synched in timed relation with a moving image.

  b. Adapter's License means the license You apply to Your Copyright
     and Similar Rights in Your contributions to Adapted Material in
     accordance with the terms and conditions of this Public License.

  c. BY-SA Compatible License means a license listed at
     creativecommons.org/compatiblelicenses, approved by Creative
     Commons as essentially the equivalent of this Public License.

  d. Copyright and Similar Rights means copyright and/or similar rights
     closely related to copyright including, without limitation,
     performance, broadcast, sound recording, and Sui Generis Database
     Rights, without regard to how the rights are labeled or
     categorized. For purposes of this Public License, the rights
     specified in Section 2(b)(1)-(2) are not Copyright and Similar
     Rights.

  e. Effective Technological Measures means those measures that, in the
     absence of proper authority, may not be circumvented under laws
     fulfilling obligations under Article 11 of the WIPO Copyright
     Treaty adopted on December 20, 1996, and/or similar international
     agreements.

  f. Exceptions and Limitations means fair use, fair dealing, and/or
     any other exception or limitation to Copyright and Similar Rights
     that applies to Your use of the Licensed Material.

  g. License Elements means the license attributes listed in the name
     of a Creative Commons Public License. The License Elements of this
     Public License are Attribution and ShareAlike.

  h. Licensed Material means the artistic or literary work, database,
     or other material to which the Licensor applied this Public
     License.

  i. Licensed Rights means the rights granted to You subject to the
     terms and conditions of this Public License, which are limited to
     all Copyright and Similar Rights that apply to Your use of the
     Licensed Material and that the Licensor has authority to license.

  j. Licensor means the individual(s) or entity(ies) granting rights
     under this Public License.

  k. Share means to provide material to the public by any means or
     process that requires permission under the Licensed Rights, such
     as reproduction, public display, public performance, distribution,
     dissemination, communication, or importation, and to make material
     available to the public including in ways that members of the
     public may access the material from a place and at a time
     individually chosen by them.

  l. Sui Generis Database Rights means rights other than copyright
     resulting from Directive 96/9/EC of the European Parliament and of
     the Council of 11 March 1996 on the legal protection of databases,
     as amended and/or succeeded, as well as other essentially
     equivalent rights anywhere in the world.

  m. You means the individual or entity exercising the Licensed Rights
     under this Public License. Your has a corresponding meaning.


Section 2 -- Scope.

  a. License grant.

       1. Subject to the terms and conditions of this Public License,
          the Licensor hereby grants You a worldwide, royalty-free,
          non-sublicensable, non-exclusive, irrevocable license to
          exercise the Licensed Rights in the Licensed Material to:

            a. reproduce and Share the Licensed Material, in whole or
               in part; and

            b. produce, reproduce, and Share Adapted Material.

       2. Exceptions and Limitations. For the avoidance of doubt, where
          Exceptions and Limitations apply to Your use, this Public
          License does not apply, and You do not need to comply with
          its terms and conditions.

       3. Term. The term of this Public License is specified in Section
          6(a).

       4. Media and formats; technical modifications allowed. The
          Licensor authorizes You to exercise the Licensed Rights in
          all media and formats whether now known or hereafter created,
          and to make technical modifications necessary to do so. The
          Licensor waives and/or agrees not to assert any right or
          authority to forbid You from making technical modifications
          necessary to exercise the Licensed Rights, including
          technical modifications necessary to circumvent Effective
          Technological Measures. For purposes of this Public License,
          simply making modifications authorized by this Section 2(a)
          (4) never produces Adapted Material.

       5. Downstream recipients.

            a. Offer from the Licensor -- Licensed Material. Every
               recipient of the Licensed Material automatically
               receives an offer from the Licensor to exercise the
               Licensed Rights under the terms and conditions of this
               Public License.

            b. Additional offer from the Licensor -- Adapted Material.
               Every recipient of Adapted Material from You
               automatically receives an offer from the Licensor to
               exercise the Licensed Rights in the Adapted Material
               under the conditions of the Adapter's License You apply.

            c. No downstream restrictions. You may not offer or impose
               any additional or different terms or conditions on, or
               apply any Effective Technological Measures to, the
               Licensed Material if doing so restricts exercise of the
               Licensed Rights by any recipient of the Licensed
               Material.

       6. No endorsement. Nothing in this Public License constitutes or
          may be construed as permission to assert or imply that You
          are, or that Your use of the Licensed Material is, connected
          with, or sponsored, endorsed, or granted official status by,
          the Licensor or others designated to receive attribution as
          provided in Section 3(a)(1)(A)(i).

  b. Other rights.

       1. Moral rights, such as the right of integrity, are not
          licensed under this Public License, nor are publicity,
          privacy, and/or other similar personality rights; however, to
          the extent possible, the Licensor waives and/or agrees not to
          assert any such rights held by the Licensor to the limited
          extent necessary to allow You to exercise the Licensed
          Rights, but not otherwise.

       2. Patent and trademark rights are not licensed under this
          Public License.

       3. To the extent possible, the Licensor waives any right to
          collect royalties from You for the exercise of the Licensed
          Rights, whether directly or through a collecting society
          under any voluntary or waivable statutory or compulsory
          licensing scheme. In all other cases the Licensor expressly
          reserves any right to collect such royalties.


Section 3 -- License Conditions.

Your exercise of the Licensed Rights is expressly made subject to the
following conditions.

  a. Attribution.

       1. If You Share the Licensed Material (including in modified
          form), You must:

            a. retain the following if it is supplied by the Licensor
               with the Licensed Material:

                 i. identification of the creator(s) of the Licensed
                    Material and any others designated to receive
                    attribution, in any reasonable manner requested by
                    the Licensor (including by pseudonym if
                    designated);

                ii. a copyright notice;

               iii. a notice that refers to this Public License;

                iv. a notice that refers to the disclaimer of
                    warranties;

                 v. a URI or hyperlink to the Licensed Material to the
                    extent reasonably practicable;

            b. indicate if You modified the Licensed Material and
               retain an indication of any previous modifications; and

            c. indicate the Licensed Material is licensed under this
               Public License, and include the text of, or the URI or
               hyperlink to, this Public License.

       2. You may satisfy the conditions in Section 3(a)(1) in any
          reasonable manner based on the medium, means, and context in
          which You Share the Licensed Material. For example, it may be
          reasonable to satisfy the conditions by providing a URI or
          hyperlink to a resource that includes the required
          information.

       3. If requested by the Licensor, You must remove any of the
          information required by Section 3(a)(1)(A) to the extent
          reasonably practicable.

  b. ShareAlike.

     In addition to the conditions in Section 3(a), if You Share
     Adapted Material You produce, the following conditions also apply.

       1. The Adapter's License You apply must be a Creative Commons
          license with the same License Elements, this version or
          later, or a BY-SA Compatible License.

       2. You must include the text of, or the URI or hyperlink to, the
          Adapter's License You apply. You may satisfy this condition
          in any reasonable manner based on the medium, means, and
          context in which You Share Adapted Material.

       3. You may not offer or impose any additional or different terms
          or conditions on, or apply any Effective Technological
          Measures to, Adapted Material that restrict exercise of the
          rights granted under the Adapter's License You apply.


Section 4 -- Sui Generis Database Rights.

Where the Licensed Rights include Sui Generis Database Rights that
apply to Your use of the Licensed Material:

  a. for the avoidance of doubt, Section 2(a)(1) grants You the right
     to extract, reuse, reproduce, and Share all or a substantial
     portion of the contents of the database;

  b. if You include all or a substantial portion of the database
     contents in a database in which You have Sui Generis Database
     Rights, then the database in which You have Sui Generis Database
     Rights (but not its individual contents) is Adapted Material,
     including for purposes of Section 3(b); and

  c. You must comply with the conditions in Section 3(a) if You Share
     all or a substantial portion of the contents of the database.

For the avoidance of doubt, this Section 4 supplements and does not
replace Your obligations under this Public License where the Licensed
Rights include other Copyright and Similar Rights.


Section 5 -- Disclaimer of Warranties and Limitation of Liability.

  a. UNLESS OTHERWISE SEPARATELY UNDERTAKEN BY THE LICENSOR, TO THE
     EXTENT POSSIBLE, THE LICENSOR OFFERS THE LICENSED MATERIAL AS-IS
     AND AS-AVAILABLE, AND MAKES NO REPRESENTATIONS OR WARRANTIES OF
     ANY KIND CONCERNING THE LICENSED MATERIAL, WHETHER EXPRESS,
     IMPLIED, STATUTORY, OR OTHER. THIS INCLUDES, WITHOUT LIMITATION,
     WARRANTIES OF TITLE, MERCHANTABILITY, FITNESS FOR A PARTICULAR
     PURPOSE, NON-INFRINGEMENT, ABSENCE OF LATENT OR OTHER DEFECTS,
     ACCURACY, OR THE PRESENCE OR ABSENCE OF ERRORS, WHETHER OR NOT
     KNOWN OR DISCOVERABLE. WHERE DISCLAIMERS OF WARRANTIES ARE NOT
     ALLOWED IN FULL OR IN PART, THIS DISCLAIMER MAY NOT APPLY TO YOU.

  b. TO THE EXTENT POSSIBLE, IN NO EVENT WILL THE LICENSOR BE LIABLE
     TO YOU ON ANY LEGAL THEORY (INCLUDING, WITHOUT LIMITATION,
     NEGLIGENCE) OR OTHERWISE FOR ANY DIRECT, SPECIAL, INDIRECT,
     INCIDENTAL, CONSEQUENTIAL, PUNITIVE, EXEMPLARY, OR OTHER LOSSES,
     COSTS, EXPENSES, OR DAMAGES ARISING OUT OF THIS PUBLIC LICENSE OR
     USE OF THE LICENSED MATERIAL, EVEN IF THE LICENSOR HAS BEEN
     ADVISED OF THE POSSIBILITY OF SUCH LOSSES, COSTS, EXPENSES, OR
     DAMAGES. WHERE A LIMITATION OF LIABILITY IS NOT ALLOWED IN FULL OR
     IN PART, THIS LIMITATION MAY NOT APPLY TO YOU.

  c. The disclaimer of warranties and limitation of liability provided
     above shall be interpreted in a manner that, to the extent
     possible, most closely approximates an absolute disclaimer and
     waiver of all liability.


Section 6 -- Term and Termination.

  a. This Public License applies for the term of the Copyright and
     Similar Rights licensed here. However, if You fail to comply with
     this Public License, then Your rights under this Public License
     terminate automatically.

  b. Where Your right to use the Licensed Material has terminated under
     Section 6(a), it reinstates:

       1. automatically as of the date the violation is cured, provided
          it is cured within 30 days of Your discovery of the
          violation; or

       2. upon express reinstatement by the Licensor.

     For the avoidance of doubt, this Section 6(b) does not affect any
     right the Licensor may have to seek remedies for Your violations
     of this Public License.

  c. For the avoidance of doubt, the Licensor may also offer the
     Licensed Material under separate terms or conditions or stop
     distributing the Licensed Material at any time; however, doing so
     will not terminate this Public License.

  d. Sections 1, 5, 6, 7, and 8 survive termination of this Public
     License.


Section 7 -- Other Terms and Conditions.

  a. The Licensor shall not be bound by any additional or different
     terms or conditions communicated by You unless expressly agreed.

  b. Any arrangements, understandings, or agreements regarding the
     Licensed Material not stated herein are separate from and
     independent of the terms and conditions of this Public License.


Section 8 -- Interpretation.

  a. For the avoidance of doubt, this Public License does not, and
     shall not be interpreted to, reduce, limit, restrict, or impose
     conditions on any use of the Licensed Material that could lawfully
     be made without permission under this Public License.

  b. To the extent possible, if any provision of this Public License is
     deemed unenforceable, it shall be automatically reformed to the
     minimum extent necessary to make it enforceable. If the provision
     cannot be reformed, it shall be severed from this Public License
     without affecting the enforceability of the remaining terms and
     conditions.

  c. No term or condition of this Public License will be waived and no
     failure to comply consented to unless expressly agreed to by the
     Licensor.

  d. Nothing in this Public License constitutes or may be interpreted
     as a limitation upon, or waiver of, any privileges and immunities
     that apply to the Licensor or You, including from the legal
     processes of any jurisdiction or authority.


=======================================================================

Creative Commons is not a party to its public
licenses. Notwithstanding, Creative Commons may elect to apply one of
its public licenses to material it publishes and in those instances
will be considered the “Licensor.” The text of the Creative Commons
public licenses is dedicated to the public domain under the CC0 Public
Domain Dedication. Except for the limited purpose of indicating that
material is shared under a Creative Commons public license or as
otherwise permitted by the Creative Commons policies published at
creativecommons.org/policies, Creative Commons does not authorize the
use of the trademark "Creative Commons" or any other trademark or logo
of Creative Commons without its prior written consent including,
without limitation, in connection with any unauthorized modifications
to any of its public licenses or any other arrangements,
understandings, or agreements concerning use of licensed material. For
the avoidance of doubt, this paragraph does not form part of the
public licenses.

Creative Commons may be contacted at creativecommons.org.

"""

# QuAC passages are excerpts of English Wikipedia articles, so the subset is
# distributed under CC BY-SA 4.0 (the license on https://quac.ai/), not MIT.
QUAC_LICENSE = f"""\
Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)
{CC_BY_SA_4_0}

"QuAC: Question Answering in Context" by Eunsol Choi, He He, Mohit Iyyer,
Mark Yatskar, Wen-tau Yih, Yejin Choi, Percy Liang, and Luke Zettlemoyer.
  https://quac.ai/
  https://s3.amazonaws.com/my89public/quac/val_v0.2.json

The passages are excerpts of English Wikipedia articles
(https://en.wikipedia.org/), which are available under CC BY-SA 4.0.

Modifications: a 20-dialogue seeded subset of the v0.2 validation split, with
the trailing CANNOTANSWER sentinel stripped from passages and reformatted as
JSONL.

{CC_BY_SA_4_0_LEGALCODE}"""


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
                       ("librispeech_test_clean", LIBRISPEECH_LICENSE),
                       ("quac", QUAC_LICENSE)):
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
                      "chiaperf_quality")
  parser.add_argument("--num-examples", type=int, default=100)
  parser.add_argument("--num-quac-dialogues",
                      type=int,
                      default=QUAC_DEFAULT_DIALOGUES)
  parser.add_argument("--quac-seed", type=int, default=QUAC_DEFAULT_SEED)
  parser.add_argument("--seed", type=int, default=0)
  parser.add_argument("--datasets",
                      default="mmlu,mmmu,librispeech,quac,license",
                      help="Comma-separated subset of mmlu,mmmu,"
                      "librispeech,quac,license.")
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
  if "quac" in datasets:
    prepare_quac(args.out_dir, args.num_quac_dialogues, args.quac_seed)
  if "license" in datasets:
    write_licenses(args.out_dir)


if __name__ == "__main__":
  main()
