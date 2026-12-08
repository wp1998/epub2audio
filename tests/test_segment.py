from __future__ import annotations

import re

from epub2mp3.ingest.segment import segment_text


def test_five_thousand_chars_produces_five_batches():
    text = "。".join(["字" * 999] * 5) + "。"
    segments = segment_text(text, 1000)
    assert len(segments) == 5
    assert all(len(segment.text) <= 1000 for segment in segments)
    compact_source = re.sub(r"\s+", "", text)
    compact_segments = re.sub(r"\s+", "", "".join(item.text for item in segments))
    assert compact_source == compact_segments


def test_long_sentence_hard_splits_without_loss():
    text = "甲" * 2500
    segments = segment_text(text, 1000)
    assert len(segments) == 3
    assert "".join(item.text for item in segments) == text


def test_max_chars_must_be_at_most_1000():
    try:
        segment_text("text", 1001)
    except ValueError as exc:
        assert "1000" in str(exc)
    else:
        raise AssertionError("expected ValueError")

