#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Step "stage": deploys src/ to the preview channel and records its version."""

from __future__ import annotations

import subprocess
from pathlib import Path

from cloudbuild import lib


def main(
    config: lib.BuildConfig | None = None,
    client: lib.HostingClient | None = None,
):
  """Deploys to the preview channel and records stage_url and version."""
  cfg: lib.BuildConfig = (
      config if config is not None else lib.BuildConfig.from_env())
  hosting: lib.HostingClient = (
      client if client is not None else lib.HostingClient())
  lib.exit_if_skipped(cfg)

  # Point the 'default' hosting target (main page config in firebase.json) at
  # ${SITE} only. This edits the build's copy of .firebaserc; for the
  # production site it is a no-op.
  print(
      lib.set_default_target(cfg.src_dir / '.firebaserc', cfg.project_id,
                             cfg.site))

  channel_json: Path = cfg.workspace_dir / 'channel.json'
  proc: subprocess.CompletedProcess[str] = lib.run(
      [
          'firebase',
          'hosting:channel:deploy',
          cfg.channel,
          '--only',
          'default',
          '--expires',
          cfg.expires,
          '--project',
          cfg.project_id,
          '--json',
          '--non-interactive',
      ],
      cwd=cfg.src_dir,
      capture_output=True,
  )
  channel_json.write_text(proc.stdout, encoding='utf-8')

  url: str = lib.channel_url(channel_json)
  (cfg.workspace_dir / 'stage_url').write_text(f'{url}\n', encoding='utf-8')
  print(f'Stage URL: {url}')

  # Promote releases exactly this version, so a concurrent deploy to the same
  # channel can never be promoted untested.
  version: str = hosting.channel_version(cfg.site, cfg.channel)
  (cfg.workspace_dir / 'version').write_text(f'{version}\n', encoding='utf-8')
  print(f'Staged version: {version}')


if __name__ == '__main__':
  main()
