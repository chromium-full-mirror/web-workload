#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Step "build": builds the compiled workloads (build.py)."""

from __future__ import annotations

import sys

from cloudbuild import lib


def main(config: lib.BuildConfig | None = None):
  """Runs build.py in src/."""
  cfg: lib.BuildConfig = (
      config if config is not None else lib.BuildConfig.from_env())
  lib.exit_if_skipped(cfg)
  lib.run([sys.executable, 'build.py'], cwd=cfg.src_dir)


if __name__ == '__main__':
  main()
