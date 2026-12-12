# 🎙 Public speaking coach bot

A Telegram bot. You send a recording (m4a, voice message, mp3…) in Russian or English, pick the context, and get coached in 3 categories, with **one focus per category for the week**. Every new recording checks whether the focus is fixed.

| Context | Judged on |
|---|---|
| 💼 HR interview | UX Researcher / Designer interview: STAR, process, impact, UX vocabulary |
| ⚔️ BP debate | British Parliamentary: role, signposting, claim → mechanism → impact → weighing |
| 🎤 Speech | Hook, one core message, structure, storytelling |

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
5. **Coach** (Groq LLM, strict JSON schema): scores communication, language and content, gives a win, checks the active focus, and gives 1 drill per category.
6. **Progress** (SQLite in `data/coach.db`): a focus goes active → 🟢 looks fixed → 🏆 **solved** after `SOLVE_STREAK` (default 2) clean recordings in a row. A failed check resets the streak. Solved mistakes that come back are flagged ↩️.

## Commands

- `/focus`: this week's 3 focuses, check history (🔴🟡🟢), and buttons to swap a focus
- `/progress`: score trends, voice trends, solved list, average score by context
- Add the caption `hr`, `debate` or `speech` to a recording to skip the context question.

## Limits

- Telegram bots can download files of 20 MB at most (about 20 min of m4a at 128 kbps).
- Language mistakes come from the transcript, and Whisper sometimes "fixes" grammar, so small slips can be missed.
