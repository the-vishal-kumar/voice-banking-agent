"""Record docs/DEMO.md scripts 1-9 as audio: `make demo-record` (DEMO_SCRIPT=3 for one, WEB_URL=... for the target).

It makes each script's call with the voice harness of tests/test_e2e_voice.py (same connection, same Deepgram caller
voice), says the "You" lines in order and waits for Vaani to finish each reply. Both sides are captured as real audio:
the caller left, Vaani right, on one timeline, with silences cut to 1.5 s. Writes demo/recordings/NN-<caller>-<use-case>
.mp3 (.wav if ffmpeg is missing) and a .txt transcript. Does NOT reseed: run `make seed` first (and again before a
second take of scripts 2, 3 or 4, which change the bank). Needs DEEPGRAM_API_KEY. `python tests/demo_record.py --check`
tests the parser and the silence trim.
"""

import asyncio
import os
import re
import shutil
import subprocess  # noqa: S404
import sys
import time
import wave
from pathlib import Path

import numpy as np
from test_e2e_voice import RATE, WEB, say, synthesise, voice_call

from voice_banking_agent.seed.generate import DEMO_CALLERS

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "demo" / "recordings"
MALE = {"Aarav", "Rohan", "Arjun", "Vikram", "Kabir"}  # everyone else in the seed is a woman
VOICES = {True: "aura-2-apollo-en", False: "aura-2-thalia-en"}  # Vaani is aura-2-pandora-en
QUIET = 2.5  # seconds without Vaani audio that count as "she has finished"
MAX_GAP = 1.5  # longest silence kept in a recording, seconds
LIVE = 500  # 16-bit amplitude above which a frame counts as sound


def parse(md: str) -> dict[int, dict]:
    """{n: {name, use, lines}} for every numbered script with a caller: `## 1. Use case: Caller Name (...)`."""
    scripts = {}
    for block in re.split(r"^## ", md, flags=re.M)[1:]:
        head = re.match(r"(\d+)\. (.+?): ([A-Z]\w+ [A-Z]\w+)", block)
        if head:
            scripts[int(head[1])] = {
                "name": head[3],
                "use": head[2],
                "lines": re.findall(r"^\| You \| (.+?) \|$", block, re.M),
            }
    for s in scripts.values():  # "(verify as in script 1)" means: say script 1's date of birth line
        s["lines"] = [scripts[1]["lines"][0] if line.startswith("(verify") else line for line in s["lines"]]
    return scripts


class Rec:
    """Two tracks on one clock: audio is placed where it arrived, silence filled in, bursts appended."""

    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.tracks = {"caller": bytearray(), "vaani": bytearray()}
        self.voice_n = 0  # Vaani frames with sound so far
        self.last_voice = self.t0

    def _put(self, who: str, pcm: bytes) -> None:
        track = self.tracks[who]
        late = int((time.monotonic() - self.t0) * RATE) * 2 - len(track)
        if late > RATE // 5 * 2:  # more than 0.2 s of nothing arrived: that was silence
            track += bytes(late)
        track += pcm

    def caller(self, pcm: bytes) -> None:
        self._put("caller", pcm)

    def vaani(self, pcm: bytes) -> None:
        self._put("vaani", pcm)
        if np.abs(np.frombuffer(pcm, np.int16)).max(initial=0) > LIVE:
            self.voice_n += 1
            self.last_voice = time.monotonic()

    def stereo(self) -> np.ndarray:
        n = max(len(t) for t in self.tracks.values()) // 2
        cols = [np.frombuffer(bytes(t), np.int16) for t in self.tracks.values()]
        return np.stack([np.pad(c, (0, n - len(c))) for c in cols], axis=1)


def trim(x: np.ndarray) -> np.ndarray:
    """Cut every stretch where both sides are silent down to MAX_GAP seconds (20 ms frames, both channels together)."""
    f, n = RATE // 50, len(x) // (RATE // 50)
    frames = x[: n * f].reshape(n, f, 2)
    live = np.abs(frames).max(axis=(1, 2)) > LIVE
    keep, quiet = np.ones(n, bool), 0
    for i, on in enumerate(live):
        quiet = 0 if on else quiet + 1
        keep[i] = quiet <= MAX_GAP * 50
    return frames[keep].reshape(-1, 2)


