# F-15 — aiChat Chromium follow-up at 9d8c1fe

Windows 10, Python 3.13.13, Playwright 1.64.1 with bundled Chromium. Four workers launched the 49 Python scripts under aiChat/tests/browser in separate processes with scratch paths. Initial results were 13 passes and 36 nonzero exits, including two reported regressions and setup failures. After targeted serial reruns, 15 scripts had passed at least once, the original pair failed on base, and 32 additional failures remained. This is a triage inventory, not a stable full-suite gate.

Job #5 fixed manual_jobs and rules_roles in 14cda39. From the root with aiChat requirements, Playwright and Chromium installed, run in PowerShell 7

```powershell
python -X utf8 aiChat/tests/browser/manual_jobs.py && python -X utf8 aiChat/tests/browser/rules_roles.py
```

Three consecutive runs passed. Both tests use the shared UI as shipped. Jobs now opens in the main view, uses the common composer and returns to the channel. Titles clamp to two lines. Rules defaults to 400 px and still shrinks to 260 px. Both fixture servers allow a larger queue for parallel asset requests.

## Additional failures

Names omit .py. Test means the fixture or expectation appears stale. Code? flags observed behavior needing product review, with causality unconfirmed. Env means a setup or timing issue. Each row records the first useful symptom, including isolated reruns where available. No additional scripts were changed.

| Script | Likely area | Evidence |
| --- | --- | --- |
| agent_list_order | Code? | Sound selector for num-two lost expected focus. |
| away_mute | Code? | Away mute row geometry never satisfied the layout predicate. |
| away_ui | Code? | Desktop toolbar failed the fit assertion. |
| channel_work_folders | Test | Missing folder button beneath the old TermGrid channel tab. |
| channels_ui | Test | Expected server title differed, then an isolated run could not find the aiChat logo by role. |
| chat_composer | Code? | Mention-all state was true where mixed was expected. |
| chat_timeline | Test | Socket list initially empty. Serial run reached a missing Jump to latest focus target. |
| configured_role_picker | Test | Fixture expected eight default roles but received Release Pilot. |
| delete_overlay | Code? | Message positions shifted vertically by 18 px. |
| help_guide | Test | Calls missing setChannelSidebarMode global. |
| job_navigation | Test | Initial socket race. Serial run expected shared input to be hidden. |
| job_reply_target | Test | Removed job-reply-target-btn still queried. |
| job_table_layout | Test | Searches for Verification cell under side panel after main Job opens. |
| job_waiting_targets | Test | Expects Back to Jobs focus under the side panel. |
| main_job | Test | References undefined jobDetailReady. |
| jobs_card_layout | Env | Incomplete script initialization, createChatComposer unavailable, then setupKeyboardShortcuts undefined on rerun. |
| markdown_render | Code? | Rendered label link lacked the expected copyright symbol attribute value. |
| mention_highlight | Test | Serial run expects channel message 5 visible while viewing a Job. |
| mention_receipts | Code? | Not delivered text absent at timeout. |
| panel_widths | Test | Calls missing setChannelSidebarMode global. |
| role_mentions | Code? | Mention-all state was mixed where false was expected. |
| side_panel_restore | Test | Calls missing closeSidePanels global. |
| side_panels | Test | Script reads mentions from an undefined object. |
| system_channel | Test | Cannot find read-only system button in channel tabs. |
| system_row_layout | Test | After adding aiChat to PYTHONPATH, same missing system button in channel tabs. |
| timeline_gutters | Test | Jobs button locator resolves to multiple elements. |
| toolbar_reorder | Test | Exact class check omits active on Inbox. |
| tooltips | Test | Hover timed out on the settings-bar panel grip. |
| visible_controls | Code? | Jobs panel inert property was false where true was expected. |
| voice_typing | Code? | With disposable server URL supplied, interim speech left Send inactive. |
| web_port_settings | Test | Expected settings list omits Quota auto-handoff. |
| wrapper_startup_role | Test | Active custom role missing from role-check popover. |

## Recovered on rerun

- agent_pill_order (Env) passed alone after a restart failure under load.
- windows_web_port_restart_ui (Env) initially returned a failure for skipped checks. Both passed in a Windows venv with CIM access and AICHAT_WEB_PORT_TEST_TEMP set to an isolated scratch parent.

Recheck suspected code issues in isolation against current interaction requirements before assigning fixes. Keep this inventory separate from the verified two-script CI command.
