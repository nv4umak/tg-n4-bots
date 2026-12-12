# 🎙 Public speaking coach bot

A Telegram bot. You send a recording (m4a, voice message, mp3…) in Russian or English, pick the context, and get the transcript as a file plus a separate, strict message from each agent. Then you get **one focus per category for the week**, and every new recording checks whether it's fixed.

| Context | Judged on |
|---|---|
| 📚 English class | Grammar, natural phrasing, direct answers with a reason and example |
| 💼 HR interview | UX Researcher / Designer interview: STAR, process, impact, UX vocabulary |
| ⚔️ BP debate | British Parliamentary: role, signposting, claim → mechanism → impact → weighing |
| 🎤 Speech | Hook, one core message, structure, storytelling |
| 📄 Transcript only | Nothing: you just get the `.txt` file, and the recording isn't saved |

## Agents

Each one reads the transcript on its own and sends one message that starts with a score out of 10 (`coach/agents.py`).

| Agent | Checks |
|---|---|
| ✂️ Conciseness | The 1-3 parts where you'd save the most time, with a shorter version. Seconds saved are computed from the timestamps. |
| 🏗 Structure | One framework, part by part: Argument (debate), CSAT (HR), and the best fit of SCQA / Minto Pyramid / Argument for speech and class |
| 🔤 English tutor | Mistakes and unnatural phrases. For a Russian recording it checks the Russian. |
| 🎙 Speech coach | Words per minute, fillers per minute, top 3 fillers. Measured, no LLM. |

CSAT here means Context → Situation → Action → Takeaway. Edit `FRAMEWORKS` and `CONTEXT_FRAMEWORKS` to change the frameworks.

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in BOT_TOKEN, GROQ_API_KEY, ALLOWED_USER_IDS
.venv/bin/python bot.py
```

This needs `ffmpeg` installed (`brew install ffmpeg`).

## How it works

1. **ffmpeg** converts the audio to a 16 kHz WAV, plus a small Opus file for upload.
2. **Voice metrics** (`coach/voice.py`) use the my-voice-analysis method (de Jong & Wempe syllable nuclei, via Parselmouth/Praat): syllables, rate of speech, articulation rate, pauses, pitch variability in semitones, and loudness variability.
3. **Transcription**: Groq Whisper with word timestamps. It runs once on the first 30 s to detect the language, then on the full recording with a **filler-heavy prompt in that language**, so Whisper keeps "um / ээ / типа" instead of cleaning them out.
4. **Fillers** (`coach/fillers.py`): hesitation sounds vs soft fillers (like, как бы, вот…), repeated words, words per minute, and *mid-sentence stalls* vs *pauses after a sentence*.
5. **Agents** run in parallel. If one fails, the others still send.
6. **Weekly focus coach** (Groq LLM, strict JSON schema): scores communication, language and content, gives a win, checks the active focus, and gives 1 drill per category.
7. **Progress** (SQLite in `data/coach.db`): a focus goes active → 🟢 looks fixed → 🏆 **solved** after `SOLVE_STREAK` (default 2) clean recordings in a row. A failed check resets the streak. Solved mistakes that come back are flagged ↩️.

## Commands

- `/focus`: this week's 3 focuses, check history (🔴🟡🟢), and buttons to swap a focus
- `/progress`: score trends, voice trends, solved list, average score by context
- Add the caption `class`, `debate`, `speech`, `hr` or `transcript` to a recording to skip the context question.

## Limits

- Telegram bots can download files of 20 MB at most (about 20 min of m4a at 128 kbps).
- Language mistakes come from the transcript, and Whisper sometimes "fixes" grammar, so small slips can be missed.
- Soft fillers are matched as words, so a real "I like it" also counts as "like".

---

# 🎵 YouTube → MP3 bot

A separate bot in `yt2mp3_bot.py`. Send it a YouTube link (video, Shorts, youtu.be, YouTube Music) and it replies with just the mp3, named after the video. Several links in one message work too.

```bash
# .env: BOT_TOKEN_YT2MP3=...  (a different bot from the coach)
.venv/bin/python yt2mp3_bot.py
```

- Needs `ffmpeg` and a JavaScript runtime for YouTube: `node` 22+ or `deno`.
- Telegram bots can upload 50 MB at most. Audio is 192 kbps, and the bitrate drops for videos over about 33 minutes so the file fits (up to about 3.3 hours).
- `ALLOWED_USER_IDS` limits who can use it, same as the coach. Empty means anyone.
- If downloads start failing, YouTube probably changed something: `.venv/bin/pip install -U "yt-dlp[default]"`.
