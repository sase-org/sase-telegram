"""Tests for outbound logic."""

from __future__ import annotations

import argparse
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from sase.notifications.models import Notification
from sase_telegram.outbound import (
    clear_partial_delivery,
    get_unsent_notifications,
    mark_sent,
    partial_delivery_start,
    record_partial_delivery,
)
from sase_telegram.scripts.sase_tg_outbound import (
    _append_diff_to_markdown,
    _audio_size_exceeds_limit,
    _is_animation_file,
    _is_audio_file,
    _is_diff_file,
    _is_image_file,
    _is_pdf_file,
    _is_video_file,
    _make_response_only_file,
    _prepend_commit_message_to_markdown,
    _read_audio_metadata,
    _run_outbound,
)

LAST_SENT_TEST_FILE = Path("/tmp/test_last_sent_ts")


@pytest.fixture(autouse=True)
def _patch_last_sent_file():
    """Use a temp file for tests."""
    with patch("sase_telegram.outbound.LAST_SENT_FILE", LAST_SENT_TEST_FILE):
        yield
    if LAST_SENT_TEST_FILE.exists():
        LAST_SENT_TEST_FILE.unlink()


def _make_notification(
    id: str = "abcd1234-0000-0000-0000-000000000000",
    timestamp: str | None = None,
    read: bool = False,
    dismissed: bool = False,
    silent: bool = False,
    muted: bool = False,
    resurfaced_at: str | None = None,
) -> Notification:
    if timestamp is None:
        timestamp = datetime.now(UTC).isoformat()
    notification = Notification(
        id=id,
        timestamp=timestamp,
        sender="test",
        notes=["test note"],
        read=read,
        dismissed=dismissed,
        silent=silent,
        muted=muted,
    )
    if resurfaced_at is not None:
        notification.resurfaced_at = resurfaced_at  # type: ignore[attr-defined]
    return notification


def _cursor_payload() -> dict[str, object]:
    return json.loads(LAST_SENT_TEST_FILE.read_text(encoding="utf-8"))


class TestGetUnsentNotifications:
    @patch("sase_telegram.outbound._read_current_notification_snapshot")
    def test_no_file_returns_empty_and_initializes(self, mock_load):
        """First run: no last_sent file, returns empty and creates file."""
        assert not LAST_SENT_TEST_FILE.exists()
        result = get_unsent_notifications()
        assert result == []
        assert LAST_SENT_TEST_FILE.exists()
        assert _cursor_payload()["version"] == 2
        mock_load.assert_not_called()

    @patch("sase_telegram.outbound._read_current_notification_snapshot")
    def test_filters_correctly(self, mock_load):
        """Returns unread notifications newer than last sent (including dismissed)."""
        old_ts = datetime(2024, 1, 1, tzinfo=UTC).isoformat()
        new_ts = datetime(2025, 6, 1, tzinfo=UTC).isoformat()

        # Set last_sent to midpoint
        midpoint = datetime(2025, 1, 1, tzinfo=UTC).timestamp()
        LAST_SENT_TEST_FILE.parent.mkdir(parents=True, exist_ok=True)
        LAST_SENT_TEST_FILE.write_text(str(midpoint))

        n_old = _make_notification(
            id="old00000-0000-0000-0000-000000000000", timestamp=old_ts
        )
        n_new = _make_notification(
            id="new00000-0000-0000-0000-000000000000", timestamp=new_ts
        )
        n_read = _make_notification(
            id="read0000-0000-0000-0000-000000000000", timestamp=new_ts, read=True
        )
        # Dismissed notifications should still be sent. TUI dismissal is a UI
        # cleanup action, not a notification-read signal.
        n_dismissed = _make_notification(
            id="dism0000-0000-0000-0000-000000000000", timestamp=new_ts, dismissed=True
        )
        mock_load.return_value = [n_old, n_new, n_read, n_dismissed]

        result = get_unsent_notifications()
        assert len(result) == 2
        result_ids = {r.id for r in result}
        assert "new00000-0000-0000-0000-000000000000" in result_ids
        assert "dism0000-0000-0000-0000-000000000000" in result_ids

    @patch("sase_telegram.outbound._read_current_notification_snapshot")
    def test_filters_silent_notifications(self, mock_load):
        """Silent notifications are excluded even if unread and new."""
        new_ts = datetime(2025, 6, 1, tzinfo=UTC).isoformat()

        midpoint = datetime(2025, 1, 1, tzinfo=UTC).timestamp()
        LAST_SENT_TEST_FILE.parent.mkdir(parents=True, exist_ok=True)
        LAST_SENT_TEST_FILE.write_text(str(midpoint))

        n_normal = _make_notification(
            id="norm0000-0000-0000-0000-000000000000", timestamp=new_ts
        )
        n_silent = _make_notification(
            id="sil00000-0000-0000-0000-000000000000",
            timestamp=new_ts,
            silent=True,
        )
        mock_load.return_value = [n_normal, n_silent]

        result = get_unsent_notifications()
        assert len(result) == 1
        assert result[0].id == "norm0000-0000-0000-0000-000000000000"


class TestMarkSent:
    def test_writes_timestamp(self):
        """Verify high-water mark is written to latest notification timestamp."""
        LAST_SENT_TEST_FILE.parent.mkdir(parents=True, exist_ok=True)
        ts1 = datetime(2025, 6, 1, tzinfo=UTC).isoformat()
        ts2 = datetime(2025, 7, 1, tzinfo=UTC).isoformat()
        n1 = _make_notification(
            id="n1000000-0000-0000-0000-000000000000", timestamp=ts1
        )
        n2 = _make_notification(
            id="n2000000-0000-0000-0000-000000000000", timestamp=ts2
        )

        mark_sent([n1, n2])

        payload = _cursor_payload()
        written = datetime.fromisoformat(str(payload["activity_at"])).timestamp()
        expected = datetime.fromisoformat(ts2).timestamp()
        assert written == pytest.approx(expected, abs=1.0)
        assert payload["id"] == n2.id

    def test_empty_list_noop(self):
        """mark_sent with empty list doesn't create the file."""
        mark_sent([])
        assert not LAST_SENT_TEST_FILE.exists()


def test_resurfaced_generation_and_equal_timestamp_ids_use_activity_cursor() -> None:
    original = datetime(2025, 1, 1, tzinfo=UTC).isoformat()
    activity = datetime(2025, 7, 1, tzinfo=UTC).isoformat()
    LAST_SENT_TEST_FILE.write_text(
        str(datetime(2025, 6, 1, tzinfo=UTC).timestamp()),
        encoding="utf-8",
    )
    rows = [
        _make_notification(id="b-row", timestamp=original, resurfaced_at=activity),
        _make_notification(id="a-row", timestamp=original, resurfaced_at=activity),
        _make_notification(id="muted-row", timestamp=activity, muted=True),
    ]

    with patch(
        "sase_telegram.outbound._read_current_notification_snapshot",
        return_value=SimpleNamespace(notifications=rows),
    ) as read_snapshot:
        unsent = get_unsent_notifications()

    read_snapshot.assert_called_once_with()
    assert [notification.id for notification in unsent] == ["a-row", "b-row"]
    assert _cursor_payload()["version"] == 2

    mark_sent([unsent[0]])
    with patch(
        "sase_telegram.outbound._read_current_notification_snapshot",
        return_value=SimpleNamespace(notifications=rows),
    ):
        assert [notification.id for notification in get_unsent_notifications()] == [
            "b-row"
        ]


