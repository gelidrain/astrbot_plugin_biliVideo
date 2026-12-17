"""Subtitle-only mode must never start audio processing."""

from unittest.mock import Mock

import pytest

from bilivideo.core.exceptions import NoUsableSubtitles
from bilivideo.core.types import TranscriptResult, TranscriptSegment
from bilivideo.transcription.pipeline import TranscriptPipeline

SUBTITLES = TranscriptResult("zh", "你好", (TranscriptSegment(0, 1, "你好"),))


@pytest.mark.asyncio
@pytest.mark.parametrize("prefer_subtitle", [True, False])
@pytest.mark.parametrize("subtitles", [None, TranscriptResult("zh", "", ()), SUBTITLES])
async def test_subtitle_only(prefer_subtitle, subtitles):
    downloader, transcriber = Mock(), Mock()
    downloader.download_subtitles.return_value = subtitles
    pipeline = TranscriptPipeline(downloader, transcriber, subtitle_only=True)

    if subtitles is SUBTITLES:
        output = await pipeline.fetch("url", prefer_subtitle=prefer_subtitle)
        assert output.transcript is subtitles
        assert output.audio is None
    else:
        with pytest.raises(NoUsableSubtitles):
            await pipeline.fetch("url", prefer_subtitle=prefer_subtitle)

    downloader.download_subtitles.assert_called_once()
    downloader.download_audio.assert_not_called()
    transcriber.transcribe.assert_not_called()


@pytest.mark.asyncio
async def test_default_falls_back_to_audio():
    downloader, transcriber = Mock(), Mock()
    downloader.download_subtitles.return_value = None
    transcriber.transcribe.return_value = SUBTITLES

    output = await TranscriptPipeline(downloader, transcriber).fetch("url")

    assert output.audio is downloader.download_audio.return_value
    transcriber.transcribe.assert_called_once()
