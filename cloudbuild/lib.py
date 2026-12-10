# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Shared helpers for the Cloud Build steps in cloudbuild.yaml.

The step scripts always run from the trusted checkout of official main
(/workspace/trusted), never from the source under test (/workspace/src).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Mapping, NoReturn, Sequence

PROD_SITE: Final[str] = 'chromium-workloads'
OFFICIAL_REPO: Final[str] = 'https://chromium.googlesource.com/web-workload'
HOSTING_API: Final[str] = (
    'https://firebasehosting.googleapis.com/v1beta1/projects/-/sites/')
METADATA_TOKEN_URL: Final[str] = (
    'http://metadata.google.internal/computeMetadata/v1/instance/'
    'service-accounts/default/token')

_REQUIRED_VARS: Final[tuple[str, ...]] = (
    'PROJECT_ID',
    'REPO',
    'BRANCH',
    'SITE',
    'CHANNEL',
    'EXPIRES',
    'CROSSBENCH_REV',
    'PROMOTE_TO_LIVE',
    'DEPLOY_SUBDOMAINS',
    'FORCE',
)


def log(message: str):
  """Prints a step-level log banner."""
  print(f'=== {message}')


def die(message: str) -> NoReturn:
  """Prints an error to stderr and exits with code 1."""
  print(f'ERROR: {message}', file=sys.stderr)
  sys.exit(1)


def run(
    cmd: Sequence[str | Path],
    *,
    cwd: Path | None = None,
    capture_output: bool = False,
) -> subprocess.CompletedProcess[str]:
  """Runs a subprocess with stringified arguments and strict error checking."""
  return subprocess.run(
      [str(arg) for arg in cmd],
      cwd=cwd,
      check=True,
      text=True,
      capture_output=capture_output,
  )


@dataclass(frozen=True)
class BuildConfig:
  """Validated Cloud Build configuration loaded from environment variables."""

  project_id: str
  repo: str
  branch: str
  site: str
  channel: str
  expires: str
  crossbench_rev: str
  promote_to_live: bool
  deploy_subdomains: bool
  force: bool
  ref: str
  trusted_dir: Path
  workspace_dir: Path
  src_dir: Path

  @classmethod
  def from_env(
      cls,
      environ: Mapping[str, str] | None = None,
      *,
      trusted_dir: Path | None = None,
  ) -> BuildConfig:
    """Builds a BuildConfig from environment variables (defaults to os.environ)."""
    env: Mapping[str, str] = os.environ if environ is None else environ
    missing: list[str] = [k for k in _REQUIRED_VARS if not env.get(k)]
    if missing:
      die(f'missing required environment variables: {", ".join(missing)}')

    resolved_trusted: Path = (
        trusted_dir.resolve()
        if trusted_dir is not None else Path(__file__).resolve().parent.parent)
    workspace_dir: Path = resolved_trusted.parent
    return cls(
        project_id=env['PROJECT_ID'],
        repo=env['REPO'],
        branch=env['BRANCH'],
        site=env['SITE'],
        channel=env['CHANNEL'],
        expires=env['EXPIRES'],
        crossbench_rev=env['CROSSBENCH_REV'],
        promote_to_live=env['PROMOTE_TO_LIVE'] == 'true',
        deploy_subdomains=env['DEPLOY_SUBDOMAINS'] == 'true',
        force=env['FORCE'] == 'true',
        ref=env.get('REF', ''),
        trusted_dir=resolved_trusted,
        workspace_dir=workspace_dir,
        src_dir=workspace_dir / 'src',
    )


def is_trusted_source(config: BuildConfig) -> bool:
  """Returns True for main of the official repo without a Gerrit ref on top."""
  return (not config.ref and config.branch == 'main' and
          config.repo == OFFICIAL_REPO)


def is_prod_site(config: BuildConfig) -> bool:
  """Returns True if targeting the production Hosting site."""
  return config.site == PROD_SITE


def check_promotion_allowed(config: BuildConfig):
  """Ensures only trusted sources reach live on the production site."""
  if config.site.startswith(f'{PROD_SITE}-'):
    die('refusing to promote to a subdomain site.')
  if is_prod_site(config) and not is_trusted_source(config):
    die(f'refusing to promote a non-main source to {PROD_SITE}.')


