"""End-to-end voice test: a real call to the running stack, as Aarav, by voice.

Opt in: E2E=1 and DEEPGRAM_API_KEY set, with `make up` running and the bank seeded (Aarav not locked).
`make e2e` runs it. It joins the call like the browser does, answers with synthesised speech, and checks the
balance Vaani spoke against the core bank. What Vaani said is read from her own transcript (the lk.transcription
text stream the call page shows), not from this test's speech to text: that misheard words ("one mac" for
"one lakh") and failed about 2 runs in 15 where the agent was right. The test's speech to text still has to hear
the call's audio, so a call with no sound fails. It only ever says the
correct date of birth, so it never uses up Aarav's attempts.
"""

import asyncio
import contextlib
import json
import os
import re
import secrets
import time
from types import SimpleNamespace

import aiohttp
import httpx
import pytest

from voice_banking_agent.agent.speech import rupees_in_words

pytestmark = pytest.mark.skipif(
    not (os.environ.get("E2E") == "1" and os.environ.get("DEEPGRAM_API_KEY")),
    reason="voice e2e: E2E=1 and DEEPGRAM_API_KEY, against a running stack (make e2e)",
)

AARAV, AARAV_DOB = "+915000000001", "1990-04-12"
WEB = os.environ.get("E2E_WEB_URL", "http://localhost:8200")
CORE_BANK = os.environ.get("E2E_CORE_BANK_URL", "http://localhost:8100")
RATE = 16000
UNIT_ALIASES = {"lac": "lakh", "lack": "lakh", "lakhs": "lakh", "lacs": "lakh", "rupee": "rupees", "paisa": "paise"}


def normalise(text: str) -> str:
    text = re.sub(r"[^a-z ]", "", text.lower().replace("-", " "))
    return " ".join(UNIT_ALIASES.get(w, w) for w in text.split())


def expected_balance() -> tuple[str, dict, dict]:
    headers = {"Authorization": f"Bearer {os.environ['CORE_BANK_TOKEN']}", "x-call-id": f"e2e-{secrets.token_hex(6)}"}
    with httpx.Client(base_url=CORE_BANK, headers=headers, timeout=5) as c:
        who = c.post("/v1/customers/lookup", json={"phone": AARAV}).json()
        ver = c.post(f"/v1/customers/{who['customer_id']}/verify", json={"dob": AARAV_DOB}).json()
        assert ver.get("verified"), f"Aarav could not verify (status {who.get('status')}): run make seed"
        accounts = c.get(
            f"/v1/customers/{who['customer_id']}/accounts", headers={"x-customer-session": ver["session"]}
        ).json()
    return rupees_in_words(str(accounts[0]["balance"])), who, ver


async def synthesise(session: aiohttp.ClientSession, text: str, model: str = "aura-2-thalia-en") -> bytes:
    async with session.post(
        "https://api.deepgram.com/v1/speak",
        params={"model": model, "encoding": "linear16", "sample_rate": str(RATE), "container": "none"},
        headers={"Authorization": f"Token {os.environ['DEEPGRAM_API_KEY']}"},
        json={"text": text},
    ) as r:
        r.raise_for_status()
        return await r.read()


