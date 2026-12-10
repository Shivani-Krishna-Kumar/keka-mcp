# keka-mcp

An MCP server that lets Claude read your Keka projects, tasks and time entries, and add entries to your own timesheet. It talks to the Keka PSA API ([docs](https://developers.keka.com)).

It is separate from any other repository. It holds no secrets: every credential comes from environment variables.

## Tools

| Tool | What it does |
|---|---|
| `keka_find_employee(search)` | Finds an employee by name, email or number. Use it once to get your employee id. |
| `keka_list_projects(page)` | Lists PSA projects. |
| `keka_list_tasks(project_id)` | Lists the tasks of one project. |
| `keka_start_work(label)` | Saves the start time of the work you begin now (Keka has no live timer). |
| `keka_work_status()` | Shows the work being tracked and the minutes elapsed. |
| `keka_finish_work(project_id, task_name, comment, minutes, confirm)` | Creates a task, then adds a time entry from the saved start to now. Preview only unless `confirm=True`. |
| `keka_add_task(project_id, name, description, start_date, confirm)` | Adds a task to a project (start date defaults to today). Preview only unless `confirm=True`. |
| `keka_list_time_entries(from_date, to_date, page)` | Lists your time entries. Keka returns the last 30 days if no dates are given. |
| `keka_add_time_entry(project_id, task_id, minutes, day, comment, confirm, auto_submit)` | Adds one entry to your timesheet. |

Two safety defaults on `keka_add_time_entry`, because a timesheet is an HR record:

- **It only previews until you pass `confirm=True`.** Claude shows you the entry first. Nothing is sent without it.
- **It does not submit the timesheet for approval** (`auto_submit=False`). Keka's own API default is to submit. You submit by hand in Keka.

Time entries can only be added for the employee in `KEKA_EMPLOYEE_ID`. There is no tool to edit or delete entries.

## Install

Needs Python 3.10 or newer.

```bash
git clone <this repo> keka-mcp && cd keka-mcp
python -m venv .venv
.venv/bin/pip install -r requirements.txt        # Windows: .venv\Scripts\pip
```

## Configuration

| Variable | Needed | Value |
|---|---|---|
| `KEKA_COMPANY` | yes | Your Keka subdomain, the `acme` in `acme.keka.com`. |
| `KEKA_CLIENT_ID` | yes | From Keka. |
| `KEKA_CLIENT_SECRET` | yes | From Keka. |
| `KEKA_API_KEY` | yes | From Keka. The key needs the **Timesheet** scope, and API access must be on for your plan. A global admin creates it. |
| `KEKA_ENV` | no | `keka` (live, default) or `kekademo` (sandbox). |
| `KEKA_EMPLOYEE_ID` | for time entries | Your Keka employee id (a GUID). Find it with `keka_find_employee`. |

**Never commit these values, paste them in a chat, or put them in a file in a repository.** Give them to Claude Code through its own user config, which is outside any repo:

```bash
claude mcp add keka --scope user \
  -e KEKA_COMPANY=acme \
  -e KEKA_CLIENT_ID=... -e KEKA_CLIENT_SECRET=... -e KEKA_API_KEY=... \
  -- /full/path/to/keka-mcp/.venv/bin/python /full/path/to/keka-mcp/server.py
```

Replace the `...` in your own terminal. Start with `-e KEKA_ENV=kekademo` to try it against the sandbox. Then run `claude mcp list` and check that `keka` is connected.

Each person uses their own Keka API key and employee id. Do not share one key between people: every timesheet entry is made as the key's owner.

## Try it

1. Ask Claude: "Find my Keka employee id" (it calls `keka_find_employee`). Add `KEKA_EMPLOYEE_ID` with `claude mcp remove keka` and add it again, or edit `~/.claude.json`.
2. "List my Keka projects, then the tasks of the report project."
3. "Add 90 minutes on 2026-12-09 to task X for 'report layout work'." Claude previews it. Say yes, and it adds it.

## Not yet checked against a real Keka tenant

Built from Keka's published API reference, tested only with a stubbed HTTP server (`pytest`). Please check in the **sandbox** before using it live:

- The `date` of an entry is sent as `YYYY-MM-DDT00:00:00Z`. Check it lands on the right day.
- `keka_find_employee` returns Keka's response as it comes. Its field names (for the employee id) were not checked.
- Keka limits the API to 50 requests per minute. The server does not throttle.

## Develop

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest -q
```
