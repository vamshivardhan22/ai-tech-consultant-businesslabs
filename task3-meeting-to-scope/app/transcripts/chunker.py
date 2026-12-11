"""Staged long-transcript parser and overlapping chunker preserving passage provenance."""

from __future__ import annotations

import re
from dataclasses import dataclass

_SPEAKER_RE = re.compile(
    r"^(?:\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s*)?([A-Za-z][A-Za-z0-9 ._()/-]{1,40}):\s*(.+)$"
)


@dataclass(frozen=True)
class TranscriptPassage:
    """Single numbered passage preserving speaker and timestamp."""

    passage_id: str
    speaker: str
    timestamp: str
    text: str


@dataclass(frozen=True)
class TranscriptChunk:
    """Overlapping window of passages fed to the Transcript Analyst agent."""

    chunk_index: int
    passage_ids: list[str]
    rendered_text: str


def parse_transcript_passages(raw_text: str) -> list[TranscriptPassage]:
    """Normalize raw meeting transcript into numbered, speaker-attributed passages."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    passages: list[TranscriptPassage] = []
    idx = 1

    for line in lines:
        m = _SPEAKER_RE.match(line)
        if m:
            ts = m.group(1) or ""
            speaker = m.group(2).strip()
            text = m.group(3).strip()
            passages.append(
                TranscriptPassage(
                    passage_id=f"P{idx:03d}",
                    speaker=speaker,
                    timestamp=ts,
                    text=text,
                )
            )
            idx += 1
        elif passages and not line.startswith("#"):
            # Continuation of previous speaker turn
            prev = passages[-1]
            passages[-1] = TranscriptPassage(
                passage_id=prev.passage_id,
                speaker=prev.speaker,
                timestamp=prev.timestamp,
                text=f"{prev.text} {line}",
            )
        else:
            passages.append(
                TranscriptPassage(
                    passage_id=f"P{idx:03d}",
                    speaker="Participant",
                    timestamp="",
                    text=line,
                )
            )
            idx += 1
    return passages


def chunk_passages(
    passages: list[TranscriptPassage],
    *,
    max_chars: int = 8500,
    overlap_chars: int = 750,
) -> list[TranscriptChunk]:
    """Split long transcripts into overlapping chunks without breaking speaker turns."""
    if not passages:
        return []

    formatted = [
        f"[{p.passage_id}]{f' [{p.timestamp}]' if p.timestamp else ''} {p.speaker}: {p.text}"
        for p in passages
    ]
    chunks: list[TranscriptChunk] = []
    start = 0
    chunk_idx = 0

    while start < len(passages):
        buf: list[str] = []
        pids: list[str] = []
        char_len = 0
        end = start

        while end < len(passages):
            line = formatted[end]
            if buf and char_len + len(line) + 1 > max_chars:
                break
            buf.append(line)
            pids.append(passages[end].passage_id)
            char_len += len(line) + 1
            end += 1

        chunks.append(
            TranscriptChunk(
                chunk_index=chunk_idx,
                passage_ids=pids,
                rendered_text="\n".join(buf),
            )
        )
        chunk_idx += 1
        if end >= len(passages):
            break

        # Step back for overlap
        back_chars = 0
        new_start = end
        while new_start > start + 1 and back_chars < overlap_chars:
            new_start -= 1
            back_chars += len(formatted[new_start])
        start = new_start

    return chunks
