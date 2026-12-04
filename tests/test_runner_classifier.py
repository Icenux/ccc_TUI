import json

from ccc.models import RunStatus
from ccc.runner import classify_output

SUCCESS_JSON = (
    '{"duration_api_ms":1395,"stop_reason":"end_turn",'
    '"session_id":"c972e605-eb63-410b-aa20-30c2e539337c",'
    '"total_cost_usd":0.088394,'
    '"usage":{"input_tokens":2,"cache_creation_input_tokens":21253,'
    '"cache_read_input_tokens":16690,"output_tokens":4},'
    '"is_error":false,"num_turns":1,"subtype":"success",'
    '"result":"OK","duration_ms":1760}'
)


def test_classify_success():
    result = classify_output(SUCCESS_JSON, "", 0)
    assert result.status == RunStatus.SUCCESS
    assert result.result_text == "OK"
    assert result.cost_usd == 0.088394
    assert result.input_tokens == 2
    assert result.output_tokens == 4
    assert result.session_id == "c972e605-eb63-410b-aa20-30c2e539337c"
    assert result.model_usage == {}  # no modelUsage field in this fixture


SUCCESS_JSON_WITH_MODEL_USAGE = (
    '{"session_id":"abc","total_cost_usd":0.088394,'
    '"usage":{"input_tokens":2,"output_tokens":4},'
    '"is_error":false,"num_turns":1,"result":"OK",'
    '"modelUsage":{"claude-sonnet-5":{"inputTokens":2,"outputTokens":4,'
    '"cacheReadInputTokens":16690,"cacheCreationInputTokens":21253,'
    '"costUSD":0.088394}}}'
)


def test_classify_success_captures_per_model_usage():
    result = classify_output(SUCCESS_JSON_WITH_MODEL_USAGE, "", 0)
    assert result.model_usage == {
        "claude-sonnet-5": {
            "input_tokens": 2,
            "output_tokens": 4,
            "cache_read_tokens": 16690,
            "cache_creation_tokens": 21253,
        }
    }


def test_classify_invalid_session_is_hard_error():
    result = classify_output(
        "",
        "No conversation found with session ID: 00000000-0000-0000-0000-000000000000",
        1,
    )
    assert result.status == RunStatus.ERROR
    assert "No conversation found" in result.error_text


def test_classify_rate_limit_from_stderr():
    result = classify_output(
        "",
        "Claude usage limit reached. Your limit will reset at 15:30.",
        1,
    )
    assert result.status == RunStatus.RATE_LIMITED


def test_classify_rate_limit_from_is_error_json():
    payload = (
        '{"is_error":true,"result":"You have hit your usage limit, resets at 09:00",'
        '"session_id":"abc"}'
    )
    result = classify_output(payload, "", 1)
    assert result.status == RunStatus.RATE_LIMITED


def test_classify_unparseable_stdout_is_error():
    result = classify_output("not json", "", 0)
    assert result.status == RunStatus.ERROR


def test_classify_generic_failure():
    result = classify_output("", "some tool crashed unexpectedly", 1)
    assert result.status == RunStatus.ERROR


# Captured verbatim from a real usage-limit hit in production on
# 2026-09-03 while running the ccc daemon (JSON on stdout,
# non-zero exit). Wording ("session limit", "resets 8:30pm" — no "at")
# did not match the original RATE_LIMIT_PATTERNS and was misclassified as
# a hard ERROR, incorrectly blocking the queue instead of scheduling a
# retry — this fixture locks in the fix (api_error_status 429 as the
# primary signal).
REAL_RATE_LIMIT_JSON = (
    '{"duration_api_ms":0,"stop_reason":"stop_sequence",'
    '"session_id":"19605e30-da93-4ce2-bcf9-cfd72ff918f5","total_cost_usd":0,'
    '"usage":{"input_tokens":0,"output_tokens":0},'
    '"is_error":true,"num_turns":1,"subtype":"success","api_error_status":429,'
    '"result":"You\'ve hit your session limit · resets 8:30pm (Europe/Prague)",'
    '"type":"result","duration_ms":683}'
)


