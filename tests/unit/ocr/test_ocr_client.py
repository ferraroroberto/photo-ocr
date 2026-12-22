"""Tests for src/ocr_client.py — mocked hub responses."""

from __future__ import annotations

import base64
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from src.ocr_client import (
    HUB_CLIENT_ID,
    ExtractPolicy,
    OcrClient,
    OcrError,
    _chunk_paths,
    _extract_text,
    _join_chunk_texts,
    chunk_count,
)


@pytest.fixture(autouse=True)
def _no_hub_backend_lookup(monkeypatch) -> None:
    """Keep unit tests off the live hub's `GET /v1/models`; the tests that
    exercise the model list stub the session's `get` themselves."""
    monkeypatch.setattr(OcrClient, "_hub_models", lambda self, model: None)


def _mock_response(json_body: dict, status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.text = str(json_body)
    resp.json.return_value = json_body
    return resp


def test_extract_returns_text(tmp_path: Path, jpeg_bytes: bytes) -> None:
    photo = tmp_path / "01.jpg"
    photo.write_bytes(jpeg_bytes)

    client = OcrClient(base_url="http://127.0.0.1:8000")
    with patch.object(
        client._session,
        "post",
        return_value=_mock_response(
            {"content": [{"type": "text", "text": "Hello world"}]}
        ),
    ) as mock_post:
        result = client.extract(
            image_paths=[photo],
            model="gemini_flash",
            system="dummy system",
        )
    assert result.extracted_text == "Hello world"
    assert result.model == "gemini_flash"
    mock_post.assert_called_once()
    # Payload uses Anthropic shape with image content blocks.
    sent = mock_post.call_args.kwargs["json"]
    assert sent["model"] == "gemini_flash"
    assert sent["system"] == "dummy system"
    assert sent["messages"][0]["content"][0]["type"] == "image"
    # Archive payload strips base64 image data and stores filenames only.
    assert "images" in result.request_payload
    assert result.request_payload["images"] == ["01.jpg"]
    assert "data" not in str(result.request_payload)


def test_chunk_paths_uses_one_photo_overlap() -> None:
    photos = [Path(f"{i:02d}.jpg") for i in range(1, 51)]
    assert _chunk_paths(photos[:1], chunk_size=4) == [photos[:1]]
    assert _chunk_paths(photos[:4], chunk_size=4) == [photos[:4]]
    assert _chunk_paths(photos[:5], chunk_size=4) == [photos[:4], photos[3:5]]
    assert _chunk_paths(photos[:14], chunk_size=4) == [
        photos[0:4],
        photos[3:7],
        photos[6:10],
        photos[9:13],
        photos[12:14],
    ]
    assert len(_chunk_paths(photos, chunk_size=4)) == 17


def test_chunk_count_matches_chunk_paths() -> None:
    # The progress-bar prediction must equal the real number of hub calls
    # for every photo count / chunk size — they share DEFAULT_CHUNK_OVERLAP
    # so they can never silently desync.
    photos = [Path(f"{i:02d}.jpg") for i in range(1, 51)]
    assert chunk_count(0, 4) == 0
    for chunk_size in (1, 2, 3, 4, 7):
        for n in range(1, len(photos) + 1):
            assert chunk_count(n, chunk_size) == len(
                _chunk_paths(photos[:n], chunk_size=chunk_size)
            ), f"desync at n={n} chunk_size={chunk_size}"


def test_extract_chunks_large_take_and_dedups_seam(
    tmp_path: Path, jpeg_bytes: bytes
) -> None:
    photos = []
    for idx in range(1, 6):
        photo = tmp_path / f"{idx:02d}.jpg"
        photo.write_bytes(jpeg_bytes)
        photos.append(photo)

    client = OcrClient(base_url="http://127.0.0.1:8000")
    responses = [
        _mock_response(
            {"content": [{"type": "text", "text": "alpha\nshared line"}]}
        ),
        _mock_response(
            {"content": [{"type": "text", "text": "shared line\nomega"}]}
        ),
    ]
    progress = []
    with patch.object(client._session, "post", side_effect=responses) as mock_post:
        result = client.extract(
            image_paths=photos,
            model="gemini_flash",
            system="dummy system",
            chunk_size=4,
            progress_callback=lambda done, total: progress.append((done, total)),
            # One worker so the canned responses map to units in order.
            policy=ExtractPolicy(concurrency=1),
        )

    assert result.extracted_text == "alpha\nshared line\nomega"
    assert mock_post.call_count == 2
    first_payload = mock_post.call_args_list[0].kwargs["json"]
    second_payload = mock_post.call_args_list[1].kwargs["json"]
    assert len(first_payload["messages"][0]["content"]) == 4
    assert len(second_payload["messages"][0]["content"]) == 2
    assert result.request_payload["chunks"] == [
        {"index": 1, "images": ["01.jpg", "02.jpg", "03.jpg", "04.jpg"]},
        {"index": 2, "images": ["04.jpg", "05.jpg"]},
    ]
    assert result.response_payload["merge"]["llm_stitch_call"] is False
    assert progress == [(1, 2), (2, 2)]


def test_join_chunk_texts_fuzzy_dedups_boundary() -> None:
    assert (
        _join_chunk_texts(
            [
                "first line\nInvoice total: EUR 12.50",
                "Invoice total:  EUR 12.50\nlast line",
            ]
        )
        == "first line\nInvoice total: EUR 12.50\nlast line"
    )


def test_extract_hub_unreachable_wraps_error(tmp_path: Path, jpeg_bytes: bytes) -> None:
    photo = tmp_path / "01.jpg"
    photo.write_bytes(jpeg_bytes)
    client = OcrClient(base_url="http://127.0.0.1:8000")
    with patch.object(
        client._session,
        "post",
        side_effect=requests.ConnectionError("nope"),
    ):
        with pytest.raises(OcrError, match="could not reach LLM hub"):
            client.extract([photo], model="gemini_flash", system="x")


def test_extract_non_200_wraps_error(tmp_path: Path, jpeg_bytes: bytes) -> None:
    photo = tmp_path / "01.jpg"
    photo.write_bytes(jpeg_bytes)
    client = OcrClient(base_url="http://127.0.0.1:8000")
    bad = _mock_response({"detail": "bad model"}, status_code=400)
    with patch.object(client._session, "post", return_value=bad):
        with pytest.raises(OcrError, match="hub returned 400"):
            client.extract([photo], model="bogus", system="x")


def test_extract_rejects_empty_image_list() -> None:
    client = OcrClient()
    with pytest.raises(OcrError, match="no images"):
        client.extract([], model="gemini_flash", system="x")


def test_extract_detects_truncated_reasoning(tmp_path: Path, jpeg_bytes: bytes) -> None:
    photo = tmp_path / "01.jpg"
    photo.write_bytes(jpeg_bytes)
    client = OcrClient()
    body = {
        "content": [{"type": "text", "text": "<think>still thinking"}],
        "stop_reason": "max_tokens",
    }
    with patch.object(client._session, "post", return_value=_mock_response(body)):
        with pytest.raises(OcrError, match="token budget"):
            client.extract([photo], model="thinky_model", system="x")


def test_extract_text_strips_think_blocks() -> None:
    body = {
        "content": [
            {"type": "text", "text": "<think>noise</think>real answer"}
        ]
    }
    assert _extract_text(body) == "real answer"


def test_extract_text_handles_no_content() -> None:
    assert _extract_text({}) == ""
    assert _extract_text({"content": None}) == ""
    assert _extract_text({"content": []}) == ""


def test_is_reachable_returns_false_on_failure() -> None:
    client = OcrClient()
    with patch.object(
        client._session, "get", side_effect=requests.ConnectionError()
    ):
        assert client.is_reachable() is False


def test_is_reachable_returns_true_on_200() -> None:
    client = OcrClient()
    ok = MagicMock()
    ok.status_code = 200
    with patch.object(client._session, "get", return_value=ok):
        assert client.is_reachable() is True


# ---------------------------------------------------- long takes (#166)


def _numbered_photos(tmp_path: Path, count: int) -> list:
    """Photos whose bytes carry their number, so a stub can answer per photo."""
    photos = []
    for idx in range(1, count + 1):
        photo = tmp_path / f"{idx:02d}.jpg"
        photo.write_bytes(f"photo-{idx}".encode("ascii"))
        photos.append(photo)
    return photos


def _photo_numbers(payload: dict) -> list:
    return [
        int(base64.b64decode(block["source"]["data"]).decode("ascii").split("-")[1])
        for block in payload["messages"][0]["content"]
    ]


def _page_reply(payload: dict) -> MagicMock:
    text = "\n".join(f"page {n}" for n in _photo_numbers(payload))
    return _mock_response({"content": [{"type": "text", "text": text}]})


def test_timed_out_unit_is_retried_once(tmp_path: Path) -> None:
    photos = _numbered_photos(tmp_path, 3)
    calls = []

    def hub(url, json, timeout, headers):  # noqa: A002 — mirrors requests kwargs
        calls.append(_photo_numbers(json))
        if _photo_numbers(json) == [2] and calls.count([2]) == 1:
            raise requests.ReadTimeout("read timed out")
        return _page_reply(json)

    client = OcrClient()
    with patch.object(client._session, "post", side_effect=hub):
        result = client.extract(photos, model="gemini_flash", system="x", chunk_size=1)

    assert result.extracted_text == "page 1\npage 2\npage 3"
    assert result.missing_photos == []
    assert calls.count([2]) == 2


def test_unit_still_failing_after_retry_returns_partial_text(tmp_path: Path) -> None:
    photos = _numbered_photos(tmp_path, 3)

    def hub(url, json, timeout, headers):  # noqa: A002
        if _photo_numbers(json) == [2]:
            raise requests.ReadTimeout("read timed out")
        return _page_reply(json)

    client = OcrClient()
    with patch.object(client._session, "post", side_effect=hub):
        result = client.extract(photos, model="gemini_flash", system="x", chunk_size=1)

    assert result.missing_photos == ["02.jpg"]
    assert result.extracted_text == (
        "page 1\n[missing: photo 2 (02.jpg) could not be read]\npage 3"
    )
    failed = [c for c in result.response_payload["chunks"] if "error" in c]
    assert [c["index"] for c in failed] == [2]
    assert "still working" in failed[0]["error"]


def test_retry_uses_fallback_model(tmp_path: Path) -> None:
    photos = _numbered_photos(tmp_path, 2)
    models = []

    def hub(url, json, timeout, headers):  # noqa: A002
        models.append((_photo_numbers(json), json["model"]))
        if json["model"] == "gemini_flash" and _photo_numbers(json) == [1]:
            raise requests.ReadTimeout("read timed out")
        return _page_reply(json)

    client = OcrClient()
    with patch.object(client._session, "post", side_effect=hub):
        result = client.extract(
            photos, model="gemini_flash", system="x", chunk_size=1,
            policy=ExtractPolicy(fallback_model="claude_sonnet"),
        )

    assert result.extracted_text == "page 1\npage 2"
    assert ([1], "claude_sonnet") in models
    assert ([2], "claude_sonnet") not in models


def test_every_unit_failing_raises(tmp_path: Path) -> None:
    photos = _numbered_photos(tmp_path, 3)
    client = OcrClient()
    with patch.object(
        client._session, "post", side_effect=requests.ReadTimeout("slow")
    ):
        with pytest.raises(OcrError, match="still working"):
            client.extract(photos, model="gemini_flash", system="x", chunk_size=1)


def test_hub_down_and_hub_slow_have_distinct_messages(tmp_path: Path) -> None:
    photos = _numbered_photos(tmp_path, 1)
    client = OcrClient()
    with patch.object(
        client._session, "post", side_effect=requests.ConnectionError("refused")
    ):
        with pytest.raises(OcrError, match="could not reach LLM hub") as down:
            client.extract(photos, model="gemini_flash", system="x")
    with patch.object(
        client._session, "post", side_effect=requests.ReadTimeout("slow")
    ):
        with pytest.raises(OcrError, match="still working on photos 01.jpg") as slow:
            client.extract(
                photos, model="gemini_flash", system="x",
                policy=ExtractPolicy(request_timeout_s=42),
            )
    assert "after the 42s request timeout" in str(slow.value)
    assert "still working" not in str(down.value)


def test_exhausted_run_budget_names_unread_photos(tmp_path: Path) -> None:
    photos = _numbered_photos(tmp_path, 2)
    client = OcrClient()
    with patch.object(client._session, "post") as mock_post:
        with pytest.raises(OcrError, match="run budget of 0s ran out"):
            client.extract(
                photos, model="gemini_flash", system="x", chunk_size=1,
                policy=ExtractPolicy(run_budget_s=0),
            )
    mock_post.assert_not_called()


def test_units_run_in_parallel_and_join_in_sequence_order(tmp_path: Path) -> None:
    photos = _numbered_photos(tmp_path, 4)
    # Every unit waits until all four are in flight: a serial run would
    # break the barrier instead of passing it.
    barrier = threading.Barrier(4, timeout=5)

    def hub(url, json, timeout, headers):  # noqa: A002
        barrier.wait()
        if _photo_numbers(json) == [1]:
            time.sleep(0.05)  # the first photo finishes last
        return _page_reply(json)

    progress = []
    client = OcrClient()
    with patch.object(client._session, "post", side_effect=hub):
        result = client.extract(
            photos, model="gemini_flash", system="x", chunk_size=1,
            progress_callback=lambda done, total: progress.append((done, total)),
            policy=ExtractPolicy(concurrency=4),
        )

    assert result.extracted_text == "page 1\npage 2\npage 3\npage 4"
    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]


