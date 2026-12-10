#!/usr/bin/env python3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Step "subdomains": deploys the chromium-workloads-{0..34} sites."""

from __future__ import annotations

from cloudbuild import lib


def main(config: lib.BuildConfig | None = None):
  """Deploys subdomain Hosting targets when promoting trusted main on prod."""
  cfg: lib.BuildConfig = (
      config if config is not None else lib.BuildConfig.from_env())
  lib.exit_if_skipped(cfg)

  if not cfg.promote_to_live or not cfg.deploy_subdomains:
    print('Subdomain deployment skipped.')
    return
  if not lib.is_prod_site(cfg):
    print(f'Subdomain deployment skipped: _SITE is not {lib.PROD_SITE}.')
    return
  if not lib.is_trusted_source(cfg):
    lib.die('refusing to deploy a non-main source to the subdomain sites.')

  sha: str = (cfg.workspace_dir / 'sha').read_text(encoding='utf-8').strip()
  targets: str = ','.join(f'hosting:{i}' for i in range(35))
  lib.run(
      [
          'firebase',
          'deploy',
          '--project',
          cfg.project_id,
          '--only',
          targets,
          '--message',
          f'autodeploy {sha}',
          '--non-interactive',
      ],
      cwd=cfg.src_dir,
  )


if __name__ == '__main__':
  main()
