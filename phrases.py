"""
Where to mix: rekordbox's phrase analysis (intro, drop, outro) turned into a start point and a bass swap.

rekordbox saves phrases (the PSSI tag) in each track's .EXT analysis file and the beat grid (PQTZ) in its .DAT file, for
tracks analysed with Phrase ticked. Checked on one real library of 1,369 tracks with both: the level rises at 92% of the
first drops it marks, against 60% of phrases picked at random, so drops are reliable. It falls at 69% of outros, against
40%, and half of them are 10 bars or shorter, so an outro is used to place the bass swap, not to start the blend.
"""

from __future__ import annotations

import struct
from pathlib import Path

BEATS_PER_BAR = 4
MIN_BLEND_BARS = 16  # start at the last phrase that leaves at least this much of the track
MAX_BLEND_BARS = 64  # a phrase longer than this isn't a mix point: count back LONG_PHRASE_BARS from the end instead
LONG_PHRASE_BARS = 32
MIN_SWAP_BARS = 4  # a bass swap needs a little of both tracks on either side of it
MAX_BLEND_PCT = 8.0  # tempos further apart than this don't get a long blend

INTRO, DROP, OUTRO = "intro", "drop", "outro"
# rekordbox numbers its phrases differently for high-energy tracks (mood 1) and the rest; other numbers sit in between
KINDS = {1: {1: INTRO, 5: DROP, 6: OUTRO}, 2: {1: INTRO, 9: DROP, 10: OUTRO}, 3: {1: INTRO, 9: DROP, 10: OUTRO}}


def _tags(raw: bytes) -> dict[bytes, bytes]:
    """The tagged sections of an analysis file."""
    out, at = {}, struct.unpack_from(">I", raw, 4)[0]
    while at + 12 <= len(raw):
        size = struct.unpack_from(">I", raw, at + 8)[0]
        if size < 12:
            break
        out.setdefault(raw[at:at + 4], raw[at:at + size])
        at += size
    return out


def parse(ext: bytes, dat: bytes) -> dict | None:
    """{"phrases": [(beat, kind)], "end": beat, "times": seconds per beat}, or None without a phrase analysis."""
    try:
        song, grid = _tags(ext).get(b"PSSI"), _tags(dat).get(b"PQTZ")
        if not song or not grid:
            return None
        count, mood = struct.unpack_from(">HH", song, 16)
        end = struct.unpack_from(">H", song, 26)[0]
        kinds = KINDS.get(mood)
        beats = struct.unpack_from(">I", grid, 20)[0]
        if not kinds or not count or not 2 <= beats <= 100_000:
            return None
        times = [struct.unpack_from(">I", grid, 28 + 8 * i)[0] / 1000 for i in range(beats)]
        phrases = []
        for i in range(count):
            beat, kind = struct.unpack_from(">HH", song, 34 + 24 * i)
            phrases.append((beat, kinds.get(kind, "")))
    except struct.error:  # cut short, or rekordbox is writing it right now
        return None
    end = min(end, beats)
    phrases = sorted(p for p in phrases if 1 <= p[0] < end)
    return {"phrases": phrases, "end": end, "times": times} if phrases else None


