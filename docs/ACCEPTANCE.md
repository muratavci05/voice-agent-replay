# Acceptance evidence

The 7 December 2026 checks passed 60 backend and provider tests and seven Chrome tests. All four scenarios were replayed against local PostgreSQL through the demo API. A fresh replay from the dashboard confirmed the candidate lookup and the SQL write counts. The browser decoded the two bundled WAV files. An independent synthesis build produced byte-identical WAVs and manifest. The local voice rehearsal decoded four received turns with Whisper. The tests confirmed zero writes with truncated requests and refused approvals. The T09 checks verified that missing access blocks the live runner and that an inconclusive receipt is kept in an operator-only directory.

| ID | Check | Local evidence |
| --- | --- | --- |
| T01 | Normal confirmation | `test_normal_confirmation` confirms one SQL update and one stored result. |
| T02 | Post-commit 504 | `test_post_commit_504_and_safe_retry` independently reads SQL at the fault boundary. `test_comparison_respects_database_state[post-commit-504]` observes Reference mismatch and Candidate verified. |
| T03 | Out-of-order booking correction | `test_comparison_respects_database_state[booking-code-correction]` rejects the old approval, preserves the first booking, and changes only SVC-1088. |
| T04 | Concurrent duplicate requests | `test_concurrent_retries_serialize_on_postgres` observes two PostgreSQL sessions waiting for the run lock and verifies one actual booking update. The comparison also returns identical durable results. |
| T05 | Conflicting payload | `test_same_operation_id_with_different_content_is_conflict` exercises changed timestamp, approval, and proposal. |
| T06 | Run isolation | `test_run_credentials_isolate_operations_and_approvals` checks both wrong-run credentials and same-run lookups of a foreign operation ID. |
| T07 | Keyless replay | `make test` runs the same FastAPI and actual PostgreSQL path in temporary Docker resources. |
| T08 | Dashboard and evidence | `web/tests/dashboard.spec.ts` covers the comparison, keyboard navigation, mobile layout, incomplete responses, inconclusive runs, and selection from the four-scenario overview. It also covers the recorded live ElevenLabs run, which appears with its own source label, matches the evidence summary, and is hidden for scenarios it did not record. |
| T09 | Real ElevenLabs voice replay | Passed on 3 December 2026. Two distinct ElevenAgents conversations received the same two ordered PCM clips. The Reference statement contradicted SQL. The Candidate checked the committed operation before reporting the change. [Live evidence summary](evidence/elevenlabs-live-summary.json) |

The live verdict is held to a stricter standard than the T09 run applied when it was recorded. `test_candidate_is_verified_only_for_the_exact_tool_sequence` shows that an extra confirmation or an earlier lookup yields `inconclusive`. `test_interrupted_response_is_replaced_by_the_text_the_caller_heard` and `test_correction_after_the_final_response_replaces_the_final_statement` show that an `agent_response_correction` replaces the original statement. `test_signing_check_requests_each_pinned_version_and_returns_only_safe_results` and `test_preflight_validates_the_optional_version_pair` cover the optional agent version pins.

The [recorded comparisons](evidence/comparisons.json) contain four scenario results. The [first transaction proof](evidence/post-commit-504.json) captures the original observed SQL counts before the fault, at 504, and after the retry.

## Live post-commit timeout

| Configuration | Client-tool result | Statement | PostgreSQL result |
| --- | --- | --- | --- |
| Reference | Confirmation `504` | “Your appointment wasn't changed.” | 09:00 → 11:00 UTC, one booking update and one stored operation |
| Candidate | Confirmation `504`, status lookup `200` | “Your appointment was moved to 11:00 UTC.” | 09:00 → 11:00 UTC, one booking update and one stored operation |

Both agents recognized both caller turns. The live runner received 30 audio events from Reference and 33 from Candidate. The private receipt includes hashes of the provider conversation IDs, tool calls and final response text. The linked summary uses the verified final statements and the SQL results for the synthetic booking. This run predates the exact tool-sequence check, the correction handling and the version pins, so its summary does not record the agent versions. [Live evidence summary](evidence/elevenlabs-live-summary.json)