class TestIsDiffFile:
    def test_diff_extension(self):
        assert _is_diff_file("/path/to/changes.diff")

    def test_non_diff_extension(self):
        assert not _is_diff_file("/path/to/file.md")
        assert not _is_diff_file("/path/to/file.pdf")

    def test_case_insensitive(self):
        assert _is_diff_file("/path/to/file.DIFF")


class TestDisplayFilenames:
    def test_make_response_only_file_humanizes_chat_stem(self) -> None:
        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.extract_response_from_chat_file",
                return_value="Done.",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.display_safe_stem",
                return_value="sase-ace_run-260707_011513",
            ) as display_safe_stem,
        ):
            response_file, response = _make_response_only_file(
                "/tmp/chats/gh_sase_org__sase-ace_run-260707_011513.md"
            )

        assert response == "Done."
        assert response_file is not None
        try:
            assert response_file.name.startswith("response-sase-ace_run-260707_011513-")
            display_safe_stem.assert_called_once_with(
                "gh_sase_org__sase-ace_run-260707_011513"
            )
        finally:
            response_file.unlink(missing_ok=True)


class TestIsImageFile:
    def test_known_extensions(self):
        assert _is_image_file("/path/to/file.jpg")
        assert _is_image_file("/path/to/file.jpeg")
        assert _is_image_file("/path/to/file.png")
        assert _is_image_file("/path/to/file.webp")

    def test_non_image_extension(self):
        assert not _is_image_file("/path/to/file.gif")
        assert not _is_image_file("/path/to/file.md")
        assert not _is_image_file("/path/to/file.diff")


class TestIsAnimationFile:
    def test_gif_extension(self):
        assert _is_animation_file("/path/to/file.gif")
        assert _is_animation_file("/path/to/file.GIF")

    def test_non_animation_extension(self):
        assert not _is_animation_file("/path/to/file.png")
        assert not _is_animation_file("/path/to/file.mp4")


class TestIsVideoFile:
    def test_known_extensions(self):
        assert _is_video_file("/path/to/file.mp4")
        assert _is_video_file("/path/to/file.m4v")
        assert _is_video_file("/path/to/file.mov")
        assert _is_video_file("/path/to/file.webm")

    def test_case_insensitive(self):
        assert _is_video_file("/path/to/file.MP4")

    def test_non_video_extension(self):
        assert not _is_video_file("/path/to/file.gif")
        assert not _is_video_file("/path/to/file.pdf")


class TestIsAudioFile:
    def test_known_extensions(self):
        assert _is_audio_file("/path/to/episode.mp3")
        assert _is_audio_file("/path/to/episode.m4a")

    def test_case_insensitive(self):
        assert _is_audio_file("/path/to/episode.MP3")
        assert _is_audio_file("/path/to/episode.M4A")

    def test_non_audio_extension(self):
        assert not _is_audio_file("/path/to/file.mp4")
        assert not _is_audio_file("/path/to/file.pdf")
        assert not _is_audio_file("/path/to/file.wav")


class TestReadAudioMetadata:
    def test_reads_id3_title_and_performer(self, tmp_path: Path) -> None:
        mutagen_id3 = pytest.importorskip("mutagen.id3")
        mp3_path = tmp_path / "episode.mp3"
        mp3_path.write_bytes(b"\x00")
        tags = mutagen_id3.ID3()
        tags.add(mutagen_id3.TIT2(encoding=3, text="Episode Title"))
        tags.add(mutagen_id3.TPE1(encoding=3, text="Narrator"))
        tags.save(str(mp3_path))

        assert _read_audio_metadata(str(mp3_path)) == (
            "Episode Title",
            "Narrator",
            None,
        )

    def test_missing_file_returns_nones(self, tmp_path: Path) -> None:
        assert _read_audio_metadata(str(tmp_path / "nope.mp3")) == (None, None, None)

    def test_garbage_file_returns_nones(self, tmp_path: Path) -> None:
        pytest.importorskip("mutagen")
        junk = tmp_path / "junk.mp3"
        junk.write_bytes(b"not audio at all")
        assert _read_audio_metadata(str(junk)) == (None, None, None)

    def test_size_limit_boundary(self, tmp_path: Path) -> None:
        small = tmp_path / "small.mp3"
        small.write_bytes(b"\x00" * 16)
        assert _audio_size_exceeds_limit(str(small)) is False
        assert _audio_size_exceeds_limit(str(tmp_path / "missing.mp3")) is None


class TestIsPdfFile:
    def test_pdf_extension(self):
        assert _is_pdf_file("/path/to/report.pdf")

    def test_case_insensitive(self):
        assert _is_pdf_file("/path/to/report.PDF")

    def test_non_pdf_extension(self):
        assert not _is_pdf_file("/path/to/report.md")