def points(song: dict) -> dict:
    """What matters for mixing this track, in seconds on the deck and in bars.

    start: where to bring the next track in, or None if the track is too short to say. outro: where its last section
    begins, if marked. intro_bars / drop_bars: how far in the intro ends and the first drop lands."""
    phrases, end, times = song["phrases"], song["end"], song["times"]
    first = phrases[0][0]

    def sec(beat):
        return round(times[beat - 1], 1)

    def bars(beats):
        return round(beats / BEATS_PER_BAR)

    outro = None
    for beat, kind in reversed(phrases):
        if kind != OUTRO:
            break
        outro = beat
    leaves_room = [b for b, _ in phrases if end - b >= MIN_BLEND_BARS * BEATS_PER_BAR]
    start = leaves_room[-1] if leaves_room else None
    if start and end - start > MAX_BLEND_BARS * BEATS_PER_BAR:
        start = end - LONG_PHRASE_BARS * BEATS_PER_BAR
    if start == first:  # nothing but the whole track: not a mix point
        start = None
    drop = next((b for b, kind in phrases if kind == DROP), None)
    after_intro = next((b for b, kind in phrases if kind != INTRO), None)
    return {
        "start_sec": sec(start) if start else None,
        "bars_left": bars(end - start) if start else None,
        "outro_sec": sec(outro) if outro else None,
        "outro_after_bars": bars(outro - start) if outro and start else None,
        "bar_sec": round((times[end - 1] - times[start - 1]) / ((end - start) / BEATS_PER_BAR), 3) if start else None,
        "intro_bars": bars(after_intro - first) if after_intro and phrases[0][1] == INTRO else None,
        "drop_bars": bars(drop - first) if drop else None,
    }


def clock(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


def blend(out: dict | None, incoming: dict | None, bpm_pct: float | None) -> dict | None:
    """How to get from one track into the next, from their points(). bpm_pct is the tempo change between them, counting
    half and double time as the same. None when rekordbox has nothing to go on."""
    out, incoming = out or {}, incoming or {}
    start, left = out.get("start_sec"), out.get("bars_left")
    drop = incoming.get("drop_bars")
    if start is None and not drop:
        return None
    if bpm_pct is not None and abs(bpm_pct) > MAX_BLEND_PCT:
        at = out.get("outro_sec") or start
        if at is None:
            return None
        return {"cut_sec": at,
                "text": f"The tempos are too far apart to blend, so cut or echo out at {clock(at)}, where a new phrase starts."}
    result = {"start_sec": start, "bars_left": left, "swap_sec": None, "swap_bars": None, "drop_bars": drop}
    text = []
    if start is not None:
        text.append(f"Start it at {clock(start)}, about {left} bars before the end.")
        swap, why = out.get("outro_after_bars"), "as the outro begins"
        if swap is None or not MIN_SWAP_BARS <= swap <= left - MIN_SWAP_BARS:
            swap, why = incoming.get("intro_bars"), "as the new track's intro ends"
        if swap is None or not MIN_SWAP_BARS <= swap <= left - MIN_SWAP_BARS:
            swap, why = left // 2 // 4 * 4, "halfway through"
        if drop and MIN_SWAP_BARS <= drop < swap:  # a drop with its bass still cut is no drop
            swap, why = drop, "as the new track drops"
        at = out["outro_sec"] if why == "as the outro begins" else start + swap * out["bar_sec"]
        result.update(swap_sec=round(at, 1), swap_bars=swap)
        text.append(f"Swap the basses {swap} bars in, at {clock(at)}, {why}.")
    if drop:
        line = f"Its first drop comes {drop} bars in"
        if left:
            gap = drop - left
            line += (f", {gap} bars after this one ends" if gap > 0 else ", right as this one ends" if gap == 0
                     else ", while this one is still playing")
        text.append(line + ".")
    return {**result, "text": " ".join(text)}


class PhraseReader:
    """Reads a track's phrases when something asks for them, and again only if rekordbox re-analyses it."""

    def __init__(self):
        self._seen: dict[str, tuple[float, dict | None]] = {}

    def points(self, rb_dir: Path, track: dict | None) -> dict | None:
        if not track or not track.get("analysis_path"):
            return None
        ext = (rb_dir / "share" / str(track["analysis_path"]).lstrip("/")).with_suffix(".EXT")
        try:
            modified = ext.stat().st_mtime
            seen = self._seen.get(str(ext))
            if not seen or seen[0] != modified:
                song = parse(ext.read_bytes(), ext.with_suffix(".DAT").read_bytes())
                seen = self._seen[str(ext)] = (modified, points(song) if song else None)
        except OSError:
            return None
        return seen[1]