def test_classify_real_rate_limit_payload_via_api_error_status():
    result = classify_output(REAL_RATE_LIMIT_JSON, "", 1)
    assert result.status == RunStatus.RATE_LIMITED
    assert "session limit" in result.error_text
    assert result.session_id == "19605e30-da93-4ce2-bcf9-cfd72ff918f5"


def test_classify_session_limit_wording_without_json():
    # same wording, but as if it only showed up on stderr with no JSON envelope
    result = classify_output("", "You've hit your session limit, resets 8:30pm", 1)
    assert result.status == RunStatus.RATE_LIMITED


# --- a run that could not reach the API (e.g. right after waking from hibernation) is tried again by itself --------

def test_a_connection_error_is_told_apart_from_other_errors():
    envelope = json.dumps({"is_error": True, "result": "API Error: Connection error.", "session_id": "s"})
    result = classify_output(envelope, "", 1)
    assert result.status == RunStatus.ERROR and result.connection_error
    assert classify_output("", "Error: read ECONNRESET", 1).connection_error
    assert classify_output("", "Request timed out.", 1).connection_error


def test_the_api_briefly_down_counts_as_a_connection_error():
    for status in (500, 529):
        envelope = json.dumps({"is_error": True, "api_error_status": status, "result": "API Error: Overloaded"})
        assert classify_output(envelope, "", 1).connection_error


def test_other_errors_limits_and_logins_are_no_connection_error():
    assert not classify_output(json.dumps({"is_error": True, "result": "tool crashed"}), "", 1).connection_error
    assert not classify_output("", "tool crashed", 1).connection_error
    limited = classify_output(json.dumps({"is_error": True, "api_error_status": 429, "result": "usage limit"}), "", 1)
    assert limited.status == RunStatus.RATE_LIMITED and not limited.connection_error
    login = classify_output(json.dumps({"is_error": True, "api_error_status": 401, "result": "Login expired"}), "", 1)
    assert login.login_expired and not login.connection_error


# --- only Claude Code's own error text says "limit": not the reply, not other fields of the envelope ---------------

def test_a_context_limit_is_not_a_usage_limit():
    envelope = json.dumps({"is_error": True, "result": "Context limit reached · /compact or /clear to continue",
                           "session_id": "s"})
    assert classify_output(envelope, "", 1).status == RunStatus.ERROR
    assert classify_output("", "Context limit reached", 1).status == RunStatus.ERROR


def test_a_successful_reply_about_limits_stays_a_success():
    envelope = json.dumps({"is_error": False, "session_id": "s",
                           "result": "The API rate limit resets at 15:00; the quota is 100 requests."})
    assert classify_output(envelope, "", 0).status == RunStatus.SUCCESS


def test_other_fields_of_a_failed_envelope_are_not_searched():
    envelope = json.dumps({
        "is_error": True, "subtype": "error_max_turns", "result": "Reached the maximum number of turns", "session_id": "s",
        "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "grep -r 'rate limit' . # quota resets 5pm"}}],
    })
    assert classify_output(envelope, "", 1).status == RunStatus.ERROR


def test_another_api_error_status_wins_over_the_wording():
    envelope = json.dumps({"is_error": True, "api_error_status": 400, "session_id": "s",
                           "result": "API Error: 400 the request mentions a rate limit and a quota"})
    assert classify_output(envelope, "", 1).status == RunStatus.ERROR


def test_limit_wordings_without_a_status_are_still_limits():
    for text in ("You've hit your 5-hour limit · resets 8pm (Europe/Prague)",
                 "You've hit your weekly limit · resets Mon 9am",
                 "Claude usage limit reached. Your limit will reset at 15:30.",
                 "Weekly limit reached · resets 9am",
                 "API Error: Rate limit exceeded"):
        envelope = json.dumps({"is_error": True, "result": text, "session_id": "s"})
        assert classify_output(envelope, "", 1).status == RunStatus.RATE_LIMITED, text
        assert classify_output("", text, 1).status == RunStatus.RATE_LIMITED, text


def test_json_that_is_no_envelope_is_an_error_not_a_crash():
    assert classify_output('"just a string"', "", 0).status == RunStatus.ERROR
