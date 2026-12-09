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
