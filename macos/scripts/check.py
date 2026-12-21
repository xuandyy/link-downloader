#!/usr/bin/env python3
"""Run the Mac regression suites, reporting only safe, structured diagnostics."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / ".venv-macos/bin/python"
sys.path.insert(0, str(ROOT / "macos/scripts"))
from runner import run

sys.path.insert(0, str(ROOT / "tools"))
from release_check import REQUIRED, TAGS

CORE = [*REQUIRED["core_offline"],
        "FragFixTest.test_lost_network_is_not_missing",
        "FragFixTest.test_header_segment_is_not_repeated",
        "PhoneOfflineTest.test_network_never_comes_back_then_retry",
        "PhoneOfflineTest.test_header_segment_is_not_repeated",
        "SeparateHlsAudioTest.test_merge", "YouTubeLoginTest.test_v8_head"]
# Independent of discovery: missing modules or renamed safety cases must fail.
MAC_REQUIRED = {
    "test_mac_browser": (
        "MacBrowserTest.test_clear_profiles_preserves_redirected_or_unowned_data",
        "MacBrowserTest.test_logout_requires_confirmed_removal",
        "MacBrowserTest.test_browser_discovery_prefers_chrome_over_edge_and_brave",
        "MacBrowserTest.test_process_matching_isolates_exact_profile_dir",
        "MacBrowserTest.test_process_matching_handles_spaces_and_unicode_paths",
        "MacBrowserTest.test_open_plain_uses_isolated_profile_without_debugging_port",
        "MacBrowserTest.test_headless_cdp_reads_cookies_and_closes_browser",
        "MacBrowserTest.test_read_cookies_refuses_while_interactive_browser_running",
        "MacBrowserTest.test_delete_site_cookies_uses_cdp_and_spares_other_sites",
        "MacBrowserTest.test_clear_profiles_rejects_unsafe_path_and_clears_browser_dir",
        "MacBrowserTest.test_sigterm_to_mac_auth_browser_read_kills_headless_chrome_and_removes_port_file",
        "MacBrowserTest.test_browser_logout_without_browser_cleans_all_used_profiles_and_reports_busy",
    ),
    "test_mac_auth": (
        "MacAuthTest.test_bili_web_qr_fetches_fingerprint_saves_refresh_token_and_filters_domains",
        "MacAuthTest.test_bili_tv_qr_signs_requests_preserves_buvid_and_returns_cookies",
        "MacAuthTest.test_bili_qr_rejects_untrusted_payload_url",
        "MacAuthTest.test_bili_refresh_rotates_cookies_and_token_in_memory",
        "MacAuthTest.test_bili_refresh_distinguishes_offline_from_expired",
        "MacAuthTest.test_bili_refresh_treats_rate_limit_and_server_errors_as_offline",
        "MacAuthTest.test_bili_refresh_returns_rotated_credentials_when_post_refresh_nav_is_offline",
        "MacAuthTest.test_bili_logout_calls_exit_endpoint_in_memory",
        "MacAuthTest.test_cli_browser_read_normalizes_and_deduplicates_cookies",
    ),
    "test_media_access": (
        "AccessTest.test_only_bilibili_stream_expiry_and_signature_may_rotate",
        "AccessTest.test_bilibili_refresh_uses_only_verified_cdn_routes",
        "AccessTest.test_player_candidates_do_not_copy_member_urls_to_new_hosts",
        "AccessTest.test_bilibili_expiry_during_transfer_requires_confirmation",
        "AccessTest.test_revocation_during_request_preparation",
        "AccessTest.test_short_lived_cookie_is_not_a_login",
        "TrafficTest.test_member_and_anonymous_downloads",
        "TrafficTest.test_echoed_grant_cannot_leave_its_origin_or_reach_the_window",
        "TrafficTest.test_revoked_attachment_does_not_follow_or_return_late_bytes",
    ),
    "test_media_subtitles": (
        "SubtitleTest.test_last_track_verification_cannot_mask_a_changed_earlier_file",
        "SubtitleTest.test_opt_in_real_files_and_name_conflicts",
        "SubtitleTest.test_bilibili_current_episode_cc_deferred_until_opt_in",
        "SubtitleTest.test_bilibili_cc_timeout_keeps_ai_and_same_name_file",
        "SubtitleTest.test_bilibili_cc_cancel_before_late_second_track",
        "SubtitleTest.test_bilibili_and_inline_crash_after_first_srt",
        "SubtitleTest.test_inlined_and_decoded_login_echo_never_reaches_publication",
        "SubtitleTest.test_failed_subtitle_does_not_echo_a_private_language_tag",
        "SubtitleTest.test_receipt_loss_inspects_each_file_without_republishing",
        "SubtitleTest.test_first_receipt_rechecked_before_reporting_second",
        "SubtitleTest.test_shutdown_during_second_save_drains_then_confirms_history",
        "SubtitleTest.test_paused_choice_survives_restart",
        "SubtitleTest.test_cancel_waits_for_blocked_second_track",
    ),
    "test_site_shares": (
        "SiteShareTests.test_anonymous_and_scoped_share_links",
        "SiteShareTests.test_missing_note_does_not_imply_expired_login",
        "SiteShareTests.test_short_link_landing_page_advice",
        "SiteShareTests.test_xiaohongshu_initial_refresh_allows_cdn_rotation_and_rejects_tampering",
        "SiteShareTests.test_douyin_and_x_initial_refresh_rotation_and_tampering",
    ),
    "test_build_app": (
        "BuildAppTest.test_signed_bundle", "BuildAppTest.test_refuse_foreign_outputs",
        "BuildAppTest.test_rebuild_preserves_last_verified_app",
    ),
    "test_bundle_runtime": (
        "BundleRuntimeTest.test_relocated_merge", "BundleRuntimeTest.test_missing_probe",
        "BundleRuntimeTest.test_moved_launch",
    ),
    "test_window_protocol": (
        "WindowProtocolTest.test_resolve_share", "WindowProtocolTest.test_display_choices",
        "WindowProtocolTest.test_cover_is_separate",
        "WindowProtocolTest.test_timeout_frees_parser_and_discards_late_result",
        "WindowProtocolTest.test_slow_transfer_reports_rate_and_verification",
        "WindowProtocolTest.test_resolve_does_not_truncate_authority",
        "WindowProtocolTest.test_unspaced_links_in_share_are_not_forwarded",
        "WindowProtocolTest.test_directory_replaced_before_acceptance",
    ),
    "test_media_network": (
        "NetworkTest.test_redirect", "NetworkTest.test_reject", "NetworkTest.test_tunnel",
        "NetworkTest.test_changed_selection", "NetworkTest.test_numeric_loopback",
        "NetworkTest.test_latest_failure", "NetworkTest.test_proxy_disconnect",
        "NetworkTest.test_redirected_download_keeps_the_first_complete_response",
        "NetworkTest.test_download_snapshot", "NetworkTest.test_fragments", "NetworkTest.test_expired",
    ),
    "test_media_cli": (
        "CLITest.test_bad_directory_preserves_active_download",
        "CLITest.test_kill_client",
        "CLITest.test_kill_engine",
        "CLITest.test_resident_session",
        "CLITest.test_cli_reader_stops",
        "CLITest.test_stalled_engine_input",
        "CLITest.test_shutdown_eof_without_exit",
        "CLITest.test_multi_and_release",
        "CLITest.test_single_file",
        "CLITest.test_no_overwrite",
        "CLITest.test_delivered_despite_empty_output_list",
        "CLITest.test_unknown_when_published_path_unreadable",
        "CLITest.test_unsafe_destination",
        "CLITest.test_merge",
        "CLITest.test_invalid_frames_cannot_confirm_shutdown",
        "CLITest.test_missing_tool",
        "CLITest.test_control_during_merge",
        "CLITest.test_failed_merge_keeps_streams",
        "CLITest.test_cancel_merge",
        "CLITest.test_cancel_replaced_part",
        "CLITest.test_cancel_and_retry",
        "CLITest.test_cancel_preserves_unowned_sidecar",
        "CLITest.test_parallel_same_name",
        "CLITest.test_cancel_one_of_two",
        "CLITest.test_disconnect_while_merging",
        "CLITest.test_invalid_request_during_download",
        "CLITest.test_ambiguous_optional_shutdown_fields",
        "CLITest.test_stalled_parse_allows_cancellation",
        "CLITest.test_cancel_before_shutdown",
        "CLITest.test_restart_invalidates_selection",
        "CLITest.test_shutdown_during_parse",
        "CLITest.test_replaced_before_delivery",
        "CLITest.test_occupied_before_delivery",
        "CLITest.test_replaced_merge_input",
        "CLITest.test_replaced_before_network_retry",
        "CLITest.test_no_unsafe_range_fallback",
        "CLITest.test_directory_replaced_during_transfer",
        "CLITest.test_changed_prefix_during_transfer",
    ),
    "test_media_concurrency": (
        "ConcurrencyTest.test_mux_output_cannot_be_reopened_for_writing",
        "ConcurrencyTest.test_cancel_after_real_mux_write",
        "ConcurrencyTest.test_failed_task_does_not_stop_peer",
    ),
    "test_media_library": (
        "LibraryTest.test_bilibili_episode_identity_without_subtitle_download",
        "LibraryTest.test_legacy_bilibili_record_without_episode_proof_keeps_task",
        "LibraryTest.test_member_resume_rechecks_grant_and_retains_checkpoint_after_denial",
        "LibraryTest.test_member_resume_pins_grant_and_work_without_persisting_signed_links",
        "LibraryTest.test_preferences_across_sessions",
        "LibraryTest.test_invalid_library_never_reset",
        "LibraryTest.test_swapped_library_and_full_disk_abort",
        "LibraryTest.test_job_is_durable_and_operation_is_unique",
        "LibraryTest.test_only_first_page_loaded_and_no_raw_share_data",
        "LibraryTest.test_exclusive_rename_crash_window",
        "LibraryTest.test_pause_active_and_queued_then_cancel",
        "LibraryTest.test_intent_failure_prevents_publication",
        "LibraryTest.test_retry_needs_source_consent_and_new_folder",
        "LibraryTest.test_clear_history_is_durable_and_does_not_delete_files",
        "LibraryTest.test_shutdown_requires_persistent_confirmation_and_allows_retry",
        "LibraryTest.test_direct_resume_requests_only_missing_bytes",
        "LibraryTest.test_changed_entity_preserves_previous_material_until_consent",
        "LibraryTest.test_shutdown_during_validation_rechecks_whole_input",
        "LibraryTest.test_merge_exit_reuses_two_verified_inputs",
        "LibraryTest.test_hls_pause_requires_fresh_confirmation_and_recounts_gaps",
        "LibraryTest.test_shutdown_deadline_uses_three_second_boundary",
    ),
    "test_media_checkpoint": (
        "CheckpointTest.test_second_pause_uses_a_new_verified_checkpoint",
        "CheckpointTest.test_resume_refuses_changed_server_or_local_evidence",
        "CheckpointTest.test_sparse_file_requires_actual_disjoint_receipts",
    ),
    "test_media_workspace": (
        "WorkspaceTest.test_rejected_retry_keeps_the_only_copy_and_unrecognized_files",
        "WorkspaceTest.test_rejected_retry_does_not_discard_new_progress_or_replacements",
        "WorkspaceTest.test_swap_during_copy_keeps_foreign_file",
        "WorkspaceTest.test_work_directory_symlink_cannot_redirect_cleanup",
        "WorkspaceTest.test_sync_failure_or_swap_cannot_make_a_manifest",
    ),
    "test_media_storage": (
        "StorageTest.test_same_inode_edit_before_confirmation",
        "StorageTest.test_validation_only_inherits_read_access",
        "StorageTest.test_cleanup_last_replacement",
        "StorageTest.test_replacement_before_cleanup",
        "StorageTest.test_first_publication",
        "StorageTest.test_numbered_path_too_long_before_publication",
        "StorageTest.test_directory_changed_after_commit",
        "StorageTest.test_cross_device_failure",
        "StorageTest.test_change_after_cleanup_is_unknown",
        "StorageTest.test_transfer_rejects_occupied_target",
        "StorageTest.test_unrelated_root",
        "StorageTest.test_interrupted_cleanup_root_reopens",
    ),
    "test_media_transfer": (
        "TransferTest.test_entity_change",
        "TransferTest.test_short_range",
        "TransferTest.test_parallel_ranges",
        "TransferTest.test_resume",
    ),
    "test_media_selection": (
        "SelectionTest.test_dash_audio_then_video",
        "SelectionTest.test_oldest_selection_expires",
        "SelectionTest.test_nested_credentials_and_redirect",
        "SelectionTest.test_redirect_does_not_forward_cookies_between_origins",
    ),
    "test_media_fragments": (
        "FragmentTest.test_byte_ranges_share_one_entity",
        "FragmentTest.test_dash_gaps_are_charged_only_to_the_affected_track",
        "FragmentTest.test_remux",
        "FragmentTest.test_missing_middle",
        "FragmentTest.test_hls_gap_uses_segment_duration",
        "FragmentTest.test_hls_gap_does_not_mask_truncated_video",
        "FragmentTest.test_hls_gap_requires_unambiguous_duration",
        "FragmentTest.test_missing_last",
        "FragmentTest.test_retry_fills_gap",
        "FragmentTest.test_limited",
        "FragmentTest.test_too_many_missing",
        "FragmentTest.test_missing_initialization",
        "FragmentTest.test_first_after_initialization",
        "FragmentTest.test_success_preserves_external_segments",
        "FragmentTest.test_cancel_preserves_external_segments",
    ),
    "test_media_validation": (
        "MediaValidationTest.test_rejects_text_and_empty_file",
        "MediaValidationTest.test_container_and_selected_tracks",
        "MediaValidationTest.test_strict_decode_includes_second_audio",
        "MediaValidationTest.test_time_range_requires_each_track_after_accounting_for_gaps",
        "MediaValidationTest.test_cancellation_reaps_blocked_decoder",
        "MediaValidationTest.test_input_integrity_and_offset",
        "MediaValidationTest.test_changed_during_validation",
        "MediaValidationTest.test_duration_header_cannot_hide_missing_audio",
        "MediaValidationTest.test_short_video_gap_does_not_extend_tail_tolerance",
        "MediaValidationTest.test_held_frame_is_not_a_second_missing_segment",
        "MediaValidationTest.test_readable_header_with_truncated_tail",
    ),
    "test_media_lifecycle": (
        "InheritedWriterTest.test_delivered_requires_writer_exit",
        "InheritedWriterTest.test_cancel_requires_writer_exit",
        "InheritedWriterTest.test_engine_death_stops_inherited_writer",
        "InheritedWriterTest.test_cancel_does_not_stop_parallel_mux",
        "ToolShutdownTest.test_unverifiable_group_has_a_deadline",
        "MediaLifecycleTest.test_shutdown_during_cold_probe",
        "MediaLifecycleTest.test_eof_during_cold_probe",
        "MediaLifecycleTest.test_client_death_during_cold_probe",
        "MediaLifecycleTest.test_engine_death_during_cold_probe",
    ),
    "test_anonymous": ("AnonymousTest.test_no_legacy_access",),
    "test_media_engine": (
        "MediaEngineTest.test_eof",
        "MediaEngineTest.test_eof_after_hello",
        "MediaEngineTest.test_shutdown_without_eof",
        "MediaEngineTest.test_invalid_input_diagnostic_is_private",
        "MediaEngineTest.test_incompatible_handshake",
        "MediaEngineTest.test_request_errors_are_correlated",
        "MediaEngineTest.test_ambiguous_shutdown_is_rejected_and_session_survives",
        "MediaEngineTest.test_real_request_examples",
        "MediaEngineTest.test_parse_terminal_before_next_acceptance",
        "MediaEngineTest.test_stalled_reader_disconnects",
        "ParseTimeoutTest.test_parse_timeout_discards_late_item",
    ),
    "test_bootstrap": ("BootstrapTest.test_failed_rebuild_restores_previous_environment",),
    "test_check": ("CheckTest.test_failure_and_mixed",),
    "test_media_tools": ("MediaToolsTest.test_check_does_not_install",),
    "test_runner": (
        "RunnerTests.test_timeout_survives_group_probe_permission_race",
        "RunnerTests.test_persistent_group_permission_error_is_reported",
        "RunnerTests.test_timeout_kills_stubborn_descendant_but_spares_sibling",
    ),
}
SWIFT_REQUIRED = {
    f"MediaClientTests.MediaClientTests {name}" for name in (
        "testRealHandshake", "testFragmentAndMultipleLines", "testKilledEngineAndExplicitRestart",
        "testColdLaunchCanFinishAfterOrdinaryCommandDeadline",
        "testAckRequiresActualExit", "testConcurrentTraffic",
        "testInvalidShutdownIsRejectedAndSessionContinues", "testFrameLimitAlsoAppliesToTerminatedLines",
        "testMissingToolDetails", "testIncompleteDelivery", "testWriteTimeoutRequiresStalledBytes",
    )
} | {
    "LiveSessionTests.WindowIntegrationTests testLibraryRestoresDestinationAndRejectsSecondWriter",
    "LiveSessionTests.WindowIntegrationTests testPrivateChannelSelectsAuthorizedMediaThenRevokes",
    "LiveSessionTests.WindowIntegrationTests testShutdownRetiresPendingLoginWithoutClearingExistingSite",
    "LiveSessionTests.WindowIntegrationTests testDisconnectRetiresImportPreviewAndInFlightLogin",
    "LiveSessionTests.WindowIntegrationTests testAccountsReopenLockedAndAnonymousWindowRemainsUsable",
    "LiveSessionTests.WindowIntegrationTests testBilibiliCCAfterScanMatchesAccountAndEpisode",
    "LiveSessionTests.WindowIntegrationTests testBilibiliSubtitleLoginIsDistinctFromFetchFailure",
    "LiveSessionTests.WindowIntegrationTests testSiteSharesReopenImportedAndWebAccountsInWindow",
    "LiveSessionTests.WindowIntegrationTests testSubtitleChoiceIsFrozenAndHistoryChecksTheFile",
    "LiveSessionTests.WindowSessionTests testOldPeerCannotResumeAccountJobAnonymously",
    "LiveSessionTests.CredentialVaultTests testTamperAndStaleWriterNeverReplaceFile",
    "LiveSessionTests.CredentialVaultTests testFailedRecheckWritePermanentlyRevokesBothExpiredAndSwitchedIdentity",
    "LiveSessionTests.SiteAccountTests testExitRevokesImmediatelyRejectsDelayedVerificationAndRetriesAfterRestart",
    "LiveSessionTests.SiteAccountTests testUnverifiedBrowserAccountChangeDetachesOldJobs",
    "LiveSessionTests.SiteAccountTests testBrowserLaunchRequiresDurableSuspensionAndCurrentOperation",
    "LiveSessionTests.SiteAccountTests testLogoutAfterImportAlsoChecksIsolatedProfiles",
    "LiveSessionTests.SiteAccountTests testBackwardCompatibleVaultRecordDecodesWithoutNewFields",
    "LiveSessionTests.SiteAccountTests testBilibiliAutoRefreshRotatesCookiesPreservesAccountIDAndRevokesOldGrant",
    "LiveSessionTests.SiteAccountTests testBilibiliRefreshOfflineKeepsSavedCookiesAndMarksUnavailable",
    "LiveSessionTests.SiteAccountTests testChromeTwentyMinuteSilentRefreshRespectsIntervalBusyAndSafetyRules",
    "LiveSessionTests.SiteAccountTests testLogoutAndResetCleanExternalBilibiliAndBrowserState",
    "LiveSessionTests.SiteAccountTests testCancelledChromeReloginSuspendsSilentRefreshUntilConfirmed",
    "LiveSessionTests.SiteAccountTests testLogoutAndResetReportResidualFailureWhenBrowserCleanupFails",
    "LiveSessionTests.SiteAccountTests testBilibiliRefreshSavesRotatedCredentialsWhenPostRefreshNavIsOffline",
    "LiveSessionTests.SiteAccountTests testBackgroundBilibiliRefreshDoesNotInterruptActiveQrScan",
    "LiveSessionTests.LoginCodeTests testVirtualExpiryAndLateConfirmationAfterCancel",
    "LiveSessionTests.LoginCodeTests testAccountScanPageShowsCodeAndPollsMatchingChallenge",
    "LiveSessionTests.LoginCodeTests testScanPageRequiresTrustedDestinationAndOneMatchingKey",
    "LiveSessionTests.LoginCodeTests testTvScanPageRequiresTrustedDestinationAndOneMatchingAuthCode",
    "LiveSessionTests.LoginCodeTests testTvQrLoginSavesMetadataAndPreservesFingerprintSeed",
    "LiveSessionTests.LoginCodeTests testWebQrLoginSavesRefreshTokenAndMode",
    "LiveSessionTests.LoginCodeTests testRejectedChallengeStopsBeforePollingOrSaving",
    "LiveSessionTests.CookieImportTests testPreviewRestrictsSitesAndOnlyConfirmedCookiesSurviveRestart",
    "LiveSessionTests.CookieImportTests testEncodedFrameBudgetIsEnforcedBeforeOverwritingAUsableLogin",
    "LiveWindowTests.SiteLoginTests testIsolatedProfileOpenAndExplicitConfirmSavesChromeLogin",
    "LiveWindowTests.SiteLoginTests testWindowCloseAutoExtractsViaVisibleWindowCheck",
    "LiveWindowTests.SiteLoginTests testClosingDuringVerificationNeverCommits",
    "LiveWindowTests.SiteLoginTests testEarlyConfirmationKeepsSessionAndAllowsReopenRetry",
    "LiveWindowTests.SiteLoginTests testBrowserNotFoundGuidesUserAndCancelsOperation",
    "LiveWindowTests.SiteLoginTests testFailedVerificationLeavesSavedSitesUntouched",
    "LiveWindowTests.SiteLoginTests testUnavailableProtectionNeverOpensBrowser",
    "LiveWindowTests.SiteLoginTests testCancelDuringExtractingStillClosesBrowser",
    "LiveSessionTests.WindowIntegrationTests testInterruptedJobSurvivesClearAndReopenWithoutReplay",
    "LiveSessionTests.WindowIntegrationTests testRealPauseAndQuitRetainStoppedJobWhilePeerFinishes",
    "LiveSessionTests.WindowIntegrationTests testStrongEntityRelaunchFetchesOnlyVerifiedGaps",
    "LiveSessionTests.WindowIntegrationTests testPausedReopenAndExplicitRestartKeepOneJobAndNewAttempt",
    "LiveSessionTests.WindowIntegrationTests testHistoryAcrossRestartChecksContentAndOnlyClearsRecords",
    "LiveSessionTests.WindowIntegrationTests testQuitFailureLeavesWindowConnectedAndRetriesOnlySave",
    "LiveSessionTests.WindowIntegrationTests testRealSelectionAndPublication",
    "LiveSessionTests.WindowIntegrationTests testAudioAfterMetadataChange",
    "LiveSessionTests.WindowIntegrationTests testTamperedOrReplacedDelivery",
    "LiveSessionTests.WindowIntegrationTests testBothFormatsStayBound",
    "LiveSessionTests.WindowIntegrationTests testCancelWhilePeerDelivers",
    "LiveSessionTests.WindowIntegrationTests testCancelFirstOfTwoActiveTransfers",
    "LiveSessionTests.WindowIntegrationTests testCancelSecondOfTwoActiveTransfers",
    "LiveSessionTests.WindowIntegrationTests testDisconnectPreservesOnlyConfirmedOutcomes",
    "LiveSessionTests.WindowIntegrationTests testGapIsVisibleOnlyOnAffectedFile",
    "LiveSessionTests.WindowIntegrationTests testChangeDirectoryAndCopyWithoutReplacing",
    "LiveSessionTests.WindowSessionTests testRetryRequiresExplicitChoiceForReplacedDirectory",
    "LiveSessionTests.WindowSessionTests testReplacedBeforeReceiptIsNotAdopted",
    "LiveSessionTests.WindowSessionTests testReparseOldCardsReusesCompleteReplacement",
    "LiveSessionTests.WindowSessionTests testSecondBatchTapPreservesFirstPendingResults",
    "LiveWindowTests.WindowTests testQuitAllowsGoingBackAndWaitsForShutdown",
    "LiveWindowTests.BundleLaunchTests testMissingRuntimeNeverUsesWorkingDirectory",
    "LiveWindowTests.BundleLaunchTests testMovedBundleRequiresItsOwnToolsAndModules",
    "LiveSessionTests.WindowSessionTests testNotificationsFollowSubmittedTasksThroughDisconnect",
    "LiveWindowTests.NotificationTests testDeniedPermissionDoesNotRepeat",
    "LiveWindowTests.NotificationTests testOnlyBackgroundResultsUseAnonymousNotifications",
    "LiveWindowTests.NotificationTests testNotificationOpensOnlyMatchingTask",
}
WINDOWS = {"只有 Windows 电脑版有内置浏览器", "Windows 文件权限",
           "旧的 Windows 令牌是 DPAPI 密文", "只有 Windows 电脑版用"}
CLI_MODULES = {
    "test_bundle_runtime", "test_media_cli", "test_media_concurrency",
    "test_media_fragments", "test_media_lifecycle", "test_media_network",
    "test_media_selection", "test_media_transfer", "test_window_protocol",
}


class Report:
    def __init__(self, timeout_cap):
        self.timeout_cap = timeout_cap
        self.status = 0
        self.cli_ready = None
        self.passed = self.failed = self.skipped = self.timeouts = 0

    def issue(self, code, reason):
        self.status = max(self.status, code)
        print("行为失败" if code == 1 else "环境或检查器异常", reason, flush=True)

    def command(self, label, args, env, timeout=120, cwd=ROOT, term_grace=1):
        if self.timeout_cap is not None:
            timeout = min(timeout, self.timeout_cap)
        print(f"\n== {label} ==", flush=True)
        started = time.monotonic()
        try:
            return run(args, env=env, cwd=cwd, timeout=timeout, term_grace=term_grace)
        except subprocess.TimeoutExpired:
            self.timeouts += 1
            self.issue(2, f"{label} 超时 ({timeout}s)")
        except OSError as error:
            self.issue(2, f"{label} 无法启动或回收 ({type(error).__name__})")
        finally:
            print(f"{label} 耗时 {time.monotonic() - started:.2f} 秒", flush=True)

    def prerequisite(self, label, args, env, remedy):
        result = self.command(label, args, env)
        if result and result.returncode:
            self.issue(2, f"{label} {remedy}")
        return result is not None and result.returncode == 0

    def suite(self, name, env, required=()):
        label = "test_" + name
        result = self.command(label, [str(PYTHON), "-B", f"tools/{label}.py", "-v"],
                              dict(env, VD_REQUIRED=" ".join(required)),
                              timeout=480 if name == "core_offline" else 120)
        if result is None:
            return
        self.unittest_result(label, result, required)

    def mac_suites(self, env, quick=False, modules=None):
        tests = ROOT / "macos/tests"
        found = {p.stem for p in tests.glob("test_*.py")}
        selected = modules or ({"test_media_tools"} if quick else found | MAC_REQUIRED.keys())
        for name in sorted(selected):
            label = "Mac " + name
            if name not in found:
                self.issue(2, f"{label} 缺少测试模块")
                continue
            if name in CLI_MODULES:
                if self.cli_ready is None:
                    self.build_cli(env)
                if not self.cli_ready:
                    self.issue(2, f"{label} 未执行，Swift CLI 构建失败")
                    continue
            # Allow a nested runner to finish its own TERM/KILL sequence first.
            result = self.command(label, [str(PYTHON), "-B", "-m", "unittest", "discover",
                                          "-s", str(tests), "-p", name + ".py", "-v"], env, term_grace=4)
            if result is not None:
                self.unittest_result(label, result, MAC_REQUIRED.get(name, ()), mac=True)

    def unittest_result(self, label, result, required, *, mac=False):
        output = result.stdout
        # Never replay arbitrary output (tracebacks, account data or URLs).
        summary = re.search(r"^Ran (\d+) tests? in [\d.]+s\s+^(OK|FAILED)(?: \(([^\n]*)\))?$",
                            output, re.M)
        if not summary or not int(summary[1]) or result.returncode not in (0, 1):
            self.issue(2, f"{label} 无有效测试汇总，退出码 {result.returncode}")
            return
        counts = dict(re.findall(r"([a-z ]+)=(\d+)", summary[3] or ""))
        counts = {k.strip(): int(v) for k, v in counts.items()}
        skipped = counts.get("skipped", 0)
        # unittest counts failed subtests separately but Ran counts methods.
        details = list(re.finditer(r"^(FAIL|ERROR): \w+ \((?:\w+\.)*(\w+\.test_\w+)\)", output, re.M))
        failures = {m[2] for m in details}
        failed = sum(counts.values()) - skipped - len(details) + len(failures)
        for i, match in enumerate(details):
            end = details[i+1].start() if i+1 < len(details) else summary.start()
            section = output[match.end():end]
            problem = re.search(r"^(ModuleNotFoundError|ImportError|PermissionError):", section, re.M)
            if match[1] == "ERROR" and problem:
                self.issue(2, f"{label} {match[2]} {problem[1]}")
            else:
                self.issue(1, f"{label} {match[2]}")
        passed = int(summary[1]) - failed - skipped
        self.passed += passed
        self.failed += failed
        self.skipped += skipped
        print(f"通过 {passed}，失败 {failed}，跳过 {skipped}")
        if not details and (failed or summary[2] == "FAILED"):
            self.issue(1, label + " 测试失败")
        if bool(result.returncode) != (summary[2] == "FAILED") or passed < 0:
            self.issue(2, f"{label} 汇总与退出状态不符")
        reasons = re.findall(r"\.\.\. skipped '([^'\n]+)'", output)
        if skipped != len(reasons) or not set(reasons) <= WINDOWS or (mac and skipped):
            self.issue(2, f"{label} 非预期跳过")
        elif skipped:
            print("平台跳过", "、".join(sorted(set(reasons))))
        success = set(re.findall(r"^VD-OK ([\w.]+)$", output, re.M))
        if mac:
            # Verbose unittest prints the method id, then an optional docstring and status.
            success = set(re.findall(
                r"^test_\w+ \((?:\w+\.)*(\w+\.test_\w+)\)(?:\n[^\n]*)? \.\.\. ok$", output, re.M))
        missing = set(required) - success - failures
        if missing:
            self.issue(2, "缺少成功标记 " + " ".join(sorted(missing)))
        if required:
            print(f"关键用例成功 {len(success.intersection(required))}/{len(required)}")

    def build_cli(self, env):
        self.cli_ready = self.prerequisite("Swift CLI", ["swift", "build", "--product", "media-cli",
                                                        "--package-path", "macos/Swift"], env, "请检查 SwiftPM")

    def swift(self, env):
        self.build_cli(env)
        result = self.command("Swift", ["swift", "test", "--package-path", "macos/Swift",
                                        "--disable-swift-testing"], env, timeout=240)
        if result is None:
            return
        # SwiftPM may run each XCTest target in its own "All tests" suite.
        output = result.stdout
        case = r"^Test Case '-\[([\w.]+ \w+)\]' "
        cases = re.findall(case + r"(passed|failed|skipped) ", output, re.M)
        names = {name for name, status in cases if status == 'passed'}
        failures = sum(status == 'failed' for _, status in cases)
        print(f"Swift 共 {len(cases)} 项，失败 {failures}")
        print(f"Swift 关键用例成功 {len(names & SWIFT_REQUIRED)}/{len(SWIFT_REQUIRED)}")
        if any(status == 'skipped' for _, status in cases):
            self.issue(2, "Swift 非预期跳过")
        if failures:
            for name, status in cases:
                if status == 'failed':
                    self.issue(1, f"Swift {name}")
        elif result.returncode or not SWIFT_REQUIRED <= names:
            self.issue(2, "Swift 构建失败或缺少关键用例成功证据")
        elif len({name for name, _ in cases}) != len(cases):
            self.issue(2, "Swift 重复执行")
        else:
            suites = re.split(r"^Test Suite 'All tests' started at .*?$", output, flags=re.M)
            complete = re.compile(
                r"^Test Suite 'All tests' passed at .*\n[ \t]+Executed (\d+) tests?, with "
                r"0 failures \(0 unexpected\) in [\d.]+ \([\d.]+\) seconds$", re.M)
            total = 0
            for suite in suites[1:]:
                summary = complete.findall(suite)
                started = re.findall(case + r"started\.", suite, re.M)
                passed = re.findall(case + r"passed ", suite, re.M)
                if summary != [str(len(passed))] or started != passed:
                    self.issue(2, "Swift 用例与 XCTest 结束汇总不符")
                    return
                total += len(passed)
            if total != len(cases):
                self.issue(2, "Swift 缺少完整 XCTest 汇总")

    def go(self, env):
        cache = ROOT / "build/macos/go-mod"
        go_env = dict(env, GOPROXY="off", GOSUMDB="off", GONOPROXY="none", GOWORK="off",
                      GOENV="off", GOTOOLCHAIN="local", GOFLAGS="", GOMODCACHE=str(cache),
                      GOCACHE=env["TMPDIR"] + "/go-cache")
        for verb in ("vet", "test"):
            flags = ["-count=1"] if verb == "test" else []
            result = self.command("Go " + verb, ["go", verb, *TAGS, "-mod=readonly", *flags, "./..."],
                                  go_env, 600, ROOT / "pan")
            if result is None:
                continue
            if result.returncode:
                assertion = re.search(r"^--- FAIL:", result.stdout, re.M)
                diagnostic = verb == "vet" and re.search(r"^.*\.go:\d+:\d+:", result.stdout, re.M)
                if assertion or diagnostic:
                    # Subtest names and arbitrary failure messages can contain URLs.
                    names = sorted(set(re.findall(
                        r"^--- FAIL: (Test[A-Za-z0-9_]+)(?=/| )", result.stdout, re.M)))
                    self.issue(1, f"Go {verb} " + (" ".join(names) or "检查失败"))
                    if "TestRateLimit" in names:
                        # The Go test timer includes setup. Only the assertion times the download.
                        for elapsed in re.findall(
                                r"^[ \t]+download_test\.go:\d+: 限速不准确：用时 (\d+(?:\.\d+)?(?:ms|s))$",
                                result.stdout, re.M):
                            print(f"TestRateLimit 实测下载耗时 {elapsed}")
                if (not (assertion or diagnostic) or result.returncode < 0 or
                        re.search(r"\[(build|setup) failed\]|module lookup disabled", result.stdout)):
                    self.issue(2, f"Go {verb} 失败，请检查工具链和模块缓存，运行 ./macos/bootstrap")
            if verb == "test":
                packages = re.findall(r"^ok\s+(\S+)", result.stdout, re.M)
                print(f"Go 通过 {len(packages)} 个包")
                if not packages and not result.returncode:
                    self.issue(2, "Go 未报告测试包")


def main():
    args = sys.argv[1:]
    modules = None
    if args and args not in (["mac"], ["full"], ["swift"], ["go"]):
        if not all(re.fullmatch(r"test_\w+", name) and
                   (ROOT / "macos/tests" / (name + ".py")).is_file() for name in args):
            print("用法 ./macos/check [mac|full|swift|go|test_<name> ...]")
            return 2
        modules = set(args)
    cap = os.environ.get("MAC_CHECK_TIMEOUT")
    if cap is not None:
        if not re.fullmatch(r"[1-9][0-9]{0,5}", cap):
            print("MAC_CHECK_TIMEOUT 需要 1 至 999999 的整数秒数")
            return 2
        cap = int(cap)
    report = Report(cap)
    mac = Report(cap)
    with tempfile.TemporaryDirectory(prefix="link-mac-") as tmp:
        env = {k: v for k, v in os.environ.items()
               if k != "MAC_CHECK_TIMEOUT" and not k.startswith(("VD_", "PYTHON", "PAN_ENGINE_", "PANDL_TEST_"))
               and not k.lower().endswith("_proxy")}
        env.update(NO_PROXY="*", no_proxy="*", HOME=tmp, APPDATA=tmp, TMPDIR=tmp,
                   QT_QPA_PLATFORM="offscreen", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
                   PATH=str(PYTHON.parent) + os.pathsep + os.environ["PATH"])
        full = args == ["full"]
        mac_only = args == ["mac"] or modules is not None
        verify = report.command("Python 3.13", [str(PYTHON), "-I", "-B", "macos/scripts/environment.py", "--verify"], env)
        if verify and not verify.returncode:
            python = [str(PYTHON), "-B"]
            report.prerequisite("pip", python + ["-m", "pip", "check"], env, "请运行 ./macos/bootstrap")
            if args == ["swift"]:
                report.swift(env)
                return report.status
            if args == ["go"]:
                report.go(env)
                return report.status
            if not mac_only:
                report.suite("consistency", env, REQUIRED["consistency"])
                report.suite("kernel", env)
                report.suite("audit_281", env)
            if args == ["mac"] or full:
                mac.swift(env)
            mac.mac_suites(env, quick=not (mac_only or full), modules=modules)
            if full:
                report.suite("app_update", env)
                report.prerequisite("Node.js", ["node", "--version"], env, "请检查 PATH 中的 node")
                report.prerequisite("FFmpeg/ffprobe", python + ["macos/scripts/media_tools.py", "--check"],
                                    env, "请检查工具配套、ass/subtitles 滤镜和编码能力")
                report.suite("core_offline", env, CORE)
        else:
            report.issue(2, "请先运行 ./macos/bootstrap")
        if full:
            report.go(env)
    if not mac_only:
        print(f"上游 Python 通过 {report.passed}，失败 {report.failed}，跳过 {report.skipped}")
    print(f"Mac 通过 {mac.passed}，失败 {mac.failed}，跳过 {mac.skipped}")
    print(f"命令超时 {report.timeouts + mac.timeouts}")
    return max(report.status, mac.status)


if __name__ == "__main__":
    started = time.monotonic()
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("检查已中断")
        sys.exit(130)
    except OSError as error:
        print("检查环境异常", type(error).__name__)
        sys.exit(2)
    finally:
        print(f"总耗时 {time.monotonic() - started:.2f} 秒")