async def say(source, pcm: bytes, rec=None) -> None:
    """Publish 16-bit mono PCM at real-time pace, then 2 s of silence so the agent's VAD ends the turn.
    `rec` (the demo recorder) gets each 10 ms frame as it is published."""
    from livekit import rtc

    pcm += b"\0" * (RATE * 2 * 2)
    step = RATE // 100 * 2  # 10 ms
    start = time.monotonic()
    for i, off in enumerate(range(0, len(pcm) - step + 1, step)):
        if rec:
            rec.caller(pcm[off : off + step])
        await source.capture_frame(rtc.AudioFrame(pcm[off : off + step], RATE, 1, RATE // 100))
        await asyncio.sleep(max(0, start + (i + 1) * 0.01 - time.monotonic()))


async def wait_for(transcript: list[str], phrase: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while normalise(phrase) not in normalise(" ".join(transcript)):
        if time.monotonic() > deadline:
            raise TimeoutError(phrase)
        await asyncio.sleep(0.2)


@contextlib.asynccontextmanager
async def voice_call(phone: str, rec=None, web: str | None = None):
    """Join a call like the browser does. Yields transcript (Vaani's own words, one entry per segment, updated in
    place), heard (this test's speech to text of the call audio), source (publish caller audio with say), http and
    ended (set when the call drops). `rec` (the demo recorder) is given Vaani's received audio as it arrives."""
    from livekit import rtc

    transcript: list[str] = []
    segments: dict[str, int] = {}
    heard: list[str] = []
    ended = asyncio.Event()
    async with aiohttp.ClientSession() as http:
        async with http.post(f"{web or WEB}/token", json={"phone": phone}) as r:
            r.raise_for_status()
            join = await r.json()

        stt = await http.ws_connect(
            "wss://api.deepgram.com/v1/listen",
            params={
                "model": "nova-3",
                "language": "en-IN",
                "encoding": "linear16",
                "sample_rate": str(RATE),
                "channels": "1",
                "smart_format": "false",
                "numerals": "false",
            },
            headers={"Authorization": f"Token {os.environ['DEEPGRAM_API_KEY']}"},
        )
        room = rtc.Room()
        tasks: list[asyncio.Task] = []

        async def pump(track) -> None:
            async for ev in rtc.AudioStream(track, sample_rate=RATE, num_channels=1):
                data = bytes(ev.frame.data)
                if rec:
                    rec.vaani(data)
                await stt.send_bytes(data)

        async def read_stt() -> None:
            async for msg in stt:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(msg.data)
                if data.get("type") == "Results" and data.get("is_final"):
                    text = data["channel"]["alternatives"][0]["transcript"]
                    if text:
                        heard.append(text)

        async def read_segment(reader, sender: str) -> None:
            # the agent publishes the caller's words under the caller's identity; both carry lk.transcribed_track_id
            if sender == room.local_participant.identity:
                if os.environ.get("E2E_SHOW_CALLER") == "1":  # what Vaani heard the caller say, for debugging
                    print("caller (as heard):", await reader.read_all())
                return
            attrs = reader.info.attributes or {}
            key = attrs.get("lk.segment_id") or reader.info.stream_id
            if key not in segments:
                segments[key] = len(transcript)
                transcript.append("")
            async for chunk in reader:
                transcript[segments[key]] += chunk

        room.register_text_stream_handler(
            "lk.transcription", lambda reader, who: tasks.append(asyncio.create_task(read_segment(reader, who)))
        )

        @room.on("track_subscribed")
        def _on_track(track, _pub, _participant) -> None:
            if track.kind == rtc.TrackKind.KIND_AUDIO:
                tasks.append(asyncio.create_task(pump(track)))

        room.on("disconnected", lambda *_: ended.set())
        room.on("participant_disconnected", lambda *_: ended.set())  # the only other participant is Vaani

        tasks.append(asyncio.create_task(read_stt()))
        await room.connect(join["url"], join["token"])
        source = rtc.AudioSource(RATE, 1)
        await room.local_participant.publish_track(
            rtc.LocalAudioTrack.create_audio_track("mic", source),
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE),
        )
        try:
            yield SimpleNamespace(transcript=transcript, heard=heard, source=source, http=http, ended=ended)
        finally:
            await room.disconnect()
            await stt.send_str(json.dumps({"type": "CloseStream"}))
            await asyncio.sleep(1)
            await stt.close()
            for t in tasks:
                t.cancel()


async def call_and_listen(
    expected: str,
    phone: str = AARAV,
    dob_words: str = "the twelfth of April, nineteen ninety",
    question: str = "What's my balance?",
    then: tuple[tuple[str, str], ...] = (),
    after_dob: str = "help you today",
):
    async with voice_call(phone) as call:
        transcript, source, http = call.transcript, call.source, call.http
        try:
            await wait_for(transcript, "date of birth", 20)
            await say(source, await synthesise(http, f"My date of birth is {dob_words}."))
            await wait_for(transcript, after_dob, 20)
            await say(source, await synthesise(http, question))
            await wait_for(transcript, expected, 30)
            for answer, phrase in then:  # later caller turns, each waiting for its line
                await asyncio.sleep(1)
                await say(source, await synthesise(http, answer))
                await wait_for(transcript, phrase, 30)
            await asyncio.sleep(3)  # catch anything spoken after the balance line
        except TimeoutError:
            pass  # the assertions below report what was heard
    return transcript, call.heard


def test_balance_call_by_voice():
    expected, who, ver = expected_balance()
    expected_rupees = re.match(r".*?\brupees?\b", expected).group(0)
    transcript, audio = asyncio.run(call_and_listen(expected_rupees))
    heard = normalise(" ".join(transcript))
    report = (
        f"\nVaani said: {' | '.join(transcript)}\nthe call audio, by speech to text: {' | '.join(audio)}\n"
        f"expected: {expected}\nlookup status: {who.get('status')}\nattempts_left: {ver.get('attempts_left')}"
    )
    print(report)
    assert normalise(expected_rupees) in heard, report
    assert "rupees" in normalise(" ".join(audio)), report  # the balance was spoken aloud, not only sent as text
    assert "my date of birth is" not in heard, report  # the caller's own words never count as Vaani's
    # each tool turn is exactly one utterance: the template, said once, with nothing from the LLM around it
    assert heard.count(normalise("help you today")) == 1, report
    assert heard.count(normalise(expected_rupees)) == 1, report


def test_hindi_caller_due_date_by_voice():
    """S2: Meera's profile language is Hindi, so after she is verified speech to text switches to the multilingual
    model. Her next question, in English, must still be understood and answered from the template. Read-only."""
    transcript, audio = asyncio.run(
        call_and_listen(
            "three days",
            phone="+915000000004",
            dob_words="the fifteenth of November, nineteen seventy nine",
            question="When is my home loan EMI due?",
        )
    )
    heard = normalise(" ".join(transcript))
    report = f"\nVaani said: {' | '.join(transcript)}\nthe call audio: {' | '.join(audio)}"
    print(report)
    assert "help you today" in heard, report
    assert "loan emi of" in heard and "thats in three days" in heard, report


ROHAN_DOB = "the twenty-seventh of January, nineteen eighty eight"
MUTATES = pytest.mark.skipif(
    os.environ.get("E2E_MUTATE") != "1",
    reason="raises a dispute ticket for Rohan: E2E_MUTATE=1, then make seed",
)


@MUTATES
@pytest.mark.parametrize(
    "request_words",
    [
        "Swiggy charged me twice.",  # V3
        pytest.param(
            "Swiggy ne do baar paise kaat liye.",  # V14 (Hinglish, S2)
            marks=pytest.mark.skip(
                reason="the English test voice can't speak Hinglish: Vaani heard 'Swiggy and Dew Bar pays cut lie' "
                "(2 Dec); V14 needs a human Hinglish speaker"
            ),
        ),
    ],
)
def test_dispute_by_voice(request_words):
    """V3 and V14: Rohan disputes the duplicate Swiggy charge by voice, confirms, and hears the ticket's last 4.
    Mutates: a dispute ticket (a second run hears "There's already an open dispute"); reset with make seed."""
    transcript, audio = asyncio.run(
        call_and_listen(
            "raise a dispute",
            phone="+915000000003",
            dob_words=ROHAN_DOB,
            question=request_words,
            then=(("Yes, please.", "ticket number ends in"),),
        )
    )
    heard = normalise(" ".join(transcript))
    report = f"\nVaani said: {' | '.join(transcript)}\nthe call audio: {' | '.join(audio)}"
    print(report)
    assert "i found swiggy" in heard, report
    assert "ticket number ends in" in heard or "already an open dispute" in heard, report


@pytest.mark.parametrize(
    ("phone", "dob_words", "request_words", "asked", "kept"),
    [
        ("+915000000003", ROHAN_DOB, "Swiggy charged me twice.", "raise a dispute", "i havent raised anything"),
        (
            "+915000000002",
            "the third of September, nineteen ninety four",
            "I lost my debit card.",
            "this cant be undone",
            "i havent blocked anything",
        ),
    ],
)
@pytest.mark.parametrize("answer", ["That's not correct.", "I cannot confirm that."])
def test_negated_answer_writes_nothing_by_voice(phone, dob_words, request_words, asked, kept, answer):
    """QA round 2, N1: "That's not correct." to a dispute or a block is a no. Writes nothing, so it needs no reset."""
    transcript, audio = asyncio.run(
        call_and_listen(asked, phone=phone, dob_words=dob_words, question=request_words, then=((answer, kept),))
    )
    heard = normalise(" ".join(transcript))
    report = f"\nVaani said: {' | '.join(transcript)}\nthe call audio: {' | '.join(audio)}"
    print(report)
    assert kept in heard, report
    assert "ticket number" not in heard and "is now blocked" not in heard, report


@MUTATES
def test_read_back_by_voice_makes_no_llm_request_before_verification():
    """V7 and V8: Fatima gives a wrong date, then a second one that is read back; "No." spends nothing; the right
    date is read back and "Yes." verifies. Nothing before verification may reach the LLM: no preemptive request
    either (checked in Tempo by the caller of this test: no llm.request span in the call). Mutates failed_auth until
    the right date (reset by success, or make seed)."""
    transcript, audio = asyncio.run(
        call_and_listen(
            "is that right",
            phone="+915000000008",
            dob_words="the first of January, nineteen ninety",
            after_dob="didnt match",
            question="The second of February, nineteen ninety one.",
            then=(
                ("No.", "date of birth again"),
                ("The twenty second of July, nineteen ninety one.", "is that right"),
                ("Yes.", "help you today"),
            ),
        )
    )
    heard = normalise(" ".join(transcript))
    report = f"\nVaani said: {' | '.join(transcript)}"
    print(report)
    assert "i heard the first of january nineteen ninety" in heard, report
    assert "help you today" in heard, report


@MUTATES
def test_yes_please_blocks_by_voice():
    """QA round 3: a clear yes still writes. Blocks Priya's debit card for good; reset with make seed."""
    transcript, audio = asyncio.run(
        call_and_listen(
            "this cant be undone",
            phone="+915000000002",
            dob_words="the third of September, nineteen ninety four",
            question="I lost my debit card.",
            then=(("Yes please.", "is now blocked"),),
        )
    )
    heard = normalise(" ".join(transcript))
    print(f"\nVaani said: {' | '.join(transcript)}")
    assert "is now blocked" in heard, transcript


# --- ending the call (end-call spec 10.2): Aarav throughout, only ever the correct date of birth ---

AARAV_DOB_WORDS = "the twelfth of April, nineteen ninety"
GOODBYE, IDLE_CHECK, END_NOW = (
    "Thank you for calling Gyaan Bank. Goodbye.",
    "anything else I can help you with",
    "end the call now",
)


@contextlib.asynccontextmanager
async def verified_call(phone: str = AARAV, dob_words: str = AARAV_DOB_WORDS):
    async with voice_call(phone) as call:
        await hear(call, "date of birth", 20)
        await speak(call, f"My date of birth is {dob_words}.")
        await hear(call, "help you today", 20)
        yield call


async def speak(call, text: str) -> None:
    await say(call.source, await synthesise(call.http, text))


async def hear(call, phrase: str, timeout: float, times: int = 1) -> None:
    """Wait for Vaani's own words to contain `phrase` (`times` times); fail with what she did say."""
    try:
        if times == 1:
            await wait_for(call.transcript, phrase, timeout)
            return
        deadline = time.monotonic() + timeout
        while normalise(" ".join(call.transcript)).count(normalise(phrase)) < times:
            if time.monotonic() > deadline:
                raise TimeoutError(phrase)
            await asyncio.sleep(0.2)
    except TimeoutError:
        pytest.fail(f"never heard {phrase!r} x{times} in {timeout} s. Vaani said: {' | '.join(call.transcript)}")


async def hangs_up(call, timeout: float) -> None:
    try:
        await asyncio.wait_for(call.ended.wait(), timeout)
    except TimeoutError:
        pytest.fail(f"the call did not end within {timeout} s. Vaani said: {' | '.join(call.transcript)}")


async def reply_to(call, text: str, quiet: float = 3.0, timeout: float = 40) -> None:
    """Say `text`, then wait until Vaani has answered it and been quiet for `quiet` s (or the call ended)."""
    before, deadline = len(call.transcript), time.monotonic() + timeout
    await speak(call, text)
    size, since = -1, time.monotonic()
    while not call.ended.is_set():
        now = time.monotonic()
        if now > deadline:
            pytest.fail(f"no reply to {text!r}. Vaani said: {' | '.join(call.transcript)}")
        if len(call.transcript) > before:
            if (total := sum(map(len, call.transcript))) != size:
                size, since = total, now  # she is still talking
            elif now - since >= quiet:
                return
        await asyncio.sleep(0.2)


def card_statuses() -> dict[int, str]:
    """Aarav's card statuses, by a fresh correct verify (never spends an attempt) on one call id: the bank ties the
    session to it."""
    headers = {"Authorization": f"Bearer {os.environ['CORE_BANK_TOKEN']}", "x-call-id": f"e2e-{secrets.token_hex(6)}"}
    with httpx.Client(base_url=CORE_BANK, headers=headers, timeout=5) as c:
        who = c.post("/v1/customers/lookup", json={"phone": AARAV}).json()
        ver = c.post(f"/v1/customers/{who['customer_id']}/verify", json={"dob": AARAV_DOB}).json()
        cards = c.get(f"/v1/customers/{who['customer_id']}/cards", headers={"x-customer-session": ver["session"]})
        return {k["id"]: k["status"] for k in cards.json()}


def test_caller_closes_by_voice():
    """Path 1: "That's all, thank you." after the balance is a goodbye, then the call drops."""
    expected, _, _ = expected_balance()
    rupees = re.match(r".*?\brupees?\b", expected).group(0)

    async def run():
        async with verified_call() as call:
            await speak(call, "What's my balance?")
            await hear(call, rupees, 30)
            await asyncio.sleep(1)
            await speak(call, "That's all, thank you.")
            await hear(call, GOODBYE, 30)
            await hangs_up(call, 10)

    asyncio.run(run())


def test_closing_plus_a_request_does_not_end_by_voice():
    """ "Thanks, and what's my balance?" is a question: it is answered and the call stays up."""
    expected, _, _ = expected_balance()
    rupees = re.match(r".*?\brupees?\b", expected).group(0)

    async def run():
        async with verified_call() as call:
            await speak(call, "Thanks, and what's my balance?")
            await hear(call, rupees, 30)
            await asyncio.sleep(3)
            assert not call.ended.is_set(), f"the call ended. Vaani said: {' | '.join(call.transcript)}"
            assert normalise(GOODBYE) not in normalise(" ".join(call.transcript))

    asyncio.run(run())


def test_idle_caller_is_asked_then_hung_up_on_by_voice():
    """Path 2: after verifying, a silent caller hears the idle question (~15 s), then end_now (~15 s later)."""

    async def run():
        async with verified_call() as call:
            await hear(call, IDLE_CHECK, 25)
            await hear(call, END_NOW, 25)
            await hangs_up(call, 15)

    asyncio.run(run())


def test_idle_question_answered_no_ends_by_voice():
    """ "No, thank you." to the idle question is a goodbye, not a request."""

    async def run():
        async with verified_call() as call:
            await hear(call, IDLE_CHECK, 25)
            await asyncio.sleep(2)  # let her finish the question
            await speak(call, "No, thank you.")
            await hear(call, GOODBYE, 30)
            await hangs_up(call, 10)

    asyncio.run(run())


def test_idle_with_a_question_pending_asks_again_and_blocks_nothing_by_voice():
    """A silent caller with the card question open hears that question again (not the idle one), then end_now.
    Never says yes, so no card is blocked (checked against the core bank)."""
    before = card_statuses()

    async def run():
        async with verified_call() as call:
            await speak(call, "I lost my debit card.")
            await hear(call, "please say yes or no", 30)
            await hear(call, "please say yes or no", 25, times=2)  # the same question, again
            await hear(call, END_NOW, 25)
            await hangs_up(call, 15)
            return normalise(" ".join(call.transcript))

    heard = asyncio.run(run())
    assert "is now blocked" not in heard
    assert normalise(IDLE_CHECK) not in heard, "a pending question is repeated, not swapped for the idle one"
    assert card_statuses() == before, "a card changed status"


@pytest.mark.xfail(strict=False, reason="the LLM may call request_human on an upset caller before the offers: timing")
def test_abuse_after_the_offers_ends_the_call_by_voice():
    """Path 4: two offers spent, then frustration gets the handoff line and end_now. Raises one handoff ticket for
    Aarav (reset with make seed)."""

    async def run():
        async with verified_call() as call:
            for turn in [
                "This is useless.",  # offer 1
                "What's my balance?",
                "What's my balance?",
                "This is stupid.",  # offer 2
                "What's my balance?",
                "What's my balance?",
            ]:
                await reply_to(call, turn)
            await speak(call, "Nonsense.")
            await hear(call, "passed your call to a colleague", 40)
            await hear(call, END_NOW, 30)
            await hangs_up(call, 15)

    asyncio.run(run())
