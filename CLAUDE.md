# Keka time tracking

Default project: AI Orchestrator, id `6d92a47f-c8f3-4665-bc05-21709ed88f7a`. Use another project only if the user names it.

Keka has no live timer. The `keka` MCP server keeps the start time locally (`.keka_timer.json`):

- When the user starts a new piece of work, call `keka_start_work` with a short label. Do it without asking, and say so in one line. If a timer already runs, call `keka_work_status` and ask the user whether to finish it first.
- At the start of a session, call `keka_work_status` so a running timer is not lost.
- When the user says to add the work to the time entry, call `keka_finish_work` without `confirm` to preview the new task and entry, show it, then call it with `confirm=True` once the user agrees. It creates the task, then posts the entry from the saved start to now. Pass `minutes` only if the user gives a different duration.
- Name the task after the work done and use a one-line comment. Never submit the timesheet (`auto_submit` stays false).
