#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Step "checkout": validates inputs, fetches source, and checks live state."""

from __future__ import annotations

import shutil

from cloudbuild import lib


def install_tools():
  """Installs git-lfs in the checkout container."""
  lib.run(['apt-get', 'update', '-qq'])
  lib.run([
      'apt-get',
      'install',
      '-y',
      '-qq',
      '--no-install-recommends',
      'git-lfs',
  ])
  lib.run(['git', 'lfs', 'install', '--system'])


def fetch_source(config: lib.BuildConfig):
  """Populates config.src_dir from trusted/ or by cloning _REPO/_BRANCH."""
  if lib.is_trusted_source(config):
    # Deploy exactly the trusted main checkout these scripts run from.
    shutil.copytree(config.trusted_dir, config.src_dir, symlinks=True)
    lib.run(['git', '-C', config.src_dir, 'lfs', 'pull'])
    return

  lib.run([
      'git',
      'clone',
      '-q',
      '--depth',
      '1',
      '--branch',
      config.branch,
      config.repo,
      config.src_dir,
  ])
  if config.ref:
    lib.run([
        'git',
        '-C',
        config.src_dir,
        'fetch',
        '-q',
        '--depth',
        '1',
        'origin',
        config.ref,
    ])
    lib.run(['git', '-C', config.src_dir, 'checkout', '-q', 'FETCH_HEAD'])


def main(
    config: lib.BuildConfig | None = None,
    client: lib.HostingClient | None = None,
    *,
    install: bool = True,
):
  """Runs the checkout step."""
  cfg: lib.BuildConfig = (
      config if config is not None else lib.BuildConfig.from_env())
  hosting: lib.HostingClient = (
      client if client is not None else lib.HostingClient())

  lib.validate_inputs(cfg)
  if install:
    install_tools()
  fetch_source(cfg)

  sha: str = lib.run(
      ['git', '-C', cfg.src_dir, 'rev-parse', 'HEAD'],
      capture_output=True,
  ).stdout.strip()
  (cfg.workspace_dir / 'sha').write_text(f'{sha}\n', encoding='utf-8')

  live: str = hosting.live_message(cfg.site)
  print(f"source={sha} ref='{cfg.ref}' site={cfg.site} live='{live}'")

  if live == f'autodeploy {sha}' and not cfg.force:
    print(f'Up to date: {cfg.site} live already serves {sha}, skipping.')
    (cfg.workspace_dir / 'skip').touch()
    return

  lib.run([
      'git',
      '-C',
      cfg.src_dir,
      'submodule',
      'update',
      '--init',
      '--recursive',
      '--depth',
      '1',
      '--jobs',
      '8',
  ])


if __name__ == '__main__':
  main()