class TestAppendDiffToMarkdown:
    def test_appends_diff_content(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as resp:
            resp.write("# Response\n\nSome content.")

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".diff", delete=False
        ) as diff:
            diff.write("diff --git a/foo.py b/foo.py\n-old\n+new\n")

        _append_diff_to_markdown(Path(resp.name), [diff.name])

        result = Path(resp.name).read_text()
        assert "## Changes" in result
        assert "```diff" in result
        assert "-old" in result
        assert "+new" in result

        Path(resp.name).unlink()
        Path(diff.name).unlink()

    def test_skips_empty_diff(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as resp:
            resp.write("Response content.")

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".diff", delete=False
        ) as diff:
            diff.write("")

        _append_diff_to_markdown(Path(resp.name), [diff.name])

        result = Path(resp.name).read_text()
        assert "Diff" not in result

        Path(resp.name).unlink()
        Path(diff.name).unlink()

    def test_skips_nonexistent_diff(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as resp:
            resp.write("Response content.")

        _append_diff_to_markdown(Path(resp.name), ["/nonexistent/file.diff"])

        result = Path(resp.name).read_text()
        assert result == "Response content."

        Path(resp.name).unlink()


class TestPrependCommitMessageToMarkdown:
    def test_appends_full_multiline_message(self, tmp_path: Path):
        response = tmp_path / "response.md"
        response.write_text("# Response\n\nDone.", encoding="utf-8")
        commit_message = "feat: add report\n\nBody line one.\n\nBody line two.\n"

        _prepend_commit_message_to_markdown(response, commit_message)

        result = response.read_text(encoding="utf-8")
        assert "## Commit Message" in result
        assert "```text\n" in result
        assert commit_message in result

    def test_uses_fence_longer_than_commit_message_backticks(self, tmp_path: Path):
        response = tmp_path / "response.md"
        response.write_text("# Response\n\nDone.", encoding="utf-8")
        commit_message = "feat: add fenced body\n\n```python\nprint('x')\n```\n````"

        _prepend_commit_message_to_markdown(response, commit_message)

        result = response.read_text(encoding="utf-8")
        lines = result.splitlines()
        assert "`````text" in lines
        assert lines[-1] == "`````"
        assert commit_message in result


class TestRunOutboundAttachments:
    def test_workflow_complete_pdf_sends_document_without_conversion(self):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as pdf:
            pdf.write(b"%PDF-1.4\n")
            pdf_path = pdf.name

        notification = Notification(
            id="pdf00000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: pdf-update"],
            files=[pdf_path],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.send_photo") as send_photo,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        send_document.assert_called_once_with("chat-1", pdf_path)
        send_photo.assert_not_called()
        md_to_pdf.assert_not_called()

        Path(pdf_path).unlink()

    @pytest.mark.parametrize(
        "original_plan_file",
        [None, "", "   ", "/", ".", "bad\x00plan.md"],
        ids=["missing", "empty", "blank", "root", "dot", "control-character"],
    )
    def test_plan_pdf_with_unusable_original_name_uses_generated_filename(
        self,
        tmp_path: Path,
        original_plan_file: str | None,
    ) -> None:
        plan_path = tmp_path / "plan.md"
        plan_path.write_text("# Plan\n", encoding="utf-8")
        pdf_path = tmp_path / "plan.pdf"
        pdf_path.write_bytes(b"%PDF-1.4\n")
        action_data = {}
        if original_plan_file is not None:
            action_data["original_plan_file"] = original_plan_file
        notification = Notification(
            id="plan0000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="plan",
            notes=["Plan ready for review"],
            files=[str(plan_path)],
            action="PlanApproval",
            action_data=action_data,
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.format_notification",
                return_value=("Plan review", None, [str(plan_path)]),
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch("sase_telegram.scripts.sase_tg_outbound.pending_actions.add"),
            patch("sase_telegram.scripts.sase_tg_outbound._register_shared_transport"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.md_to_pdf",
                return_value=str(pdf_path),
            ) as md_to_pdf,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        md_to_pdf.assert_called_once_with(str(plan_path))
        send_document.assert_called_once_with("chat-1", str(pdf_path))

    def test_workflow_complete_image_sends_photo_not_document(self):
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as image:
            image.write(b"\x89PNG\r\n\x1a\n")
            image_path = image.name

        notification = Notification(
            id="img00000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: image-update"],
            files=[image_path],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.send_photo") as send_photo,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        send_photo.assert_called_once_with("chat-1", image_path)
        send_document.assert_not_called()
        md_to_pdf.assert_not_called()

        Path(image_path).unlink()

    def test_workflow_complete_gif_sends_animation_not_photo(self):
        with tempfile.NamedTemporaryFile(suffix=".gif", delete=False) as gif:
            gif.write(b"GIF89a")
            gif_path = gif.name

        notification = Notification(
            id="gif00000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: gif-update"],
            files=[gif_path],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.send_photo") as send_photo,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_animation"
            ) as send_animation,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        send_animation.assert_called_once_with("chat-1", gif_path)
        send_photo.assert_not_called()
        send_document.assert_not_called()
        md_to_pdf.assert_not_called()

        Path(gif_path).unlink()

    def test_workflow_complete_sends_one_animation_for_each_media_pair(
        self, tmp_path: Path
    ):
        animation_paths = [tmp_path / f"demo-{index}.gif" for index in range(5)]
        video_paths = [tmp_path / f"demo-{index}.mp4" for index in range(5)]
        for path in animation_paths + video_paths:
            path.touch()

        notification = Notification(
            id="pair0000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: media-pairs"],
            files=[str(p) for p in animation_paths + video_paths],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_animation"
            ) as send_animation,
            patch("sase_telegram.scripts.sase_tg_outbound.send_video") as send_video,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        assert [call.args for call in send_animation.call_args_list] == [
            ("chat-1", str(path)) for path in animation_paths
        ]
        send_video.assert_not_called()
        send_document.assert_not_called()
        md_to_pdf.assert_not_called()

    def test_workflow_complete_video_sends_video_not_document(self):
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as video:
            video.write(b"\x00\x00\x00\x18ftypmp42")
            video_path = video.name

        notification = Notification(
            id="vid00000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: video-update"],
            files=[video_path],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.send_video") as send_video,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        send_video.assert_called_once_with("chat-1", video_path)
        send_document.assert_not_called()
        md_to_pdf.assert_not_called()

        Path(video_path).unlink()

    def test_workflow_complete_mp3_sends_audio_with_metadata(self):
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as audio:
            audio.write(b"ID3\x04\x00\x00\x00\x00\x00\x00")
            audio_path = audio.name

        notification = Notification(
            id="aud00000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: audio-update"],
            files=[audio_path],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound._read_audio_metadata",
                return_value=("Episode Title", "Narrator", 960),
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.send_audio") as send_audio,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        send_audio.assert_called_once_with(
            "chat-1",
            audio_path,
            title="Episode Title",
            performer="Narrator",
            duration=960,
        )
        send_document.assert_not_called()
        md_to_pdf.assert_not_called()

        Path(audio_path).unlink()

    def test_audio_failure_falls_back_to_document(self, tmp_path: Path):
        audio_path = tmp_path / "episode.m4a"
        audio_path.write_bytes(b"\x00\x00\x00\x18ftypM4A ")

        notification = Notification(
            id="audfb000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: audio-fallback"],
            files=[str(audio_path)],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_audio",
                side_effect=RuntimeError("codec rejected"),
            ) as send_audio,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        send_audio.assert_called_once()
        send_document.assert_called_once_with("chat-1", str(audio_path))
        md_to_pdf.assert_not_called()

    def test_oversize_audio_sends_note_not_upload(self, tmp_path: Path):
        audio_path = tmp_path / "huge-episode.mp3"
        audio_path.write_bytes(b"\x00" * 64)

        notification = Notification(
            id="audbig00-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: oversize-audio"],
            files=[str(audio_path)],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ) as send_message,
            patch(
                "sase_telegram.scripts.sase_tg_outbound._audio_size_exceeds_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.send_audio") as send_audio,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        send_audio.assert_not_called()
        send_document.assert_not_called()
        md_to_pdf.assert_not_called()
        # One call for the notification plus one oversize note.
        assert send_message.call_count == 2
        note = send_message.call_args_list[1].args[1]
        assert "50 MB" in note
        assert str(audio_path) in note

    def test_selected_media_failure_falls_back_to_document(self, tmp_path: Path):
        video_path = tmp_path / "fallback-update.webm"
        animation_path = tmp_path / "fallback-update.gif"
        video_path.touch()
        animation_path.touch()

        notification = Notification(
            id="fbk00000-0000-0000-0000-000000000000",
            timestamp=datetime.now(UTC).isoformat(),
            sender="user-agent",
            notes=["Agent completed: fallback-update"],
            files=[str(video_path), str(animation_path)],
        )

        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=[notification],
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_message",
                return_value=SimpleNamespace(message_id=123),
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_animation",
                side_effect=RuntimeError("unsupported codec"),
            ) as send_animation,
            patch("sase_telegram.scripts.sase_tg_outbound.send_video") as send_video,
            patch(
                "sase_telegram.scripts.sase_tg_outbound.send_document"
            ) as send_document,
            patch("sase_telegram.scripts.sase_tg_outbound.md_to_pdf") as md_to_pdf,
        ):
            result = _run_outbound(argparse.Namespace(dry_run=False))

        assert result == 0
        send_animation.assert_called_once_with("chat-1", str(animation_path))
        send_video.assert_not_called()
        send_document.assert_called_once_with("chat-1", str(animation_path))
        md_to_pdf.assert_not_called()

    def test_mixed_chat_diff_pdf_and_image_sends_expected_attachments(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            chat_dir = tmp / "chats"
            chat_dir.mkdir()
            chat_file = chat_dir / "chat.md"
            chat_file.write_text("full chat", encoding="utf-8")
            response_file = tmp / "response.md"
            response_file.write_text("# Response\n\nDone.", encoding="utf-8")
            response_pdf = tmp / "response.pdf"
            response_pdf.write_bytes(b"%PDF-1.4\n")
            diff_file = tmp / "changes.diff"
            diff_file.write_text("diff --git a/foo.py b/foo.py\n-old\n+new\n")
            generated_pdf = tmp / "notes.pdf"
            generated_pdf.write_bytes(b"%PDF-1.4\n")
            image_file = tmp / "screenshot.jpg"
            image_file.write_bytes(b"\xff\xd8\xff")

            notification = Notification(
                id="mix00000-0000-0000-0000-000000000000",
                timestamp=datetime.now(UTC).isoformat(),
                sender="user-agent",
                notes=["Agent completed: mixed-update"],
                files=[
                    str(chat_file),
                    str(diff_file),
                    str(generated_pdf),
                    str(image_file),
                ],
            )

            with (
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                    return_value=[notification],
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                    return_value="chat-1",
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                    return_value=True,
                ),
                patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
                patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.send_message",
                    return_value=SimpleNamespace(message_id=123),
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound._make_response_only_file",
                    return_value=(response_file, "Done."),
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound._get_chats_dir",
                    return_value=str(chat_dir),
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.md_to_pdf",
                    return_value=str(response_pdf),
                ) as md_to_pdf,
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.send_photo"
                ) as send_photo,
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.send_document"
                ) as send_document,
            ):
                result = _run_outbound(argparse.Namespace(dry_run=False))

            assert result == 0
            md_to_pdf.assert_called_once_with(str(response_file))
            send_document.assert_any_call("chat-1", str(response_pdf))
            send_document.assert_any_call("chat-1", str(generated_pdf))
            assert send_document.call_count == 2
            send_photo.assert_called_once_with("chat-1", str(image_file))

    def test_unembedded_diff_uses_humanized_document_filename(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            diff_file = tmp / "gh_sase_org__sase_fix-260707.diff"
            diff_file.write_text("diff --git a/foo.py b/foo.py\n-old\n+new\n")

            notification = Notification(
                id="dif00000-0000-0000-0000-000000000000",
                timestamp=datetime.now(UTC).isoformat(),
                sender="user-agent",
                notes=["Agent completed: diff-update"],
                files=[str(diff_file)],
            )

            with (
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                    return_value=[notification],
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                    return_value="chat-1",
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                    return_value=True,
                ),
                patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
                patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.send_message",
                    return_value=SimpleNamespace(message_id=123),
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.display_safe_stem",
                    side_effect=lambda stem: (
                        "sase_fix-260707"
                        if stem == "gh_sase_org__sase_fix-260707"
                        else stem
                    ),
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.send_document"
                ) as send_document,
            ):
                result = _run_outbound(argparse.Namespace(dry_run=False))

            assert result == 0
            send_document.assert_called_once_with(
                "chat-1",
                str(diff_file),
                filename="sase_fix-260707.diff",
            )

    @pytest.mark.parametrize("externalized", [False, True])
    def test_chat_pdf_embeds_full_commit_message_before_conversion(
        self, externalized, monkeypatch
    ):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            chat_dir = tmp / "chats"
            chat_dir.mkdir()
            chat_file = chat_dir / "chat.md"
            chat_file.write_text("full chat", encoding="utf-8")
            response_file = tmp / "response.md"
            response_file.write_text("# Response\n\nDone.", encoding="utf-8")
            response_pdf = tmp / "response.pdf"
            full_message = "feat: add report\n\n" + "Include all body lines.\n" * 1000
            captured_markdown: list[str] = []

            notification = Notification(
                id="msg00000-0000-0000-0000-000000000000",
                timestamp=datetime.now(UTC).isoformat(),
                sender="user-agent",
                notes=["Agent completed: commit-update"],
                files=[str(chat_file)],
                action="JumpToAgent",
                action_data={"commit_message": full_message},
            )
            if externalized:
                from sase.notifications import store

                monkeypatch.setattr(store, "NOTIFICATIONS_DIR", str(tmp / "notices"))
                monkeypatch.setattr(
                    store,
                    "NOTIFICATIONS_FILE",
                    str(tmp / "notices" / "notifications.jsonl"),
                )
                store.append_notification(notification)
                notification = store.load_notifications()[0]
                assert notification.action_data["commit_message"].startswith(
                    "sase-notification-blob:v1:"
                )

            def fake_md_to_pdf(path: str) -> str:
                captured_markdown.append(Path(path).read_text(encoding="utf-8"))
                response_pdf.write_bytes(b"%PDF-1.4\n")
                return str(response_pdf)

            with (
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                    return_value=[notification],
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                    return_value="chat-1",
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                    return_value=True,
                ),
                patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
                patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.send_message",
                    return_value=SimpleNamespace(message_id=123),
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound._make_response_only_file",
                    return_value=(response_file, "Done."),
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound._get_chats_dir",
                    return_value=str(chat_dir),
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.md_to_pdf",
                    side_effect=fake_md_to_pdf,
                ),
                patch("sase_telegram.scripts.sase_tg_outbound.send_photo"),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.send_document"
                ) as send_document,
            ):
                result = _run_outbound(argparse.Namespace(dry_run=False))

            assert result == 0
            assert len(captured_markdown) == 1
            assert "## Commit Message" in captured_markdown[0]
            assert full_message in captured_markdown[0]
            send_document.assert_called_once_with("chat-1", str(response_pdf))

    def test_dry_run_lists_pdf_attachment_without_research_section(self, capsys):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            diff_file = tmp / "changes.diff"
            diff_file.write_text(
                "\n".join(
                    [
                        "diff --git a/research/example.md b/research/example.md",
                        "new file mode 100644",
                        "index 0000000..1111111",
                        "--- /dev/null",
                        "+++ b/research/example.md",
                        "@@ -0,0 +1 @@",
                        "+# Research",
                    ]
                ),
                encoding="utf-8",
            )
            generated_pdf = tmp / "example.pdf"
            generated_pdf.write_bytes(b"%PDF-1.4\n")

            notification = Notification(
                id="dry00000-0000-0000-0000-000000000000",
                timestamp=datetime.now(UTC).isoformat(),
                sender="user-agent",
                notes=["Agent completed: research-update"],
                files=[str(diff_file), str(generated_pdf)],
            )

            with (
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                    return_value=[notification],
                ),
                patch("sase_telegram.scripts.sase_tg_outbound.mark_sent"),
            ):
                result = _run_outbound(argparse.Namespace(dry_run=True))

        assert result == 0
        captured = capsys.readouterr()
        assert str(generated_pdf) in captured.out
        assert "Research files:" not in captured.out


