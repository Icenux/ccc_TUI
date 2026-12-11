"""Images in a conversation (Icenux/ccc_android#113): sent from the app, kept on the computer, named in the
message, read by Claude Code without a question, shown back in the app."""
import base64
import json
import urllib.error
import urllib.request
from http import HTTPStatus

import pytest

from ccc import api, images, managed_sessions, runner
from tests.test_api import _queue, projects, server, storage  # noqa: F401 (fixtures)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def test_only_real_images_are_kept():
    assert images.decode(_b64(PNG)) == PNG
    assert images.kind_of(JPEG) == ".jpg"
    for bad in ("", "not base64!", _b64(b"<html>not a picture</html>"), 7):
        with pytest.raises(images.ImageRefused):
            images.decode(bad)
    with pytest.raises(images.ImageRefused):
        images.decode(_b64(PNG + b"\x00" * images.MAX_BYTES))


def test_a_message_names_its_images_and_claude_may_read_them(storage, tmp_path):
    q = _queue(storage, tmp_path)
    assert images.launch_flags() == []  # no image yet: no folder handed to Claude Code
    result = api.Api(storage).send(q.id, {"text": "What is wrong here?", "images": [_b64(PNG), _b64(JPEG)]})
    [item] = storage.list_pending_items(q.id)
    assert item.prompt_text == result["text"]
    text, lines = result["text"].split("\n\n")
    assert text == "What is wrong here?"
    paths = [line.removeprefix("[Image: ").removesuffix("]") for line in lines.splitlines()]
    assert [open(p, "rb").read() for p in paths] == [PNG, JPEG]
    assert images.names_in(result["text"]) == [p.rsplit("/", 1)[1] for p in paths]
    assert images.launch_flags() == [f"--add-dir={images.folder()}"]
    assert images.launch_flags()[0] in runner.build_command("s", "hi", False, [])
    assert images.launch_flags()[0] in managed_sessions.build_interactive_command(storage.get_queue(q.id), False)


def test_an_image_alone_is_a_message_and_bad_ones_keep_nothing(storage, tmp_path):
    q = _queue(storage, tmp_path)
    endpoint = api.Api(storage)
    assert endpoint.send(q.id, {"images": [_b64(PNG)]})["text"].startswith("[Image: ")
    for body in ({"text": "", "images": []}, {"text": "x", "images": [_b64(PNG)] * 5},
                 {"text": "x", "images": [_b64(PNG), "nope"]}):
        with pytest.raises(api.ApiError) as refused:
            endpoint.send(q.id, body)
        assert refused.value.status == HTTPStatus.BAD_REQUEST
    assert len(list((images.folder() / str(q.id)).iterdir())) == 1  # the refused ones left no file


def test_deleting_the_conversation_deletes_its_images(storage, tmp_path):
    q = _queue(storage, tmp_path)
    api.Api(storage).send(q.id, {"images": [_b64(PNG)]})
    assert (images.folder() / str(q.id)).is_dir()
    storage.delete_queue(q.id)
    assert not (images.folder() / str(q.id)).exists()


def _get(url, token):
    request = urllib.request.Request(url)
    request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.headers["Content-Type"], response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers["Content-Type"], error.read()


def test_http_an_image_goes_there_and_back(server, storage, tmp_path):  # noqa: F811
    base, token = server
    q = _queue(storage, tmp_path)
    other = _queue(storage, tmp_path, "other", "s2")
    big = _b64(PNG + b"\x00" * 2_000_000)  # over the 1 MB of other requests
    request = urllib.request.Request(f"{base}/api/v1/conversations/{q.id}/messages", method="POST",
                                     data=json.dumps({"text": "look", "images": [big]}).encode())
    request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 201
        [name] = images.names_in(json.loads(response.read())["text"])
    status, kind, data = _get(f"{base}/api/v1/conversations/{q.id}/images/{name}", token)
    assert (status, kind) == (200, "image/png") and data == base64.b64decode(big)
    assert _get(f"{base}/api/v1/conversations/{other.id}/images/{name}", token)[0] == 404  # not its image
    assert _get(f"{base}/api/v1/conversations/{q.id}/images/..%2Fccc.db", token)[0] == 404


def test_pictures_of_the_transcript_are_shown_too(storage, tmp_path, projects):  # noqa: F811
    q = _queue(storage, tmp_path)
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _b64(PNG)}}
    lines = [
        {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "this one"}, picture]},
         "timestamp": "2026-10-21T10:00:00.000Z"},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": [picture]}]}, "timestamp": "2026-10-21T10:01:00.000Z"},
    ]
    (projects / "s1.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
    endpoint = api.Api(storage)
    shown = endpoint.messages(q.id)["messages"]
    assert [(m["kind"], m["images"]) for m in shown] == [("human", 1), ("tool_result", 1)]
    assert endpoint.transcript_image(q.id, 1, 0) == api.RawBody(PNG, "image/png")
    with pytest.raises(api.ApiError):
        endpoint.transcript_image(q.id, 1, 1)


def test_a_restricted_device_sends_images_only_to_its_own_conversations(storage, tmp_path):
    from ccc import device_rights
    from ccc.device_rights import Rights

    mine, theirs = _queue(storage, tmp_path, "mine", "m1"), _queue(storage, tmp_path, "theirs", "t1")
    helper = storage.add_device("Helper", "h" * 64)
    device_rights.save(storage, helper.id, Rights(True, (), (mine.id,), ("",), False))
    endpoint = api.Api(storage)
    query = {api.CALLER: str(helper.id)}
    assert endpoint.route("POST", f"/api/v1/conversations/{mine.id}/messages", query, {"images": [_b64(PNG)]})[0] == 201
    with pytest.raises(api.ApiError) as refused:
        endpoint.route("POST", f"/api/v1/conversations/{theirs.id}/messages", query, {"images": [_b64(PNG)]})
    assert refused.value.status == HTTPStatus.NOT_FOUND


