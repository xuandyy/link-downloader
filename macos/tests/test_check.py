"""Exercise the public command with disposable stand-ins for external suites."""
import os
from pathlib import Path
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

MAC = Path(__file__).resolve().parents[1]


class CheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # Never discover the real checker tests recursively in a nested run.
        mac = self.root / 'macos'
        (mac / 'tests').mkdir(parents=True)
        (mac / 'scripts').mkdir()
        shutil.copy(MAC / 'check', mac)
        shutil.copy(MAC / 'scripts/runner.py', mac / 'scripts')
        for module, case in (
            ('bootstrap', 'BootstrapTest.test_failed_rebuild_restores_previous_environment'),
            ('bundle_runtime', 'BundleRuntimeTest.test_relocated_merge test_missing_probe test_moved_launch'),
            ('build_app', 'BuildAppTest.test_signed_bundle test_refuse_foreign_outputs '
             'test_rebuild_preserves_last_verified_app'),
            ('check', 'CheckTest.test_failure_and_mixed'),
            ('runner', 'RunnerTests.test_timeout_survives_group_probe_permission_race test_persistent_group_permission_error_is_reported '
             'test_timeout_kills_stubborn_descendant_but_spares_sibling'),
            ('media_tools', 'MediaToolsTest.test_check_does_not_install'),
            ('media_engine',
             'MediaEngineTest.test_eof test_eof_after_hello test_shutdown_without_eof '
             'test_invalid_input_diagnostic_is_private test_incompatible_handshake '
             'test_request_errors_are_correlated '
             'test_ambiguous_shutdown_is_rejected_and_session_survives '
             'test_parse_terminal_before_next_acceptance test_real_request_examples '
             'test_stalled_reader_disconnects'),
            ('anonymous', 'AnonymousTest.test_no_legacy_access'),
            ('media_cli',
             'CLITest.test_bad_directory_preserves_active_download '
             'test_kill_client test_kill_engine test_resident_session '
             'test_cli_reader_stops test_multi_and_release test_single_file '
             'test_no_overwrite test_unsafe_destination test_merge '
             'test_delivered_despite_empty_output_list test_unknown_when_published_path_unreadable '
             'test_invalid_frames_cannot_confirm_shutdown test_ambiguous_optional_shutdown_fields '
             'test_write_timeout_requires_stalled_bytes test_missing_tool '
             'test_control_during_merge test_failed_merge_keeps_streams test_cancel_merge '
             'test_cancel_replaced_part test_cancel_and_retry '
             'test_cancel_preserves_unowned_sidecar test_parallel_same_name '
             'test_cancel_one_of_two test_disconnect_while_merging '
             'test_invalid_request_during_download test_stalled_parse_allows_cancellation '
             'test_cancel_before_shutdown test_restart_invalidates_selection '
             'test_shutdown_during_parse test_replaced_before_delivery '
             'test_occupied_before_delivery test_replaced_merge_input '
             'test_replaced_before_network_retry test_no_unsafe_range_fallback '
             'test_directory_replaced_during_transfer test_changed_prefix_during_transfer'),
            ('media_concurrency', 'ConcurrencyTest.test_mux_output_cannot_be_reopened_for_writing '
                                  'test_cancel_after_real_mux_write '
                                  'test_failed_task_does_not_stop_peer'),
            ('media_storage',
             'StorageTest.test_same_inode_edit_before_confirmation test_validation_only_inherits_read_access '
             'test_cleanup_last_replacement test_replacement_before_cleanup '
             'test_first_publication test_directory_changed_after_commit '
             'test_numbered_path_too_long_before_publication '
             'test_cross_device_failure test_change_after_cleanup_is_unknown '
             'test_transfer_rejects_occupied_target test_unrelated_root '
             'test_interrupted_cleanup_root_reopens'),
            ('media_transfer',
             'TransferTest.test_entity_change test_short_range test_parallel_ranges '
             'test_resume'),
            ('media_selection',
             'SelectionTest.test_dash_audio_then_video test_nested_credentials_and_redirect '
             'test_redirect_does_not_forward_cookies_between_origins test_oldest_selection_expires'),
            ('media_fragments',
             'FragmentTest.test_byte_ranges_share_one_entity test_dash_gaps_are_charged_only_to_the_affected_track '
             'test_remux test_missing_middle test_missing_last '
             'test_hls_gap_uses_segment_duration test_hls_gap_requires_unambiguous_duration '
             'test_hls_gap_does_not_mask_truncated_video '
             'test_retry_fills_gap test_limited test_too_many_missing '
             'test_missing_initialization test_first_after_initialization '
             'test_success_preserves_external_segments '
             'test_cancel_preserves_external_segments'),
            ('media_validation',
             'MediaValidationTest.test_rejects_text_and_empty_file '
             'test_container_and_selected_tracks test_strict_decode_includes_second_audio '
             'test_time_range_requires_each_track_after_accounting_for_gaps '
             'test_cancellation_reaps_blocked_decoder test_input_integrity_and_offset '
             'test_changed_during_validation test_duration_header_cannot_hide_missing_audio '
             'test_short_video_gap_does_not_extend_tail_tolerance test_held_frame_is_not_a_second_missing_segment '
             'test_readable_header_with_truncated_tail'),
            ('media_lifecycle',
             'MediaLifecycleTest.test_shutdown_during_cold_probe test_eof_during_cold_probe '
             'test_client_death_during_cold_probe test_engine_death_during_cold_probe'),
            ('media_lifecycle', 'ToolShutdownTest.test_unverifiable_group_has_a_deadline'),
            ('media_lifecycle', 'InheritedWriterTest.test_delivered_requires_writer_exit'
             ' test_cancel_requires_writer_exit'
             ' test_engine_death_stops_inherited_writer'
             ' test_cancel_does_not_stop_parallel_mux'),
            ('window_protocol', 'WindowProtocolTest.test_resolve_share test_display_choices '
             'test_cover_is_separate test_timeout_frees_parser_and_discards_late_result '
             'test_slow_transfer_reports_rate_and_verification test_resolve_does_not_truncate_authority '
             'test_unspaced_links_in_share_are_not_forwarded test_directory_replaced_before_acceptance'),
            ('media_network', 'NetworkTest.test_redirect test_reject test_tunnel '
             'test_download_snapshot test_fragments test_expired test_changed_selection test_numeric_loopback '
             'test_latest_failure test_proxy_disconnect'),
            ('extra', 'Example.test_new'),
        ):
            cls, method = case.split('.')
            with (self.root / f'macos/tests/test_{module}.py').open('a') as fixture:
                fixture.write(
                    f'import unittest\nclass {cls}(unittest.TestCase):\n' +
                    ''.join(f'    def {name}(self): pass\n' for name in method.split()))
        (self.root / 'pan').mkdir()
        (self.root / 'tools').mkdir()
        (self.root / 'tools/test_kernel.py').write_text(KERNEL)
        shutil.copy(MAC.parent / 'tools/release_check.py', self.root / 'tools')
        bin_dir = self.root / '.venv-macos/bin'
        bin_dir.mkdir(parents=True)
        for name in ('python', 'go', 'node', 'swift'):
            command = bin_dir / name
            command.write_text('#!/usr/bin/env python3\n' + FAKE)
            command.chmod(0o755)

    def environment(self, mode):
        path = str(self.root / ".venv-macos/bin") + os.pathsep + os.environ["PATH"]
        env = dict(os.environ, PATH=path, HTTP_PROXY='bad', https_proxy='bad', All_Proxy='bad',
                   no_proxy='localhost', NO_PROXY='localhost', SCENARIO=mode,
                   REAL_PYTHON=sys.executable, RECORD=str(self.root / 'calls'))
        return env

    def check(self, mode='', *args):
        return subprocess.run(['./macos/check', *args], cwd=self.root, env=self.environment(mode),
                              text=True, capture_output=True, timeout=20)

    def calls(self):
        return (self.root / 'calls').read_text().splitlines()

    def test_quick_check_with_unrelated_macos_package(self):
        external = self.root / 'external'
        (external / 'macos').mkdir(parents=True)
        (external / 'macos/__init__.py').touch()
        env = dict(self.environment(''), PYTHONPATH=str(external))
        result = subprocess.run(['./macos/check'], cwd=self.root, env=env,
                                text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('test_media_tools', result.stdout)

    def test_mac_discovers_new_modules_without_upstream_suites(self):
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Mac 通过 137', result.stdout)
        self.assertIn('test_extra', result.stdout)
        self.assertNotIn('test_consistency', result.stdout)
        self.assertNotIn('Go test', result.stdout)

    def test_mac_failure_skip_and_empty_module_are_visible(self):
        path = self.root / 'macos/tests/test_extra.py'
        for body, status, message in (
                ("self.fail('secret')", 1, "Example.test_new"),
                ("self.skipTest('Windows 文件权限')", 2, "非预期跳过"),
                (None, 2, "无有效测试汇总")):
            with self.subTest(body=body):
                path.write_text("import unittest\nclass Example(unittest.TestCase):\n"
                                f"    def test_new(self): {body}\n" if body else "")
                result = self.check('', 'mac')
                self.assertEqual(result.returncode, status, result.stdout)
                self.assertIn(message, result.stdout)
                self.assertIn('Mac test_runner', result.stdout)
                self.assertNotIn('secret', result.stdout + result.stderr)

    def test_mac_import_error_is_not_a_behavior_failure(self):
        (self.root / 'macos/tests/test_extra.py').write_text("raise ImportError('secret')\n")
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('ImportError', result.stdout)
        self.assertNotIn('secret', result.stdout + result.stderr)

    def test_missing_media_protocol_suite(self):
        (self.root / "macos/tests/test_media_engine.py").unlink()
        result = self.check("", "mac")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("test_media_engine", result.stdout)

    def test_missing_mac_module_or_critical_method(self):
        path = self.root / 'macos/tests/test_runner.py'
        path.rename(path.with_suffix('.disabled'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('test_runner', result.stdout)
        path.write_text('import unittest\nclass RunnerTests(unittest.TestCase):\n    def test_other(self): pass\n')
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('test_timeout_kills_stubborn_descendant_but_spares_sibling', result.stdout)

    def test_isolation_and_single_core(self):
        result = self.check('', 'full')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([line for line in self.calls() if 'core_offline' in line],
                         ['-B tools/test_core_offline.py -v'])
        self.assertFalse(any('--cases' in line for line in self.calls()))

    def test_suite_and_total_elapsed_time(self):
        result = self.check('fail')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertRegex(result.stdout, r'test_kernel 耗时 [0-9]+[.][0-9]+ 秒')
        self.assertRegex(result.stdout, r'Mac test_media_tools 耗时 [0-9]+[.][0-9]+ 秒')
        self.assertRegex(result.stdout, r'总耗时 [0-9]+[.][0-9]+ 秒')

    def test_swift_suite_runs_once_and_reports_failure(self):
        result = self.check('swift-fail', 'mac')
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertEqual(sum(line.startswith('swift test ') for line in self.calls()), 1)
        self.assertIn('Swift', result.stdout)
        self.assertNotIn('secret', result.stdout)

    def test_swift_missing_evidence(self):
        self.assertEqual(self.check('swift-empty', 'mac').returncode, 2)

    def test_swift_requires_complete_summary_and_critical_class(self):
        for mode in ('swift-other-class', 'swift-truncated', 'swift-count', 'swift-omit'):
            with self.subTest(mode=mode):
                result = self.check(mode, 'mac')
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertIn('Swift', result.stdout)

    def test_missing_live_window_regressions(self):
        result = self.check('swift-without-window', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        for name in ('window_protocol', 'media_network'):
            module = self.root / ('macos/tests/test_' + name + '.py')
            module.rename(module.with_suffix('.disabled'))
            result = self.check('', 'mac')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('test_' + name, result.stdout)
            module.with_suffix('.disabled').rename(module)

    def test_missing_notification_evidence(self):
        result = self.check('swift-without-notifications', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('Swift 构建失败或缺少关键用例成功证据', result.stdout)

    def test_missing_app_evidence(self):
        path = self.root / 'macos/tests/test_build_app.py'
        case = 'test_rebuild_preserves_last_verified_app'
        path.write_text(path.read_text().replace(case, 'test_other'))
        result = self.check('swift-without-app', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('Swift 构建失败或缺少关键用例成功证据', result.stdout)
        self.assertIn('BuildAppTest.' + case, result.stdout)

    def test_missing_bundle_evidence(self):
        path = self.root / 'macos/tests/test_bundle_runtime.py'
        path.write_text(path.read_text().replace('test_relocated_merge', 'test_other')
                        .replace('test_moved_launch', 'test_other_launch'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('BundleRuntimeTest.test_relocated_merge', result.stdout)
        self.assertIn('BundleRuntimeTest.test_moved_launch', result.stdout)

    def test_missing_publication_regression(self):
        path = self.root / 'macos/tests/test_media_storage.py'
        if path.exists():
            path.write_text(path.read_text().replace('test_first_publication', 'test_other'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('StorageTest.test_first_publication', result.stdout)

    def test_missing_delivery_evidence(self):
        path = self.root / 'macos/tests/test_media_cli.py'
        path.write_text(path.read_text().replace('test_single_file', 'test_other'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('CLITest.test_single_file', result.stdout)

    def test_missing_delivery_and_gap_regressions(self):
        missing = (
            ('cli', 'CLITest.test_delivered_despite_empty_output_list'),
            ('storage', 'StorageTest.test_numbered_path_too_long_before_publication'),
            ('fragments', 'FragmentTest.test_hls_gap_uses_segment_duration'),
            ('fragments', 'FragmentTest.test_hls_gap_does_not_mask_truncated_video'),
            ('validation', 'MediaValidationTest.test_short_video_gap_does_not_extend_tail_tolerance'),
        )
        for module, case in missing:
            path = self.root / f'macos/tests/test_media_{module}.py'
            name = case.split('.')[1]
            path.write_text(path.read_text().replace(name, name + '_renamed'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        for _, case in missing:
            self.assertIn(case, result.stdout)

    def test_missing_resident_session_evidence(self):
        path = self.root / 'macos/tests/test_media_cli.py'
        path.write_text(path.read_text().replace('test_resident_session', 'test_other'))
        result = self.check('', 'mac')
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn('CLITest.test_resident_session', result.stdout)

    def test_coverage(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Mac 通过 1', result.stdout)
        self.assertIn('Mac test_media_tools', result.stdout)
        self.assertTrue(any('audit_281' in line for line in self.calls()))
        self.assertFalse(any('app_update' in line for line in self.calls()))
        result = self.check('', 'full')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn('Mac 通过 137', result.stdout)
        for name in ('bootstrap', 'check', 'media_engine', 'media_tools', 'runner', 'anonymous', 'media_cli',
                     'media_storage', 'media_transfer', 'media_selection', 'media_fragments', 'media_concurrency',
                     'media_validation', 'media_lifecycle', 'media_network', 'window_protocol', 'extra'):
            self.assertEqual(result.stdout.count('== Mac test_' + name + ' =='), 1)
        self.assertTrue(any('app_update' in line for line in self.calls()))
        tags = runpy.run_path(str(self.root / 'tools/release_check.py'))['TAGS']
        for verb in ('vet', 'test'):
            args, = [line for line in self.calls() if line.startswith(verb + ' ')]
            flags = args.split()
            self.assertEqual(flags[1:1 + len(tags)], tags)
            self.assertEqual(flags.count('-tags'), 1)
            self.assertIn('-mod=readonly', args)
            self.assertIn('./...', args)

    def test_failure_and_mixed(self):
        for mode, code in [('fail', 1), ('mixed', 2)]:
            result = self.check(mode)
            self.assertEqual(result.returncode, code, result.stdout)
            self.assertIn('Example.test_failure', result.stdout)
            self.assertNotIn('secret', result.stdout + result.stderr)
            self.assertIn('audit_281', result.stdout)
            if mode == 'mixed':
                self.assertIn('环境', result.stdout)
                self.assertIn('行为', result.stdout)

    def test_missing_success_or_unexpected_skip(self):
        for mode in ('omit', 'skip', 'truncated'):
            result = self.check(mode, 'full')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('Go test', result.stdout)
            if mode == 'skip':
                self.assertIn('test_kernel 非预期跳过', result.stdout)

    def test_mixed_within_one_suite(self):
        for mode in ('suite-mixed', 'go-mixed'):
            result = self.check(mode, 'full')
            self.assertEqual(result.returncode, 2, result.stdout)
            self.assertIn('行为失败', result.stdout)
            self.assertIn('环境', result.stdout)
            if mode == 'go-mixed':
                self.assertIn('Go test TestA', result.stdout)
                self.assertNotIn('private-case', result.stdout)
            if mode == 'suite-mixed':
                self.assertIn('通过 0，失败 2', result.stdout)

    def test_timeout_continues(self):
        (self.root / 'tools/test_kernel.py').write_text("import time; time.sleep(4)\n")
        env = dict(self.environment(''), MAC_CHECK_TIMEOUT='2')
        result = subprocess.run(['./macos/check'], cwd=self.root, env=env, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 2)
        self.assertIn('test_kernel 超时', result.stdout)
        self.assertIn('命令超时 1', result.stdout)
        self.assertIn('audit_281', result.stdout)

    def test_broken_node_is_an_environment_error(self):
        result = self.check('node', 'full')
        self.assertEqual(result.returncode, 2)
        self.assertIn('PATH 中的 node', result.stdout)
        self.assertIn('test_core_offline', result.stdout)
        self.assertIn('Go test', result.stdout)

    def test_outer_interrupt_waits_for_nested_process(self):
        (self.root / 'macos/tests/test_extra.py').write_text("""
import os, sys, unittest
from macos.scripts.runner import run

class Nested(unittest.TestCase):
    def test_worker(self):
        code = ("import os, signal, time, pathlib; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "pathlib.Path('ready').write_text(str(os.getpid())); time.sleep(6)")
        run([sys.executable, '-c', code], cwd='.', env=os.environ, timeout=10)
""")
        with subprocess.Popen(['./macos/check', 'mac'], cwd=self.root, env=self.environment(''),
                              stdout=subprocess.DEVNULL) as proc:
            try:
                deadline = time.monotonic() + 8
                ready = self.root / 'ready'
                while not ready.exists() or not ready.read_text():
                    self.assertIsNone(proc.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                pid = int(ready.read_text())
                proc.send_signal(signal.SIGINT)
                self.assertEqual(proc.wait(timeout=5), 130)
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid, 0)
            finally:
                if proc.poll() is None:
                    proc.terminate()

    def test_interrupt(self):
        self.assertEqual(self.check('interrupt').returncode, 130)


# A real unittest process supplies the format, counts, stack traces and exit code.
KERNEL = """
import os, unittest

class Example(unittest.TestCase):
    def test_failure(self):
        mode = os.environ['SCENARIO']
        if mode == 'skip':
            self.skipTest('没有 node')
        if mode == 'suite-mixed':
            for n in (1, 2):
                with self.subTest(n=n):
                    self.fail('secret')
        if mode in ('fail', 'mixed'):
            self.fail('secret')

    def test_import(self):
        if os.environ['SCENARIO'] == 'suite-mixed':
            raise ImportError('secret')

unittest.main()
"""


FAKE = r"""
import os, sys
with open(os.environ['RECORD'], 'a') as f:
    print(*(['swift'] if '--package-path' in sys.argv else []), *sys.argv[1:], file=f)
assert {k:v for k,v in os.environ.items() if k.lower().endswith('_proxy')} == {'NO_PROXY':'*', 'no_proxy':'*'}
if sys.argv[1:3] == ['-B', '-m'] and sys.argv[3] == 'unittest':
    os.execv(os.environ['REAL_PYTHON'], [os.environ['REAL_PYTHON'], *sys.argv[1:]])
mode = os.environ['SCENARIO']
if mode == 'node' and sys.argv[1:] == ['--version']:
    sys.exit(1)
if '--package-path' in sys.argv:
    if 'build' in sys.argv:
        sys.exit()
    if mode == 'swift-empty':
        sys.exit()
    if mode == 'swift-fail':
        print("Test Case '-[MediaClientTests.MediaClientTests testRealHandshake]' failed (0.082 seconds).")
        print("secret")
        sys.exit(1)
    names = ['testRealHandshake', 'testFragmentAndMultipleLines', 'testKilledEngineAndExplicitRestart',
             'testColdLaunchCanFinishAfterOrdinaryCommandDeadline',
             'testInvalidShutdownIsRejectedAndSessionContinues', 'testFrameLimitAlsoAppliesToTerminatedLines',
             'testMissingToolDetails', 'testIncompleteDelivery']
    if mode == 'swift-omit':
        names.pop()
    print("Test Suite 'All tests' started at 2026-01-01 01:02:03.000.")
    for name in names:
        cls = 'Other' if mode == 'swift-other-class' else 'MediaClientTests'
        print(f"Test Case '-[MediaClientTests.{cls} {name}]' started.")
        print(f"Test Case '-[MediaClientTests.{cls} {name}]' passed (0.082 seconds).")
    window = [] if mode == 'swift-without-window' else [
        'LiveSessionTests.WindowIntegrationTests testRealSelectionAndPublication',
        'LiveSessionTests.WindowIntegrationTests testAudioAfterMetadataChange',
        'LiveSessionTests.WindowIntegrationTests testTamperedOrReplacedDelivery',
        'LiveSessionTests.WindowIntegrationTests testBothFormatsStayBound',
        'LiveSessionTests.WindowIntegrationTests testCancelWhilePeerDelivers',
        'LiveSessionTests.WindowIntegrationTests testCancelFirstOfTwoActiveTransfers',
        'LiveSessionTests.WindowIntegrationTests testCancelSecondOfTwoActiveTransfers',
        'LiveSessionTests.WindowIntegrationTests testDisconnectPreservesOnlyConfirmedOutcomes',
        'LiveSessionTests.WindowIntegrationTests testGapIsVisibleOnlyOnAffectedFile',
        'LiveSessionTests.WindowIntegrationTests testChangeDirectoryAndCopyWithoutReplacing',
        'LiveSessionTests.WindowSessionTests testRetryRequiresExplicitChoiceForReplacedDirectory',
        'LiveSessionTests.WindowSessionTests testReplacedBeforeReceiptIsNotAdopted',
        'LiveSessionTests.WindowSessionTests testReparseOldCardsReusesCompleteReplacement',
        'LiveSessionTests.WindowSessionTests testSecondBatchTapPreservesFirstPendingResults',
        'LiveWindowTests.WindowTests testQuitAllowsGoingBackAndWaitsForShutdown',
        'LiveWindowTests.BundleLaunchTests testMissingRuntimeNeverUsesWorkingDirectory',
        'LiveWindowTests.BundleLaunchTests testMovedBundleRequiresItsOwnToolsAndModules',
        'LiveSessionTests.WindowSessionTests testNotificationsFollowSubmittedTasksThroughDisconnect',
        'LiveWindowTests.NotificationTests testDeniedPermissionDoesNotRepeat',
        'LiveWindowTests.NotificationTests testOnlyBackgroundResultsUseAnonymousNotifications',
        'LiveWindowTests.NotificationTests testNotificationOpensOnlyMatchingTask',
    ]
    if mode == 'swift-without-notifications':
        window.remove('LiveWindowTests.NotificationTests testOnlyBackgroundResultsUseAnonymousNotifications')
    if mode == 'swift-without-app':
        window.remove('LiveWindowTests.BundleLaunchTests testMissingRuntimeNeverUsesWorkingDirectory')
    for name in window:
        print(f"Test Case '-[{name}]' started.")
        print(f"Test Case '-[{name}]' passed (0.082 seconds).")
    if mode != 'swift-truncated':
        count = len(names) + len(window) + (mode == 'swift-count')
        print("Test Suite 'All tests' passed at 2026-01-01 01:02:04.000.")
        print(f"    Executed {count} tests, with 0 failures (0 unexpected) in 1.000 (1.000) seconds")
    sys.exit()
if sys.argv[1] in ('vet', 'test'):
    if mode == 'go-mixed' and sys.argv[1] == 'test':
        print('--- FAIL: TestA/private-case (0s)\nFAIL pandl/b [build failed]')
        sys.exit(1)
    assert os.environ['GOPROXY'] == 'off'
    print('ok\tpandl/internal/example\t0.1s')
    sys.exit()
if 'pip' in sys.argv and mode == 'mixed':
    sys.exit(1)
if 'tools/test_kernel.py' in sys.argv:
    if mode == 'interrupt':
        import signal
        os.kill(os.getppid(), signal.SIGINT)
    if mode != 'truncated':
        os.execv(os.environ['REAL_PYTHON'], [os.environ['REAL_PYTHON'], *sys.argv[1:]])
if mode != 'omit' or 'tools/test_core_offline.py' not in sys.argv:
    for name in os.environ.get('VD_REQUIRED', '').split():
        print('VD-OK', name)
if mode != 'truncated':
    print('Ran 100 tests in 0.1s\n\nOK')
"""
