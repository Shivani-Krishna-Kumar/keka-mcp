import json

import httpx
import pytest

import server

PROJECT = "11111111-2222-3333-4444-555555555555"
TASK = "66666666-7777-8888-9999-000000000000"
EMP = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


@pytest.fixture()
def calls(monkeypatch):
    """Replace the Keka client with one that records requests and answers from a stub."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host.startswith("login."):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if request.method == "POST" and request.url.path.endswith("/tasks"):
            return httpx.Response(200, json={"succeeded": True, "data": TASK})  # id of the created task
        return httpx.Response(200, json={"succeeded": True, "data": []})

    for k, v in {"KEKA_COMPANY": "acme", "KEKA_CLIENT_ID": "id", "KEKA_CLIENT_SECRET": "s",
                 "KEKA_API_KEY": "k", "KEKA_EMPLOYEE_ID": EMP}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("KEKA_ENV", raising=False)
    monkeypatch.setattr(server, "client", server.KekaClient(httpx.MockTransport(handler)))
    return seen


def _api(calls):
    return [r for r in calls if not r.url.host.startswith("login.")]


def test_the_token_is_requested_once_and_sent_as_the_bearer(calls):
    server.keka_list_projects()
    server.keka_list_projects()

    logins = [r for r in calls if r.url.host.startswith("login.")]
    assert len(logins) == 1
    assert str(logins[0].url) == "https://login.keka.com/connect/token"
    body = logins[0].content.decode()
    assert "grant_type=kekaapi" in body and "api_key=k" in body and "client_id=id" in body
    assert all(r.headers["authorization"] == "Bearer tok" for r in _api(calls))
    assert str(_api(calls)[0].url).startswith("https://acme.keka.com/api/v1/psa/projects")


def test_add_time_entry_without_confirm_sends_nothing(calls):
    out = json.loads(server.keka_add_time_entry(PROJECT, TASK, 90, "2026-12-09", "report work"))

    assert out["sent"] is False and out["entry"]["numberOfMinutes"] == 90
    assert calls == []  # not even a token request


def test_add_time_entry_with_confirm_posts_to_my_timesheet_and_does_not_auto_submit(calls):
    server.keka_add_time_entry(PROJECT, TASK, 90, "2026-12-09", "report work", confirm=True)

    post = _api(calls)[0]
    assert post.method == "POST"
    assert post.url.path == f"/api/v1/psa/employees/{EMP}/timeentries"
    assert post.url.params["autoSubmit"] == "false"
    assert json.loads(post.content) == [{"projectId": PROJECT, "taskId": TASK, "numberOfMinutes": 90,
                                         "date": "2026-12-09T00:00:00Z", "comment": "report work"}]


def test_start_time_adds_start_and_end_to_the_entry(calls):
    out = json.loads(server.keka_add_time_entry(PROJECT, TASK, 90, "2026-12-09", start_time="09:30"))

    midnight_ms = 1_796_774_400_000  # 2026-12-09T00:00:00Z
    assert out["entry"]["startTime"] == midnight_ms + 570 * 60_000
    assert out["entry"]["endTime"] == midnight_ms + 660 * 60_000


def test_start_time_that_runs_past_midnight_is_refused(calls):
    with pytest.raises(server.KekaError, match="midnight"):
        server.keka_add_time_entry(PROJECT, TASK, 90, "2026-12-09", start_time="23:00", confirm=True)
    assert calls == []


def test_add_task_previews_then_posts_to_the_project(calls):
    out = json.loads(server.keka_add_task(PROJECT, " Review ", "desc"))
    assert out["sent"] is False and out["task"]["name"] == "Review" and calls == []

    server.keka_add_task(PROJECT, "Review", "desc", start_date="2026-12-09", confirm=True)
    post = _api(calls)[0]
    assert post.method == "POST" and post.url.path == f"/api/v1/psa/projects/{PROJECT}/tasks"
    assert json.loads(post.content) == {"projectId": PROJECT, "name": "Review", "description": "desc",
                                        "startDate": "2026-12-09T00:00:00Z"}


def test_add_task_refuses_an_empty_name_or_bad_project_id(calls):
    with pytest.raises(server.KekaError, match="name"):
        server.keka_add_task(PROJECT, "  ", confirm=True)
    with pytest.raises(server.KekaError, match="project_id"):
        server.keka_add_task("../x", "Review", confirm=True)
    assert calls == []


@pytest.fixture()
def timer(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "TIMER_FILE", tmp_path / "timer.json")
    return server.TIMER_FILE


def test_start_work_saves_the_start_and_refuses_a_second_start(calls, timer):
    server.keka_start_work("fix lock bug")

    assert json.loads(timer.read_text())["label"] == "fix lock bug"
    assert json.loads(server.keka_work_status())["tracking"] is True
    with pytest.raises(server.KekaError, match="Already tracking"):
        server.keka_start_work("another")


def test_finish_work_previews_then_creates_task_and_entry_and_clears_the_timer(calls, timer):
    timer.write_text(json.dumps({"label": "x", "started_at": "2026-12-09T09:30:00"}))

    out = json.loads(server.keka_finish_work(PROJECT, "Fix lock bug", "done", minutes=45))
    assert out["sent"] is False and calls == [] and timer.exists()

    server.keka_finish_work(PROJECT, "Fix lock bug", "done", minutes=45, confirm=True)
    task_post, entry_post = _api(calls)
    assert task_post.url.path == f"/api/v1/psa/projects/{PROJECT}/tasks"
    entry = json.loads(entry_post.content)[0]
    assert entry["taskId"] == TASK and entry["numberOfMinutes"] == 45
    assert entry["endTime"] - entry["startTime"] == 45 * 60_000
    assert not timer.exists()


def test_finish_work_retry_reuses_the_task_when_the_entry_failed(calls, timer):
    timer.write_text(json.dumps({"label": "x", "started_at": "2026-12-09T09:30:00", "task_id": TASK}))

    server.keka_finish_work(PROJECT, "Fix lock bug", minutes=45, confirm=True)

    assert [r.url.path.rsplit("/", 1)[-1] for r in _api(calls)] == ["timeentries"]


def test_finish_work_without_a_start_is_refused(calls, timer):
    with pytest.raises(server.KekaError, match="No work"):
        server.keka_finish_work(PROJECT, "x", confirm=True)


@pytest.mark.parametrize("minutes", [0, -5, 24 * 60 + 1])
def test_minutes_outside_one_day_are_refused(calls, minutes):
    with pytest.raises(server.KekaError, match="minutes"):
        server.keka_add_time_entry(PROJECT, TASK, minutes, "2026-12-09", confirm=True)
    assert calls == []


def test_an_id_that_is_not_a_guid_is_refused_before_it_reaches_a_url(calls):
    with pytest.raises(server.KekaError, match="project_id"):
        server.keka_list_tasks("../../hris/employees")
    assert calls == []


def test_a_missing_setting_names_the_variable(calls, monkeypatch):
    monkeypatch.delenv("KEKA_API_KEY")
    with pytest.raises(server.KekaError, match="KEKA_API_KEY"):
        server.keka_list_projects()


def test_the_sandbox_uses_the_demo_hosts(calls, monkeypatch):
    monkeypatch.setenv("KEKA_ENV", "kekademo")
    server.keka_list_projects()
    assert calls[0].url.host == "login.kekademo.com" and calls[1].url.host == "acme.kekademo.com"


def test_an_error_from_keka_is_raised_with_the_status(monkeypatch, calls):
    monkeypatch.setattr(server, "client", server.KekaClient(httpx.MockTransport(
        lambda r: httpx.Response(200, json={"access_token": "t", "expires_in": 60})
        if r.url.host.startswith("login.") else httpx.Response(403, text="forbidden"))))
    with pytest.raises(server.KekaError, match="HTTP 403"):
        server.keka_list_projects()


def test_invalid_client_names_the_environment_and_the_likely_cause(monkeypatch, calls):
    monkeypatch.setenv("KEKA_ENV", "kekademo")
    monkeypatch.setattr(server, "client", server.KekaClient(httpx.MockTransport(
        lambda r: httpx.Response(400, json={"error": "invalid_client"}))))
    with pytest.raises(server.KekaError) as e:
        server.keka_list_projects()
    assert "login.kekademo.com" in str(e.value) and "same Keka API key" in str(e.value)
