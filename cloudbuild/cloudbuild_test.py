# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Unit tests for the Cloud Build Python pipeline scripts."""

from __future__ import annotations

import io
import itertools
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from cloudbuild import checkout
from cloudbuild import lib
from cloudbuild import promote
from cloudbuild import subdomains


def _make_config(workspace: Path, **overrides: Any) -> lib.BuildConfig:
  defaults: dict[str, Any] = {
      'project_id': 'chromium-workloads',
      'repo': lib.OFFICIAL_REPO,
      'branch': 'main',
      'site': lib.PROD_SITE,
      'channel': 'autodeploy',
      'expires': '2d',
      'crossbench_rev': 'origin/main',
      'promote_to_live': False,
      'deploy_subdomains': False,
      'force': False,
      'ref': '',
      'trusted_dir': workspace / 'trusted',
      'workspace_dir': workspace,
      'src_dir': workspace / 'src',
  }
  defaults.update(overrides)
  return lib.BuildConfig(**defaults)


class BuildConfigTest(unittest.TestCase):

  def test_from_env_parses_values(self):
    with tempfile.TemporaryDirectory() as tmp:
      trusted: Path = Path(tmp) / 'trusted'
      trusted.mkdir()
      env: dict[str, str] = {
          'PROJECT_ID': 'chromium-workloads',
          'REPO': lib.OFFICIAL_REPO,
          'BRANCH': 'main',
          'SITE': 'chromium-workloads',
          'CHANNEL': 'autodeploy',
          'EXPIRES': '2d',
          'CROSSBENCH_REV': 'origin/main',
          'PROMOTE_TO_LIVE': 'true',
          'DEPLOY_SUBDOMAINS': 'false',
          'FORCE': 'false',
          'REF': 'refs/changes/77/8381177/11',
      }
      cfg: lib.BuildConfig = lib.BuildConfig.from_env(env, trusted_dir=trusted)
      self.assertEqual(cfg.project_id, 'chromium-workloads')
      self.assertTrue(cfg.promote_to_live)
      self.assertFalse(cfg.deploy_subdomains)
      self.assertFalse(cfg.force)
      self.assertEqual(cfg.ref, 'refs/changes/77/8381177/11')
      self.assertEqual(cfg.workspace_dir, trusted.parent)
      self.assertEqual(cfg.src_dir, trusted.parent / 'src')

  def test_from_env_rejects_missing_var(self):
    with self.assertRaises(SystemExit) as ctx:
      lib.BuildConfig.from_env({'PROJECT_ID': 'chromium-workloads'})
    self.assertEqual(ctx.exception.code, 1)