async def reply_done(call, rec: Rec, spoken_before: int, first_timeout: float = 40) -> bool:
    """Wait until Vaani has spoken since `spoken_before`, then been quiet for QUIET s. False if the call ended."""
    deadline = time.monotonic() + first_timeout
    while rec.voice_n == spoken_before or time.monotonic() - rec.last_voice < QUIET:
        if call.ended.is_set() or (rec.voice_n == spoken_before and time.monotonic() > deadline):
            return False
        await asyncio.sleep(0.1)
    return True


async def record(n: int, script: dict, web: str, phone: str) -> tuple[Path, str, dict]:
    first = script["name"].split()[0]
    voice = VOICES[first in MALE]
    rec, marks = Rec(), []  # marks: (how many Vaani segments came before this caller line, the line)
    said = 0
    async with voice_call(phone, rec, web) as call:
        spoken = 0
        for line in script["lines"]:
            if not await reply_done(call, rec, spoken):
                break
            pcm = await synthesise(call.http, line, voice)
            spoken = rec.voice_n
            marks.append((len(call.transcript), line))
            try:
                await say(call.source, pcm, rec)
            except Exception:  # the call dropped under us
                break
            said += 1
        else:
            await reply_done(call, rec, spoken)
        await asyncio.sleep(1)
        ended, transcript = call.ended.is_set(), list(call.transcript)

    text, prev = [f"{n}. {script['use']}: {script['name']} (caller voice {voice})", ""], 0
    for upto, line in [*marks, (len(transcript), None)]:
        text += [f"Vaani: {t.strip()}" for t in transcript[prev:upto] if t.strip()]
        text += [f"{first}: {line}"] if line else []
        prev = upto
    if ended:
        text.append("[the call ended]")
    audio = trim(rec.stereo())
    slug = re.sub(r"[^a-z0-9]+", "-", script["use"].lower()).strip("-")
    base = OUT / f"{n:02d}-{first.lower()}-{slug}"
    OUT.mkdir(parents=True, exist_ok=True)
    wav = base.with_suffix(".wav")
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(audio.tobytes())
    out = wav
    if ffmpeg := shutil.which("ffmpeg"):
        mp3 = base.with_suffix(".mp3")
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(wav), "-codec:a", "libmp3lame", "-q:a", "4", str(mp3)]
        if subprocess.run(cmd, check=False).returncode == 0:  # noqa: S603
            wav.unlink()
            out = mp3
    base.with_suffix(".txt").write_text("\n".join(text) + "\n")
    sec = lambda ch: (np.abs(audio[:, ch]).reshape(-1, RATE // 50) > LIVE).any(axis=1).sum() / 50  # noqa: E731
    stats = {"seconds": len(audio) / RATE, "caller": sec(0), "vaani": sec(1), "said": said, "of": len(script["lines"])}
    return out, ("ended early" if ended and said < len(script["lines"]) else "ok"), stats


def check() -> None:
    scripts = parse((ROOT / "docs" / "DEMO.md").read_text())
    assert sorted(scripts) == list(range(1, 10)), sorted(scripts)
    assert scripts[8]["lines"][0] == scripts[1]["lines"][0] and len(scripts[9]["lines"]) == 1
    sound = np.full((RATE // 50 * 10, 2), 5000, np.int16)
    quiet = np.zeros((RATE * 5, 2), np.int16)
    assert len(trim(np.concatenate([quiet, sound, quiet]))) / RATE < 2 * MAX_GAP + 0.25
    assert len(trim(np.concatenate([sound, np.zeros((RATE, 2), np.int16), sound]))) == 2 * len(sound) + RATE
    print("ok")


async def main(wanted: list[int]) -> None:
    web = os.environ.get("WEB_URL") or WEB
    scripts = parse((ROOT / "docs" / "DEMO.md").read_text())
    phones = {name: phone for name, phone, *_ in DEMO_CALLERS}
    print(f"recording against {web} (the bank is not reseeded: run make seed first)")
    for n in sorted(scripts):
        if wanted and n not in wanted:
            continue
        try:
            path, status, s = await record(n, scripts[n], web, phones[scripts[n]["name"]])
        except Exception as e:  # one script failing must not lose the rest
            print(f"{n:02d} FAILED: {type(e).__name__}: {e}")
            continue
        print(
            f"{n:02d} {status}: {path.relative_to(ROOT)}  {s['seconds']:.0f}s, caller {s['caller']:.0f}s, "
            f"Vaani {s['vaani']:.0f}s, lines {s['said']}/{s['of']}"
        )


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        check()
    else:
        asyncio.run(main([int(a) for a in sys.argv[1:]]))
