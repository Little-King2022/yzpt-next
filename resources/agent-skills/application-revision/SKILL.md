---
name: application-revision
description: Harness 自进化：当需要通过 backend_maintenance 修改应用自身源码（补齐缺失能力、修复可复现缺陷、增加 Agent 工具或审批卡片）时使用。涵盖源码定位、草稿编辑、定向测试、check_backend_repair 预检、提交自进化、重启后续接与回滚诊断。
---

# Harness self-evolution (Harness 自进化)

The application changes its own source under an independent supervisor. Call it "Harness 自进化"
(short: 自进化) when talking to the user, never 应用修订 or 后端修复.

A staged self-evolution makes the supervisor stop the backend, apply, verify and restart. Every failed
attempt costs the user a restart and a turn, so make the first staged attempt pass.

## 1. Diagnose from evidence

- Start from the failing operation: a Job's `error_detail` (traceback or exit code), the tool error,
  or the missing tool. Do not resubmit an identical Job that failed the same way twice.
- Confirm the gap in the checkout: `search_application_source` (literal or `regex=true`) and
  `read_application_source`. Reading needs no draft; open a file only when you will change it.
- Check what already exists before adding code: a service function, an HTTP route or a UI action
  for the same operation. Reuse it so the Agent and manual paths share one implementation.

## 2. Draft the smallest reusable change

- `open_backend_source` each file you will change, then edit the returned `draft_path` with
  `code_workspace`. Keep backend logic in the service layer; the Agent tool stays a thin wrapper
  that validates input, asks for approval when the action is destructive, and returns compact facts.
- Add or extend a targeted test in `backend/tests`. Mirror a nearby passing test and its fixtures
  (`client` in `tests/conftest.py`; `workshop` in `tests/test_modelops.py`); fixtures already
  isolate the user configuration.
- Desktop: UI strings belong in `apps/desktop/src/app/i18n.ts` (`zh` object; `TextKey` is its keys).
  A new approval action needs an entry in `ApprovalCard.vue` `KINDS` and its i18n keys. OpenAPI types
  in `apps/desktop/src/api/schema.d.ts` are generated; avoid new HTTP routes in a self-evolution.
- Changes under `apps/desktop/electron` restart the whole application; prefer backend, desktop
  `src` and Skill changes.

## 3. Check before staging

1. `check_backend_repair(files=[{path, expected_hash}], tests=[...])` with the exact draft hashes and
   selectors such as `tests/test_modelops.py::test_name`. It runs the supervisor's own pytest and,
   for desktop source, typecheck on a disposable copy of the checkout.
2. Read failing output, fix the drafts, check again. Do not stage until it passes.
3. `stage_backend_repair` with the same hashes and selectors and a one-line reason. Finish the turn
   and tell the user the self-evolution is queued; do not claim it is applied.

If staging or checking reports that the checkout changed, call
`open_backend_source(path, rebase=true)` for each named file. Resolve any reported conflict lines
(`<<<<<<< draft` … `>>>>>>> checkout`) in the draft, then check again.

## 4. After the restart

The supervisor resumes the conversation with a new run.

- `read_backend_repair(repair_id)` first.
- `applied`: new tools are available in this run. Re-inspect the original task, retry the blocked
  operation and verify its result; the business task is the completion condition.
- `rolled_back` or `rejected`: `message` holds the failing check output or the supervisor's reason.
  Fix that cause and check again before staging. Never resubmit an unchanged self-evolution.
- A destructive tool asks the user for approval; when its result arrives in a successor run, the
  user has approved it.
- To revert an applied self-evolution use `queue_backend_rollback`.

## Never

- Write application source or restart the app through `execute_native`, scripts or Jobs.
- Build Vue for verification, loosen validation to accept bad data, or hard-code a result for the
  current dataset.