class GuardMatrixTest(unittest.TestCase):

  def test_guard_matrix_prevents_unsafe_production_deploys(self):
    with tempfile.TemporaryDirectory() as tmp:
      ws: Path = Path(tmp)
      (ws / 'src').mkdir()
      (ws / 'sha').write_text('abc123\n', encoding='utf-8')
      (ws / 'version').write_text(
          'projects/p/sites/s/versions/v1\n', encoding='utf-8')

      combos: int = 0
      for channel, ref, site, prom, subsd, branch, repo in itertools.product(
          ['autodeploy', 'ref-8381177-11'],
          ['', 'refs/changes/77/8381177/11'],
          [
              'chromium-workloads', 'browserben-rehearsal',
              'chromium-workloads-5'
          ],
          [True, False],
          [True, False],
          ['main', 'other'],
          [lib.OFFICIAL_REPO, 'https://example.com/fork'],
      ):
        combos += 1
        cfg: lib.BuildConfig = _make_config(
            ws,
            channel=channel,
            ref=ref,
            site=site,
            promote_to_live=prom,
            deploy_subdomains=subsd,
            branch=branch,
            repo=repo,
        )
        trusted: bool = (not ref and branch == 'main' and
                         repo == lib.OFFICIAL_REPO)

        # Even if validate_inputs is bypassed, subdomains and promote must
        # independently block unsafe production mutations.
        deployed_subdomains: bool = False
        promoted: bool = False
        with mock.patch.object(lib, 'run') as mock_run:
          try:
            subdomains.main(cfg)
            deployed_subdomains = mock_run.called
          except SystemExit:
            pass

        mock_client = mock.MagicMock(spec=lib.HostingClient)
        try:
          promote.main(cfg, mock_client)
          promoted = mock_client.promote.called
        except SystemExit:
          pass

        if deployed_subdomains:
          self.assertEqual(site, lib.PROD_SITE)
          self.assertTrue(trusted)
        if promoted and site.startswith(lib.PROD_SITE):
          self.assertEqual(site, lib.PROD_SITE)
          self.assertTrue(trusted)

      self.assertEqual(combos, 192)

  def test_validate_inputs_cases(self):
    with tempfile.TemporaryDirectory() as tmp:
      ws: Path = Path(tmp)
      lib.validate_inputs(_make_config(ws))
      lib.validate_inputs(
          _make_config(
              ws,
              ref='refs/changes/77/8381177/11',
              channel='ref-8381177-11',
          ))
      lib.validate_inputs(
          _make_config(
              ws,
              site='browserben-rehearsal',
              ref='refs/changes/77/8381177/11',
              channel='ref-8381177-11',
              promote_to_live=True,
          ))

      invalid_cases: list[dict[str, Any]] = [
          {
              'ref': 'refs/changes/77/8381177/11'
          },  # _REF on autodeploy
          {
              'ref': 'refs/changes/77/8381177/11',
              'channel': 'ref-1',
              'promote_to_live': True
          },  # _REF + promote on prod
          {
              'site': 'x;rm -rf'
          },
          {
              'channel': 'Live'
          },
          {
              'ref': 'refs/heads/main',
              'channel': 'ref-1'
          },
          {
              'channel': 'live'
          },
          {
              'site': 'chromium-workloads-5'
          },
      ]
      for overrides in invalid_cases:
        with self.subTest(overrides=overrides):
          with self.assertRaises(SystemExit) as ctx:
            lib.validate_inputs(_make_config(ws, **overrides))
          self.assertEqual(ctx.exception.code, 1)

  def test_check_promotion_allowed(self):
    with tempfile.TemporaryDirectory() as tmp:
      ws: Path = Path(tmp)
      lib.check_promotion_allowed(_make_config(ws, promote_to_live=True))
      lib.check_promotion_allowed(
          _make_config(
              ws,
              site='browserben-rehearsal',
              ref='refs/changes/77/8381177/11',
              channel='ref-8381177-11',
              promote_to_live=True,
          ))
      for overrides in [
          {
              'site': 'chromium-workloads-5'
          },
          {
              'ref': 'refs/changes/77/8381177/11',
              'channel': 'ref-1'
          },
          {
              'branch': 'other'
          },
          {
              'repo': 'https://example.com/fork'
          },
      ]:
        with self.assertRaises(SystemExit):
          lib.check_promotion_allowed(_make_config(ws, **overrides))


class HostingClientTest(unittest.TestCase):

  def _fake_urlopen(self, channel_version: str) -> Any:

    def _open(req: Any) -> io.BytesIO:
      url: str = req.full_url
      if 'metadata.google.internal' in url:
        return io.BytesIO(json.dumps({'access_token': 'tok'}).encode('utf-8'))
      if url.endswith('/releases?versionName=v1'):
        return io.BytesIO(json.dumps({'name': 'rel1'}).encode('utf-8'))
      return io.BytesIO(
          json.dumps({
              'release': {
                  'version': {
                      'name': channel_version
                  },
                  'message': 'autodeploy abc',
              },
          }).encode('utf-8'))

    return _open

  def test_promote_succeeds_when_channel_unchanged(self):
    client = lib.HostingClient()
    with mock.patch(
        'urllib.request.urlopen', side_effect=self._fake_urlopen('v1')) as m:
      msg: str = client.promote('s', 'autodeploy', 'abc', 'v1')
    self.assertEqual(msg, 'Promoted v1 to live for abc')
    methods: list[str] = [
        call.args[0].get_method() for call in m.call_args_list
    ]
    self.assertIn('POST', methods)

  def test_promote_fails_when_channel_changed(self):
    client = lib.HostingClient()
    with mock.patch(
        'urllib.request.urlopen', side_effect=self._fake_urlopen('v2')) as m:
      with self.assertRaises(RuntimeError) as ctx:
        client.promote('s', 'autodeploy', 'abc', 'v1')
    self.assertIn('refusing to promote', str(ctx.exception))
    methods: list[str] = [
        call.args[0].get_method() for call in m.call_args_list
    ]
    self.assertNotIn('POST', methods)


