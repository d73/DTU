# DTU object Inspector

## In the app

Open **Inspector** in aiChat, TermGrid or Team Builder. In aiChat use **Pick** inside the dialog to target a Job, message or channel. TermGrid and Team Builder have a Pick button beside Inspector. Right-click the target and choose the object. Escape ends picking. The explorer reads a fresh snapshot on open, navigation and refresh. Context added to the aiChat draft is never auto-sent.

The aiChat operator can select an Active Job, open Definition, choose Enable channel Review, run a completion preview and confirm activation. This changes that channel only. A subsequent completion request enters Review and posts a thread message. The operator can approve another author's work or reject the request. Existing pending reviews survive disabling the policy. Cancellation remains separate. The Job store checks the Job UID, lifecycle version and policy again when writing. Review defaults to off. The per-profile channel choices live beside jobs.json in jobs.json.review.json.

Only the channel Review definition is available for live activation. Other JSON drafts can be previewed. TermGrid and Team Builder are read-only. The saved team directory is available offline. Presence is unknown without verified per-pane registrations, so the live app does not post automatic workspace handoffs. The authenticated host supplies the profile and actor. Private message bodies, launch arguments and web addresses are excluded from the live adapter.

Restart the source aiChat and TermGrid services and reopen any standalone Builder window after updating. Reload open pages. No separate proof server is needed.

## Standalone proof

Run `python -B -m object_kernel` from the repository root with Python 3.11 or newer. Open the printed loopback address on the same machine. Stop with Ctrl+C. The default database is in memory. No launcher or live chat service is involved.

Use only on a trusted, single-user machine. The proof server assumes one owner. It checks the browser origin and Host and has no multi-user login. Local processes can access the snapshot. Treat copied message text, titles, definitions and history as private. Use synthetic data for demonstrations.

## Try the two workflows

1. On Job:112 choose Definition, Load example, Dry-run preview, Activate. Execute complete. The Job stays Active with stage Review. Follow its thread to the messages collection for the request. Switch to approve and execute as the demo owner. Check Job:113 in the other channel. Undo publishes a new definition revision and leaves the recorded work intact.
2. On Workspace:lead load the example, preview presence with connected set to 0 and activate. Execute once and inspect Messages:dtu. A second zero sends nothing. Try this before closing Job:112 or reopen it first. With no matching open work there is no handoff.
3. On Job:110 preview complete with the example. Legacy records show a partial replay. On a newly executed Job, choose Replay event in History to compare the previous fields with a proposed action. Queries involving other objects can only use their current snapshot and are partial.
4. On Member:author preview reportTo with HumanManager:owner as manager. Verify the Group before and after executing. The role, identity and placement remain separate.
5. Turn on Inspection mode and right-click a relation to pick a target or attach it to local composer context. Copy the request for manual use. The proof sends no messages to live agents.

## Copied inputs and persistence

Use `--snapshot PATH --teams PATH` with a copied profile directory (preserve its name) and copied teams.jsonc. The adapter reads selected JSON/JSONC and message records, omits launch arguments and web URLs and never runs imported content. Some old records use names as fallback IDs. Without a saved destination use the Workspace route action with a Channel ref. Presence is simulated. Missing telemetry stays unknown. The demo owner is the literal owner, so real waiting-on identities may not match it.

Use `--database PATH` for an optional dedicated SQLite file in a private scratch directory. On later runs pass only that database. Never reuse app databases or commit snapshots. An existing proof database keeps its initial shipped definitions. Delete only disposable copies after testing.

## Extension contract

The public proof surface is under /api/ with same-origin JSON POST operations list, dump, examples, preview, invoke, activate, reset and undo. See tests/test_host.py and tests/test_kernel.py. Each request targets one profile. Definitions are ordered JSON arrays with unique ids. An action declares inputs and a field patch. Before rules may deny or replace it. After rules describe an outbox post. Predicates compare scalar paths using eq, ne, gt and lt. No script execution. Relation queries are bounded. Posts terminate in the local message log without recursively triggering actions.

Run `python -B -m unittest discover -s object_kernel/tests`. Browser checks require Playwright and its Chromium installation. Core tests use the standard library.

## Boundaries

The standalone server runs as owner against copied state. Its example actions and definition history stay in that database. Live agent authoring, general rule activation, server-side paging, quota and away providers and alternative view packages remain separate. No script escape hatch or portable build is included.
