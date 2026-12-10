#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Step "test": runs Crossbench integration tests with headless Chrome."""

from __future__ import annotations

import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Final

from cloudbuild import lib

CROSSBENCH_DIR: Final[Path] = Path('/tmp/crossbench')
CHROME_KEY_URL: Final[str] = 'https://dl.google.com/linux/linux_signing_key.pub'
CHROME_KEYRING: Final[Path] = Path('/usr/share/keyrings/google-chrome.gpg')
CHROME_LIST: Final[Path] = Path('/etc/apt/sources.list.d/google-chrome.list')
CHROME_BIN: Final[Path] = Path('/usr/bin/google-chrome-stable')
CHROME_REAL: Final[Path] = Path('/usr/bin/google-chrome-stable-real')
CHROME_LINK: Final[Path] = Path('/usr/bin/google-chrome')


def install_chrome():
  """Installs Google Chrome and wraps it with container-safe flags."""
  with urllib.request.urlopen(CHROME_KEY_URL) as resp:
    key_bytes: bytes = resp.read()
  subprocess.run(
      ['gpg', '--dearmor', '-o', str(CHROME_KEYRING)],
      input=key_bytes,
      check=True,
  )
  CHROME_LIST.write_text(
      f'deb [arch=amd64 signed-by={CHROME_KEYRING}] '
      'http://dl.google.com/linux/chrome/deb/ stable main\n',
      encoding='utf-8',
  )
  lib.run(['apt-get', 'update', '-qq'])
  lib.run([
      'apt-get',
      'install',
      '-y',
      '-qq',
      '--no-install-recommends',
      'google-chrome-stable',
  ])

  # Container-safe flags; crossbench passes --headless itself.
  CHROME_BIN.rename(CHROME_REAL)
  CHROME_BIN.write_text(
      '#!/bin/sh\n'
      f'exec {CHROME_REAL} --no-sandbox --disable-dev-shm-usage "$@"\n',
      encoding='utf-8',
  )
  CHROME_BIN.chmod(0o755)
  CHROME_LINK.unlink(missing_ok=True)
  CHROME_LINK.symlink_to(CHROME_BIN)


def install_crossbench(crossbench_rev: str):
  """Clones Crossbench at crossbench_rev and installs its dependencies."""
  lib.run([
      'git',
      'clone',
      '-q',
      'https://chromium.googlesource.com/crossbench',
      CROSSBENCH_DIR,
  ])
  lib.run(['git', '-C', CROSSBENCH_DIR, 'checkout', '-q', crossbench_rev])
  lib.run([
      sys.executable,
      '-m',
      'pip',
      'install',
      '-q',
      '--no-cache-dir',
      '-e',
      CROSSBENCH_DIR,
  ])


def main(config: lib.BuildConfig | None = None):
  """Runs test-deployment.py against the staged preview URL."""
  cfg: lib.BuildConfig = (
      config if config is not None else lib.BuildConfig.from_env())
  lib.exit_if_skipped(cfg)

  install_chrome()
  install_crossbench(cfg.crossbench_rev)
  stage_url: str = (cfg.workspace_dir /
                    'stage_url').read_text(encoding='utf-8').strip()
  lib.run(
      [
          sys.executable,
          './test-deployment.py',
          stage_url,
          '--fast',
          '--browser=chrome',
          '--headless',
          f'--crossbench={CROSSBENCH_DIR / "cb.py"}',
      ],
      cwd=cfg.src_dir,
  )


if __name__ == '__main__':
  main()