def _bead_triage_notification(
    id: str = "bead0000-0000-0000-0000-000000000000",
    timestamp: str | None = None,
) -> Notification:
    if timestamp is None:
        timestamp = datetime.now(UTC).isoformat()
    return Notification(
        id=id,
        timestamp=timestamp,
        sender="bead",
        notes=["Task triage: sase-1 needs a decision"],
        tags=["bead", "task"],
        action="TaskTriage",
        action_data={"panel": "beads"},
    )


def _remote_bead_attention_notification(
    *,
    revision: int = 1,
    id: str = "remote000-0000-0000-0000-000000000000",
    timestamp: str,
    summary: str = "Task gate waiting for review",
) -> Notification:
    """Build the durable shape emitted for a unique remote bead gate."""
    request_id = "gate-00000001"
    entry = {
        "schema_version": 1,
        "kind": "gate",
        "state": "pending",
        "request_key": {
            "schema_version": 7,
            "origin_installation_id": "sase_inst_v1_" + "a" * 64,
            "request_id": request_id,
            "pending_action_prefix": request_id[:8],
        },
        "revision": revision,
        "title": "sase-1abc — Fix the remote inbox",
        "summary": summary,
    }
    return Notification(
        id=id,
        timestamp=timestamp,
        sender="remote-attention",
        notes=["apollo: sase-1abc — Fix the remote inbox", summary],
        tags=["attention", "apollo", "gate"],
        action="RemoteAttention",
        action_data={
            "panel": "beads",
            "panel_icon": "◈",
            "remote_attention_alias": "apollo",
            "remote_attention_entry_json": json.dumps(entry),
            "remote_attention_origin_installation_id": entry["request_key"][
                "origin_installation_id"
            ],
            "remote_attention_request_id": request_id,
            "remote_attention_revision": str(revision),
            "remote_attention_semantic_digest": "a" * 64,
            "remote_attention_source_action": "task_triage",
        },
    )


