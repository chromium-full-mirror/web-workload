#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Step "promote": releases the staged and tested version to live."""

from __future__ import annotations

from cloudbuild import lib


def main(
    config: lib.BuildConfig | None = None,
    client: lib.HostingClient | None = None,
):
  """Promotes the staged version to the live channel of config.site."""
  cfg: lib.BuildConfig = (
      config if config is not None else lib.BuildConfig.from_env())
  hosting: lib.HostingClient = (
      client if client is not None else lib.HostingClient())
  lib.exit_if_skipped(cfg)

  if not cfg.promote_to_live:
    print(
        f'Promotion skipped; {cfg.channel} stays available for {cfg.expires}.')
    return

  lib.check_promotion_allowed(cfg)
  sha: str = (cfg.workspace_dir / 'sha').read_text(encoding='utf-8').strip()
  staged_version: str = (cfg.workspace_dir /
                         'version').read_text(encoding='utf-8').strip()
  print(hosting.promote(cfg.site, cfg.channel, sha, staged_version))


if __name__ == '__main__':
  main()