class PathHelpersTest(unittest.TestCase):

  def test_set_default_target(self):
    with tempfile.TemporaryDirectory() as tmp:
      rc_path: Path = Path(tmp) / '.firebaserc'
      rc_path.write_text(
          json.dumps({
              'targets': {
                  'chromium-workloads': {
                      'hosting': {
                          'default': ['chromium-workloads'],
                          '5': ['chromium-workloads-5'],
                      },
                  },
              },
          }),
          encoding='utf-8',
      )
      out: str = lib.set_default_target(rc_path, 'chromium-workloads',
                                        'browserben-rehearsal')
      self.assertEqual(out, 'hosting:default -> browserben-rehearsal')
      updated: dict[str, Any] = json.loads(rc_path.read_text(encoding='utf-8'))
      self.assertEqual(
          updated['targets']['chromium-workloads']['hosting']['default'],
          ['browserben-rehearsal'],
      )
      self.assertEqual(
          updated['targets']['chromium-workloads']['hosting']['5'],
          ['chromium-workloads-5'],
      )

  def test_channel_url(self):
    with tempfile.TemporaryDirectory() as tmp:
      json_path: Path = Path(tmp) / 'channel.json'
      json_path.write_text(
          json.dumps({
              'status': 'success',
              'result': {
                  'browserben-rehearsal': {
                      'url':
                          'https://browserben-rehearsal--autodeploy-x.web.app',
                  },
              },
          }),
          encoding='utf-8',
      )
      self.assertEqual(
          lib.channel_url(json_path),
          'https://browserben-rehearsal--autodeploy-x.web.app',
      )

      json_path.write_text(
          json.dumps({
              'status': 'error',
              'error': 'boom'
          }), encoding='utf-8')
      with self.assertRaises(RuntimeError):
        lib.channel_url(json_path)


class CheckoutTest(unittest.TestCase):

  def test_checkout_creates_skip_marker_when_live_matches_sha(self):
    with tempfile.TemporaryDirectory() as tmp:
      ws: Path = Path(tmp)
      (ws / 'trusted').mkdir()
      (ws / 'trusted' / 'README.md').write_text('hi\n', encoding='utf-8')
      cfg: lib.BuildConfig = _make_config(ws)
      client = mock.MagicMock(spec=lib.HostingClient)
      client.live_message.return_value = 'autodeploy deadbeef'

      def fake_run(
          cmd: list[str | Path],
          *,
          cwd: Path | None = None,
          capture_output: bool = False,
      ) -> subprocess.CompletedProcess[str]:
        stdout: str = 'deadbeef\n' if 'rev-parse' in cmd else ''
        return subprocess.CompletedProcess([str(c) for c in cmd],
                                           0,
                                           stdout=stdout,
                                           stderr='')

      with mock.patch.object(lib, 'run', side_effect=fake_run) as mock_run:
        checkout.main(cfg, client, install=False)

      self.assertTrue((ws / 'skip').exists())
      self.assertEqual((ws / 'sha').read_text(encoding='utf-8').strip(),
                       'deadbeef')
      cmds: list[list[str]] = [
          [str(c) for c in call.args[0]] for call in mock_run.call_args_list
      ]
      self.assertFalse(any('submodule' in c for c in cmds))

  def test_checkout_updates_submodules_when_sha_differs(self):
    with tempfile.TemporaryDirectory() as tmp:
      ws: Path = Path(tmp)
      (ws / 'trusted').mkdir()
      cfg: lib.BuildConfig = _make_config(ws)
      client = mock.MagicMock(spec=lib.HostingClient)
      client.live_message.return_value = 'autodeploy oldsha'

      def fake_run(
          cmd: list[str | Path],
          *,
          cwd: Path | None = None,
          capture_output: bool = False,
      ) -> subprocess.CompletedProcess[str]:
        stdout: str = 'newsha\n' if 'rev-parse' in cmd else ''
        return subprocess.CompletedProcess([str(c) for c in cmd],
                                           0,
                                           stdout=stdout,
                                           stderr='')

      with mock.patch.object(lib, 'run', side_effect=fake_run) as mock_run:
        checkout.main(cfg, client, install=False)

      self.assertFalse((ws / 'skip').exists())
      cmds: list[list[str]] = [
          [str(c) for c in call.args[0]] for call in mock_run.call_args_list
      ]
      self.assertTrue(any('submodule' in c for c in cmds))


if __name__ == '__main__':
  unittest.main()