def validate_inputs(config: BuildConfig):
  """Rejects unsafe substitution values before anything is fetched or deployed."""
  if not re.fullmatch(r'[a-z0-9-]+', config.site):
    die('invalid _SITE.')
  if not re.fullmatch(r'[a-z0-9-]+', config.channel):
    die('invalid _CHANNEL.')
  if config.ref and not re.fullmatch(r'refs/changes/[0-9/]+', config.ref):
    die('_REF must look like refs/changes/NN/CL/PS.')
  if config.ref and config.channel == 'autodeploy':
    die('_REF builds need their own channel, e.g. _CHANNEL=ref-<cl>-<ps>.')
  if config.site.startswith(f'{PROD_SITE}-'):
    die('_SITE must not be a subdomain site.')
  if config.channel == 'live':
    die('_CHANNEL must be a preview channel.')
  if (config.promote_to_live and is_prod_site(config) and
      not is_trusted_source(config)):
    die(f'only main of the official repo may be promoted to {PROD_SITE}.')


def exit_if_skipped(config: BuildConfig):
  """Exits 0 if the checkout step marked the build as already up to date."""
  if (config.workspace_dir / 'skip').exists():
    log('Live is up to date, nothing to do.')
    sys.exit(0)


class HostingClient:
  """Minimal Firebase Hosting REST API client using the build SA metadata token."""

  def _auth_headers(self) -> dict[str, str]:
    req = urllib.request.Request(
        METADATA_TOKEN_URL, headers={'Metadata-Flavor': 'Google'})
    with urllib.request.urlopen(req) as resp:
      data: dict[str, Any] = json.loads(resp.read().decode('utf-8'))
    token: str = data['access_token']
    return {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json',
    }

  def _request(
      self,
      path: str,
      *,
      method: str = 'GET',
      body: dict[str, Any] | None = None,
  ) -> dict[str, Any]:
    encoded_body: bytes | None = (
        json.dumps(body).encode('utf-8') if body is not None else None)
    req = urllib.request.Request(
        f'{HOSTING_API}{path}',
        data=encoded_body,
        headers=self._auth_headers(),
        method=method,
    )
    try:
      with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
      detail: str = exc.read().decode('utf-8', errors='replace')
      raise RuntimeError(f'{method} {path}: {exc.code} {detail}') from exc

  def get_channel(self, site: str, channel: str) -> dict[str, Any]:
    """Fetches a Hosting channel resource."""
    return self._request(f'{site}/channels/{channel}')

  def channel_version(self, site: str, channel: str) -> str:
    """Returns the version resource name currently served by a channel."""
    data: dict[str, Any] = self.get_channel(site, channel)
    version: str | None = (data.get('release') or {}).get('version',
                                                          {}).get('name')
    if not version:
      raise RuntimeError(f'{site}:{channel} has no release')
    return version

  def live_message(self, site: str) -> str:
    """Returns the release message on the site's live channel, or ''."""
    data: dict[str, Any] = self.get_channel(site, 'live')
    return (data.get('release') or {}).get('message') or ''

  def promote(self, site: str, channel: str, sha: str,
              staged_version: str) -> str:
    """Releases staged_version to live if channel still points to it."""
    current: str = self.channel_version(site, channel)
    if current != staged_version:
      raise RuntimeError(
          f'Channel {channel} now serves {current}, not the staged and tested '
          f'{staged_version}; refusing to promote.')
    query: str = urllib.parse.urlencode({'versionName': staged_version})
    self._request(
        f'{site}/channels/live/releases?{query}',
        method='POST',
        body={'message': f'autodeploy {sha}'},
    )
    return f'Promoted {staged_version} to live for {sha}'


def set_default_target(rc_path: Path, project_id: str, site: str) -> str:
  """Points the 'default' hosting target in .firebaserc at site only."""
  rc: dict[str, Any] = json.loads(rc_path.read_text(encoding='utf-8'))
  rc['targets'][project_id]['hosting']['default'] = [site]
  rc_path.write_text(json.dumps(rc, indent=2), encoding='utf-8')
  return f'hosting:default -> {site}'


def channel_url(channel_json_path: Path) -> str:
  """Extracts the preview URL from `firebase hosting:channel:deploy --json`."""
  result: dict[str,
               Any] = json.loads(channel_json_path.read_text(encoding='utf-8'))
  if result.get('status') != 'success':
    raise RuntimeError(f'channel deploy failed: {json.dumps(result)}')
  first_site: dict[str, Any] = next(iter(result['result'].values()))
  return str(first_site['url'])