def test_serialized_backend_runs_units_one_at_a_time(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.undo()  # use the real model list lookup, stubbed below
    photos = _numbered_photos(tmp_path, 3)
    models = MagicMock(status_code=200)
    models.json.return_value = {
        "data": [{"id": "gemini_flash", "backend": "gemini"}]
    }
    in_flight = []
    peak = []

    def hub(url, json, timeout, headers):  # noqa: A002
        in_flight.append(1)
        peak.append(len(in_flight))
        time.sleep(0.02)
        in_flight.pop()
        return _page_reply(json)

    client = OcrClient()
    with patch.object(client._session, "get", return_value=models), patch.object(
        client._session, "post", side_effect=hub
    ):
        result = client.extract(
            photos, model="gemini_flash", system="x", chunk_size=1,
            policy=ExtractPolicy(concurrency=4),
        )

    assert result.request_payload["concurrency"] == 1
    assert max(peak) == 1
    assert result.extracted_text == "page 1\npage 2\npage 3"


# ------------------------------------------------------------ hub requests


def _hub_listing(*model_ids: str) -> MagicMock:
    listing = MagicMock(status_code=200)
    listing.json.return_value = {
        "data": [{"id": m, "backend": "claude"} for m in model_ids]
    }
    return listing


def test_every_extraction_request_names_the_caller(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.undo()
    photos = _numbered_photos(tmp_path, 2)
    client = OcrClient()
    with patch.object(
        client._session, "get", return_value=_hub_listing("claude_opus")
    ) as get, patch.object(
        client._session, "post", side_effect=lambda url, json, **_: _page_reply(json)
    ) as post:
        client.extract(photos, model="claude_opus", system="x", chunk_size=1)

    sent = get.call_args_list + post.call_args_list
    assert get.called and post.call_count == 2
    assert {c.kwargs["headers"]["X-Client-Id"] for c in sent} == {HUB_CLIENT_ID}


def test_unserved_model_is_not_called(tmp_path: Path, monkeypatch, caplog) -> None:
    monkeypatch.undo()
    photos = _numbered_photos(tmp_path, 2)
    client = OcrClient()
    with patch.object(
        client._session, "get", return_value=_hub_listing("claude_sonnet")
    ), patch.object(client._session, "post") as post:
        with pytest.raises(OcrError, match="does not serve model gemini_flash"):
            client.extract(photos, model="gemini_flash", system="x", chunk_size=1)

    post.assert_not_called()
    skipped = [r.message for r in caplog.records if "does not serve" in r.message]
    assert len(skipped) == 1
    assert HUB_CLIENT_ID in skipped[0]


def test_unserved_model_leaves_the_fallback_to_read(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.undo()
    photos = _numbered_photos(tmp_path, 2)
    models = []

    def hub(url, json, **_):
        models.append(json["model"])
        return _page_reply(json)

    client = OcrClient()
    with patch.object(
        client._session, "get", return_value=_hub_listing("claude_sonnet")
    ), patch.object(client._session, "post", side_effect=hub):
        result = client.extract(
            photos, model="gemini_flash", system="x", chunk_size=1,
            policy=ExtractPolicy(fallback_model="claude_sonnet"),
        )

    assert models == ["claude_sonnet", "claude_sonnet"]
    assert result.extracted_text == "page 1\npage 2"


# ------------------------------------------------------- retry_missing (#168)


def _partial_take(tmp_path: Path, count: int = 3, failing: tuple = (2,)):
    """Run an extract where the ``failing`` photos never read; return the
    pieces a retry needs (photos, the client, the first result)."""
    photos = _numbered_photos(tmp_path, count)

    def hub(url, json, timeout, headers):  # noqa: A002
        if _photo_numbers(json)[0] in failing:
            raise requests.ReadTimeout("read timed out")
        return _page_reply(json)

    client = OcrClient()
    with patch.object(client._session, "post", side_effect=hub):
        first = client.extract(photos, model="gemini_flash", system="x", chunk_size=1)
    assert first.missing_photos == [f"{n:02d}.jpg" for n in failing]
    return photos, client, first


def test_retry_missing_calls_hub_only_for_the_missing_unit(tmp_path: Path) -> None:
    photos, client, first = _partial_take(tmp_path)
    calls = []

    def hub(url, json, timeout, headers):  # noqa: A002
        calls.append(_photo_numbers(json))
        return _page_reply(json)

    with patch.object(client._session, "post", side_effect=hub):
        result = client.retry_missing(
            photos, first.request_payload, first.response_payload, system="x"
        )

    assert calls == [[2]]
    assert result.extracted_text == "page 1\npage 2\npage 3"
    assert result.missing_photos == []
    assert result.response_payload["missing_photos"] == []
    assert [c["index"] for c in result.response_payload["chunks"]] == [1, 2, 3]
    assert all("response" in c for c in result.response_payload["chunks"])


def test_retry_missing_still_failing_raises_after_only_the_missing_unit(
    tmp_path: Path,
) -> None:
    photos, client, first = _partial_take(tmp_path)
    calls = []

    def hub(url, json, timeout, headers):  # noqa: A002
        calls.append(_photo_numbers(json))
        raise requests.ReadTimeout("read timed out")

    with patch.object(client._session, "post", side_effect=hub):
        with pytest.raises(OcrError, match="still working"):
            client.retry_missing(
                photos, first.request_payload, first.response_payload, system="x"
            )

    assert set(map(tuple, calls)) == {(2,)}


def test_retry_missing_keeps_progress_when_one_of_two_recovers(tmp_path: Path) -> None:
    photos, client, first = _partial_take(tmp_path, count=4, failing=(2, 3))

    def photo_three_hangs(url, json, timeout, headers):  # noqa: A002
        if _photo_numbers(json) == [3]:
            raise requests.ReadTimeout("read timed out")
        return _page_reply(json)

    with patch.object(client._session, "post", side_effect=photo_three_hangs):
        result = client.retry_missing(
            photos, first.request_payload, first.response_payload, system="x"
        )

    assert result.missing_photos == ["03.jpg"]
    assert result.extracted_text == (
        "page 1\npage 2\n[missing: photo 3 (03.jpg) could not be read]\npage 4"
    )


def test_retry_missing_rejects_an_archive_without_unit_entries(tmp_path: Path) -> None:
    photos = _numbered_photos(tmp_path, 2)
    client = OcrClient()
    with pytest.raises(OcrError, match="Redo"):
        client.retry_missing(
            photos,
            {"model": "gemini_flash", "images": ["01.jpg"]},
            {"content": [{"type": "text", "text": "x"}]},
            system="x",
        )