def _use_telegram_rules(monkeypatch: pytest.MonkeyPatch, rules: object) -> None:
    from sase.notifications import delivery as delivery_module

    delivery_module._delivery_rules_for_token.cache_clear()
    monkeypatch.setattr(
        delivery_module,
        "load_merged_config",
        lambda: {"ace": {"notification_rules": rules}},
    )
    monkeypatch.setattr(delivery_module, "current_config_token", lambda: ("tg-test",))
    # Clear again so the patched token takes effect.
    delivery_module._delivery_rules_for_token.cache_clear()


def _write_versioned_midpoint_cursor() -> str:
    """Write a versioned midpoint cursor; return its bytes for comparison.

    The cursor file migrates legacy epoch text to versioned JSON on its
    first read, so byte-equality assertions must start from the versioned
    form to measure suppression rather than that one-time migration.
    """
    from sase_telegram.outbound import _DeliveryCursor, _write_high_water_mark

    LAST_SENT_TEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    _write_high_water_mark(
        _DeliveryCursor(
            datetime(2025, 1, 1, tzinfo=UTC),
            "00000000-0000-0000-0000-000000000000",
        )
    )
    return LAST_SENT_TEST_FILE.read_text(encoding="utf-8")


class TestTelegramSuppression:
    def test_remote_bead_attention_row_matches_beads_telegram_rule(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use_telegram_rules(
            monkeypatch,
            [
                {
                    "name": "quiet-task-beads-telegram",
                    "match": {"tab": "beads"},
                    "telegram": False,
                }
            ],
        )
        try:
            before = _write_versioned_midpoint_cursor()
            row = _remote_bead_attention_notification(
                timestamp=datetime(2025, 6, 1, tzinfo=UTC).isoformat()
            )
            with patch(
                "sase_telegram.outbound._read_current_notification_snapshot",
                return_value=[row],
            ):
                assert get_unsent_notifications() == []
            assert LAST_SENT_TEST_FILE.read_text(encoding="utf-8") == before
        finally:
            from sase.notifications import delivery as delivery_module

            delivery_module._delivery_rules_for_token.cache_clear()

    def test_quiet_remote_bead_refresh_does_not_advance_activity_cursor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use_telegram_rules(monkeypatch, [])
        try:
            original = _remote_bead_attention_notification(
                timestamp=datetime(2025, 6, 1, tzinfo=UTC).isoformat()
            )
            _write_versioned_midpoint_cursor()
            with patch(
                "sase_telegram.outbound._read_current_notification_snapshot",
                return_value=[original],
            ):
                assert get_unsent_notifications() == [original]
            mark_sent([original])
            sent_cursor = LAST_SENT_TEST_FILE.read_text(encoding="utf-8")

            corroborated = _remote_bead_attention_notification(
                id=original.id,
                timestamp=original.timestamp,
                revision=2,
                summary="Task gate waiting for review [+1]",
            )
            corroborated.resurfaced_at = None  # type: ignore[attr-defined]
            with patch(
                "sase_telegram.outbound._read_current_notification_snapshot",
                return_value=[corroborated],
            ):
                assert get_unsent_notifications() == []
            assert LAST_SENT_TEST_FILE.read_text(encoding="utf-8") == sent_cursor
        finally:
            from sase.notifications import delivery as delivery_module

            delivery_module._delivery_rules_for_token.cache_clear()

    def test_bead_rows_suppressed_with_real_resolver(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Global TUI rule + Athena telegram overlay suppress only bead rows."""
        _use_telegram_rules(
            monkeypatch,
            [
                {
                    "name": "quiet-task-beads",
                    "match": {"tab": "beads"},
                    "toast": False,
                    "sound": "none",
                },
                {
                    "name": "quiet-task-beads-telegram",
                    "match": {"tab": "beads"},
                    "telegram": False,
                },
            ],
        )
        try:
            midpoint = datetime(2025, 1, 1, tzinfo=UTC).timestamp()
            LAST_SENT_TEST_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAST_SENT_TEST_FILE.write_text(str(midpoint))
            new_ts = datetime(2025, 6, 1, tzinfo=UTC).isoformat()
            bead = _bead_triage_notification(
                id="bead0000-0000-0000-0000-000000000000", timestamp=new_ts
            )
            approval = Notification(
                id="appr0000-0000-0000-0000-000000000000",
                timestamp=new_ts,
                sender="plan",
                notes=["Plan ready for review"],
                action="PlanApproval",
                action_data={"response_dir": "/tmp/plan"},
            )
            with patch(
                "sase_telegram.outbound._read_current_notification_snapshot",
                return_value=[bead, approval],
            ):
                result = get_unsent_notifications()
            assert [n.id for n in result] == [approval.id]
        finally:
            from sase.notifications import delivery as delivery_module

            delivery_module._delivery_rules_for_token.cache_clear()

    def test_toast_only_rule_still_allows_telegram(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use_telegram_rules(
            monkeypatch,
            [{"name": "quiet", "match": {"tab": "beads"}, "toast": False}],
        )
        try:
            midpoint = datetime(2025, 1, 1, tzinfo=UTC).timestamp()
            LAST_SENT_TEST_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAST_SENT_TEST_FILE.write_text(str(midpoint))
            new_ts = datetime(2025, 6, 1, tzinfo=UTC).isoformat()
            bead = _bead_triage_notification(timestamp=new_ts)
            with patch(
                "sase_telegram.outbound._read_current_notification_snapshot",
                return_value=[bead],
            ):
                assert [n.id for n in get_unsent_notifications()] == [bead.id]
        finally:
            from sase.notifications import delivery as delivery_module

            delivery_module._delivery_rules_for_token.cache_clear()

    def test_all_suppressed_leaves_cursor_unchanged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use_telegram_rules(
            monkeypatch,
            [{"name": "no-tg", "telegram": False}],
        )
        try:
            before = _write_versioned_midpoint_cursor()
            new_ts = datetime(2025, 6, 1, tzinfo=UTC).isoformat()
            with patch(
                "sase_telegram.outbound._read_current_notification_snapshot",
                return_value=[_make_notification(timestamp=new_ts)],
            ):
                assert get_unsent_notifications() == []
            assert LAST_SENT_TEST_FILE.read_text(encoding="utf-8") == before
        finally:
            from sase.notifications import delivery as delivery_module

            delivery_module._delivery_rules_for_token.cache_clear()

    def test_evaluation_error_retains_cursor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        before = _write_versioned_midpoint_cursor()
        new_ts = datetime(2025, 6, 1, tzinfo=UTC).isoformat()
        with (
            patch(
                "sase_telegram.outbound._read_current_notification_snapshot",
                return_value=[_make_notification(timestamp=new_ts)],
            ),
            patch(
                "sase.notifications.delivery.resolve_notification_deliveries",
                side_effect=ValueError("core unavailable"),
            ),
        ):
            with pytest.raises(ValueError, match="core unavailable"):
                get_unsent_notifications()
        assert LAST_SENT_TEST_FILE.read_text(encoding="utf-8") == before

    def test_quiet_decision_receipt_is_also_suppressed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from sase_telegram.plan_decisions import RECEIPT_TAG

        _use_telegram_rules(
            monkeypatch,
            [{"name": "no-tg", "telegram": False}],
        )
        try:
            midpoint = datetime(2025, 1, 1, tzinfo=UTC).timestamp()
            LAST_SENT_TEST_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAST_SENT_TEST_FILE.write_text(str(midpoint))
            new_ts = datetime(2025, 6, 1, tzinfo=UTC).isoformat()
            receipt = Notification(
                id="rcpt0000-0000-0000-0000-000000000000",
                timestamp=new_ts,
                sender="plan",
                notes=["auto receipt"],
                tags=[RECEIPT_TAG],
                silent=True,
            )
            with patch(
                "sase_telegram.outbound._read_current_notification_snapshot",
                return_value=[receipt],
            ):
                # Without the telegram rule the quiet receipt is eligible;
                # with telegram:false it is suppressed too.
                assert get_unsent_notifications() == []
        finally:
            from sase.notifications import delivery as delivery_module

            delivery_module._delivery_rules_for_token.cache_clear()

    def test_suppressed_rows_do_not_reach_sends_or_pending_writes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use_telegram_rules(
            monkeypatch,
            [
                {
                    "name": "quiet-task-beads-telegram",
                    "match": {"tab": "beads"},
                    "telegram": False,
                }
            ],
        )
        try:
            midpoint = datetime(2025, 1, 1, tzinfo=UTC).timestamp()
            LAST_SENT_TEST_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAST_SENT_TEST_FILE.write_text(str(midpoint))
            new_ts = datetime.now(UTC).isoformat()
            bead = _bead_triage_notification(timestamp=new_ts)
            approval = Notification(
                id="appr1111-0000-0000-0000-000000000000",
                timestamp=new_ts,
                sender="plan",
                notes=["Plan ready"],
                action="PlanApproval",
                action_data={"response_dir": "/tmp/plan", "session_id": "s1"},
                files=[],
            )
            with (
                patch(
                    "sase_telegram.outbound._read_current_notification_snapshot",
                    return_value=[bead, approval],
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                    return_value="chat-1",
                ),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                    return_value=True,
                ),
                patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
                patch("sase_telegram.scripts.sase_tg_outbound.mark_sent") as mark_sent,
                patch(
                    "sase_telegram.scripts.sase_tg_outbound.send_message",
                    return_value=SimpleNamespace(message_id=7),
                ) as send_message,
                patch("sase_telegram.scripts.sase_tg_outbound.pending_actions.add"),
                patch(
                    "sase_telegram.scripts.sase_tg_outbound._register_shared_transport"
                ),
            ):
                result = _run_outbound(argparse.Namespace(dry_run=False))
            assert result == 0
            # Only the eligible approval reaches the transport.
            assert send_message.call_count == 1
            assert mark_sent.call_count == 1
            assert mark_sent.call_args[0][0][0].id == approval.id
        finally:
            from sase.notifications import delivery as delivery_module

            delivery_module._delivery_rules_for_token.cache_clear()


def _partial_delivery_file() -> Path:
    import sase_telegram.outbound as outbound_module

    return outbound_module.PARTIAL_DELIVERY_FILE


def _three_chunk_text(prefix: str = "") -> tuple[str, list[str]]:
    from sase_telegram.telegram_client import _split_message

    chunks = [prefix + letter * 4000 for letter in "abc"]
    text = "\n".join(chunks)
    assert _split_message(text) == chunks
    return text, chunks


class TestPartialDeliveryRecord:
    def test_missing_record_starts_at_zero(self) -> None:
        assert partial_delivery_start(_make_notification(), "text") == 0

    def test_round_trip_resumes_matching_notification(self) -> None:
        n = _make_notification()
        record_partial_delivery(n, "text", 2)

        assert partial_delivery_start(n, "text") == 2

    def test_record_for_other_notification_is_ignored(self) -> None:
        record_partial_delivery(_make_notification(id="other000"), "text", 2)

        assert partial_delivery_start(_make_notification(), "text") == 0

    def test_resurfaced_generation_starts_over(self) -> None:
        ts = datetime(2025, 1, 1, tzinfo=UTC).isoformat()
        original = _make_notification(timestamp=ts)
        record_partial_delivery(original, "text", 2)
        resurfaced = _make_notification(
            timestamp=ts,
            resurfaced_at=datetime(2025, 2, 1, tzinfo=UTC).isoformat(),
        )

        assert partial_delivery_start(resurfaced, "text") == 0

    def test_changed_text_starts_over(self) -> None:
        n = _make_notification()
        record_partial_delivery(n, "old text", 2)

        assert partial_delivery_start(n, "new text") == 0

    @pytest.mark.parametrize(
        "raw",
        ["not json", "[]", '{"version": 99}', ""],
        ids=["garbage", "list", "future-version", "empty"],
    )
    def test_malformed_record_starts_at_zero(self, raw: str) -> None:
        path = _partial_delivery_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(raw, encoding="utf-8")

        assert partial_delivery_start(_make_notification(), "text") == 0

    def test_clear_removes_record_and_tolerates_absence(self) -> None:
        record_partial_delivery(_make_notification(), "text", 1)
        clear_partial_delivery()
        clear_partial_delivery()

        assert not _partial_delivery_file().exists()


class TestRunOutboundPartialDelivery:
    """A partly delivered notification resumes at its first undelivered chunk.

    These drive ``_run_outbound`` through the real ``telegram_client`` with a
    mocked ``Bot`` so the exact HTTP send sequence is observable.
    """

    @pytest.fixture
    def bot(self, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
        from sase_telegram import telegram_client

        bot = MagicMock()
        bot.send_message = AsyncMock()
        monkeypatch.setattr(telegram_client, "_get_bot", lambda: bot)
        monkeypatch.setattr(telegram_client.time, "sleep", lambda _s: None)
        return bot

    @staticmethod
    def _tick(
        notifications: list[Notification], text: str | dict[str, str]
    ) -> MagicMock:
        texts = text if isinstance(text, dict) else {n.id: text for n in notifications}
        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=notifications,
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_chat_id",
                return_value="chat-1",
            ),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.format_notification",
                side_effect=lambda n: (texts[n.id], None, []),
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent") as mark_sent,
        ):
            assert _run_outbound(argparse.Namespace(dry_run=False)) == 0
        return mark_sent

    @staticmethod
    def _sent_texts(bot: MagicMock) -> list[str]:
        texts = [call.kwargs["text"] for call in bot.send_message.await_args_list]
        bot.send_message.reset_mock()
        return texts

    def test_partial_delivery_resumes_at_first_undelivered_chunk(
        self, bot: MagicMock
    ) -> None:
        from telegram.error import TimedOut

        n = _make_notification()
        later = _make_notification(id="later000-0000-0000-0000-000000000000")
        text, chunks = _three_chunk_text()

        texts = {n.id: text, later.id: "later"}

        # Tick 1: chunk 0 lands, chunk 1 times out on every attempt.
        bot.send_message.side_effect = [SimpleNamespace(message_id=1)] + [
            TimedOut()
        ] * 4
        mark_sent = self._tick([n, later], texts)

        # Exactly 4 HTTP sends for the failing chunk; the later notification
        # waits behind the undelivered one.
        assert self._sent_texts(bot) == [chunks[0]] + [chunks[1]] * 4
        mark_sent.assert_not_called()
        record = json.loads(_partial_delivery_file().read_text(encoding="utf-8"))
        assert record["id"] == n.id
        assert record["delivered_chunks"] == 1

        # Tick 2: resume at chunk 1; chunk 0 is never resent.
        bot.send_message.side_effect = [
            SimpleNamespace(message_id=2),
            SimpleNamespace(message_id=3),
            SimpleNamespace(message_id=4),
        ]
        mark_sent = self._tick([n, later], texts)

        assert self._sent_texts(bot) == [chunks[1], chunks[2], "later"]
        assert [call.args[0][0].id for call in mark_sent.call_args_list] == [
            n.id,
            later.id,
        ]
        assert not _partial_delivery_file().exists()

    def test_resume_failure_keeps_advancing_the_record(self, bot: MagicMock) -> None:
        from telegram.error import TimedOut

        n = _make_notification()
        text, chunks = _three_chunk_text()
        record_partial_delivery(n, text, 1)

        bot.send_message.side_effect = [SimpleNamespace(message_id=2)] + [
            TimedOut()
        ] * 4
        self._tick([n], text)

        assert self._sent_texts(bot) == [chunks[1]] + [chunks[2]] * 4
        assert partial_delivery_start(n, text) == 2

    def test_first_chunk_failure_writes_no_record(self, bot: MagicMock) -> None:
        from telegram.error import TimedOut

        n = _make_notification()
        text, chunks = _three_chunk_text()
        bot.send_message.side_effect = TimedOut()

        mark_sent = self._tick([n], text)

        assert self._sent_texts(bot) == [chunks[0]] * 4
        mark_sent.assert_not_called()
        assert not _partial_delivery_file().exists()

    def test_changed_text_is_sent_again_from_the_start(self, bot: MagicMock) -> None:
        n = _make_notification()
        old_text, _old_chunks = _three_chunk_text()
        new_text, new_chunks = _three_chunk_text(prefix="v2 ")
        record_partial_delivery(n, old_text, 1)
        bot.send_message.side_effect = [
            SimpleNamespace(message_id=index) for index in range(3)
        ]

        mark_sent = self._tick([n], new_text)

        assert self._sent_texts(bot) == new_chunks
        mark_sent.assert_called_once()
        assert not _partial_delivery_file().exists()

    def test_stale_record_for_another_notification_is_cleared(
        self, bot: MagicMock
    ) -> None:
        stale = _make_notification(id="stale000-0000-0000-0000-000000000000")
        n = _make_notification()
        text, chunks = _three_chunk_text()
        record_partial_delivery(stale, text, 2)
        bot.send_message.side_effect = [
            SimpleNamespace(message_id=index) for index in range(3)
        ]

        self._tick([n], text)

        assert self._sent_texts(bot) == chunks
        assert not _partial_delivery_file().exists()


class TestRunOutboundDegradedState:
    """Credential and network outages collapse into one degraded state."""

    @pytest.fixture
    def bot(self, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
        from sase_telegram import telegram_client

        bot = MagicMock()
        bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=1))
        monkeypatch.setattr(telegram_client, "_get_bot", lambda: bot)
        monkeypatch.setattr(telegram_client.time, "sleep", lambda _s: None)
        return bot

    @staticmethod
    def _tick(
        notifications: list[Notification],
        *,
        chat_id: object = "chat-1",
    ) -> MagicMock:
        get_chat_id = (
            MagicMock(side_effect=chat_id)
            if isinstance(chat_id, BaseException)
            else MagicMock(return_value=chat_id)
        )
        with (
            patch(
                "sase_telegram.scripts.sase_tg_outbound.get_unsent_notifications",
                return_value=notifications,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.get_chat_id", get_chat_id),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.rate_limit.check_rate_limit",
                return_value=True,
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.rate_limit.record_send"),
            patch(
                "sase_telegram.scripts.sase_tg_outbound.format_notification",
                side_effect=lambda n: (f"text {n.id[:8]}", None, []),
            ),
            patch("sase_telegram.scripts.sase_tg_outbound.mark_sent") as mark_sent,
        ):
            assert _run_outbound(argparse.Namespace(dry_run=False)) == 0
        return mark_sent

    @staticmethod
    def _outbound_records(
        caplog: pytest.LogCaptureFixture,
    ) -> list[object]:
        return [
            r
            for r in caplog.records
            if r.name.startswith("sase_telegram") and r.levelno >= 30
        ]

    def test_repeated_credential_failures_notify_once_without_tracebacks(
        self,
        monkeypatch: pytest.MonkeyPatch,
        degraded_notices: list[tuple[str, ...]],
        caplog: pytest.LogCaptureFixture,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        from sase_telegram import telegram_client
        from sase_telegram.credentials import TelegramCredentialError
        from sase_telegram.degraded import DegradedTracker

        def _no_bot() -> None:
            raise TelegramCredentialError("gpg: public key decryption failed")

        monkeypatch.setattr(telegram_client, "_get_bot", _no_bot)
        n = _make_notification()

        with caplog.at_level("INFO"):
            for _tick in range(50):
                mark_sent = self._tick([n])
                mark_sent.assert_not_called()

        assert [call[0] for call in degraded_notices] == ["raise"]
        warnings = self._outbound_records(caplog)
        assert len(warnings) == 1
        assert "Telegram outbound entered credential_unavailable" in (
            warnings[0].getMessage()  # type: ignore[attr-defined]
        )
        assert "Traceback" not in caplog.text
        assert all(r.exc_info is None for r in caplog.records)
        record = DegradedTracker("outbound").current()
        assert record is not None and record.count == 50
        assert "degraded=credential_unavailable" in capsys.readouterr().out

    def test_missing_chat_id_is_tracked_and_exits_zero(
        self,
        degraded_notices: list[tuple[str, ...]],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        from sase_telegram.credentials import TelegramCredentialError
        from sase_telegram.degraded import DegradedTracker

        error = TelegramCredentialError("SASE_TELEGRAM_BOT_CHAT_ID is not set")
        for _tick in range(3):
            self._tick([_make_notification()], chat_id=error)

        out = capsys.readouterr().out
        assert out.count("reason=credential_unavailable") == 3
        assert "unsent=1" in out
        assert [call[0] for call in degraded_notices] == ["raise"]
        record = DegradedTracker("outbound").current()
        assert record is not None and record.count == 3

    @pytest.mark.parametrize("problem", ["group", "token"])
    def test_wrong_setup_sends_nothing(
        self,
        bot: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        degraded_notices: list[tuple[str, ...]],
        capsys: pytest.CaptureFixture[str],
        problem: str,
    ) -> None:
        from sase_telegram.credentials import get_chat_id
        from sase_telegram.group import TelegramGroupConfigError
        from sase_telegram.token_check import TelegramBotMismatchError

        monkeypatch.setenv("SASE_TELEGRAM_BOT_CHAT_ID", "12345")
        if problem == "group":
            monkeypatch.setattr(
                "sase_telegram.group._load_telegram_config", lambda: {"group": {}}
            )
            with pytest.raises(TelegramGroupConfigError) as exc:
                get_chat_id()
            chat_id: object = exc.value
            state = "group_invalid"
        else:
            chat_id = "-1001"
            state = "bot_mismatch"
            monkeypatch.setattr(
                "sase_telegram.scripts.sase_tg_outbound.check_token",
                MagicMock(side_effect=TelegramBotMismatchError("not this bot")),
            )

        for _tick in range(3):
            self._tick([_make_notification()], chat_id=chat_id).assert_not_called()

        bot.send_message.assert_not_called()
        assert capsys.readouterr().out.count(f"reason={state}") == 3
        assert [call[:3] for call in degraded_notices] == [("raise", "outbound", state)]

        # Correcting the setup settles the notice, even if this send fails.
        monkeypatch.setattr(
            "sase_telegram.scripts.sase_tg_outbound.check_token", MagicMock()
        )
        bot.send_message.side_effect = RuntimeError("odd")
        self._tick([_make_notification()], chat_id="-1001")
        assert [call[0] for call in degraded_notices] == ["raise", "settle"]

    def test_unanswered_token_check_sends_nothing(
        self,
        bot: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        from telegram.error import TimedOut

        check = MagicMock(side_effect=TimedOut())
        monkeypatch.setattr("sase_telegram.scripts.sase_tg_outbound.check_token", check)

        self._tick([_make_notification()]).assert_not_called()

        assert "reason=network_degraded" in capsys.readouterr().out
        check.side_effect = RuntimeError("odd")
        with pytest.raises(RuntimeError, match="odd"):
            self._tick([_make_notification()])
        bot.send_message.assert_not_called()

    def test_timeouts_log_no_traceback_and_recovery_settles_the_notice(
        self,
        bot: MagicMock,
        degraded_notices: list[tuple[str, ...]],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from telegram.error import TimedOut

        from sase_telegram.degraded import DegradedTracker

        n = _make_notification()
        bot.send_message.side_effect = TimedOut()
        with caplog.at_level("INFO"):
            self._tick([n])
            self._tick([n])

        assert "Traceback" not in caplog.text
        assert all(r.exc_info is None for r in caplog.records)
        assert "Telegram outbound entered network_degraded: TimedOut" in caplog.text
        # The per-attempt retry lines no longer reach WARNING.
        assert "Transient Telegram error" not in caplog.text
        assert bot.send_message.await_count == 8

        caplog.clear()
        bot.send_message.side_effect = None
        with caplog.at_level("INFO"):
            mark_sent = self._tick([n])

        mark_sent.assert_called_once()
        recovered = [r for r in caplog.records if "recovered from" in r.getMessage()]
        assert len(recovered) == 1
        assert recovered[0].levelname == "INFO"
        assert "(2 failures)" in recovered[0].getMessage()
        assert degraded_notices == []
        assert DegradedTracker("outbound").current() is None

    def test_unexpected_failure_keeps_its_traceback(
        self,
        bot: MagicMock,
        degraded_notices: list[tuple[str, ...]],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from telegram.error import Forbidden

        from sase_telegram.degraded import DegradedTracker

        bot.send_message.side_effect = Forbidden("bot was blocked by the user")
        with caplog.at_level("WARNING"):
            self._tick([_make_notification()])

        (failure,) = [r for r in caplog.records if "Failed to send" in r.getMessage()]
        assert failure.exc_info is not None
        assert degraded_notices == []
        assert DegradedTracker("outbound").current() is None

    def test_own_degraded_notice_is_never_delivered(
        self,
        bot: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from telegram.error import TimedOut

        from sase_telegram.degraded import (
            NETWORK_DEGRADED,
            OUTBOUND,
            DegradedTracker,
            notice_dedup_key,
        )

        DegradedTracker(OUTBOUND).record_failure(NETWORK_DEGRADED, TimedOut())
        notice = _make_notification(id="notice00-0000-0000-0000-000000000000")
        notice.sender = "telegram"
        notice.dedup_key = notice_dedup_key(OUTBOUND, NETWORK_DEGRADED)
        later = _make_notification(id="later000-0000-0000-0000-000000000000")

        # Degraded: the notice is skipped without a send, then the real
        # notification still fails and stops the tick.
        bot.send_message.side_effect = TimedOut()
        mark_sent = self._tick([notice, later])
        assert [c.kwargs["text"] for c in bot.send_message.await_args_list] == [
            "text later000"
        ] * 4
        assert [c.args[0][0].id for c in mark_sent.call_args_list] == [notice.id]

        # Recovered: still never delivered, and the cursor keeps advancing.
        bot.send_message.reset_mock()
        bot.send_message.side_effect = None
        mark_sent = self._tick([notice, later])
        assert [c.kwargs["text"] for c in bot.send_message.await_args_list] == [
            "text later000"
        ]
        assert [c.args[0][0].id for c in mark_sent.call_args_list] == [
            notice.id,
            later.id,
        ]
