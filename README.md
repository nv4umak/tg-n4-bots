# 🧭 Mentor bots

Telegram bots that act as a personal mentor. Each bot works in one domain, and they all share the same **Mentor Core**.
The goal is not to hand out answers but to build the user's own competence: practise, get honest feedback, revise,
reflect, and track what you can actually do, with evidence.

The full methodology is in [`docs/MENTOR_SYSTEM.md`](docs/MENTOR_SYSTEM.md).

```
mentor/                  Mentor Core: the same for every bot
  core.md                the methodology as the system prompt: principles, roles, modes, learning loop, assessment
  engine.py              the single agent: one LLM call per turn -> reply + memory updates, with evidence guardrails
  memory.py              SQLite: profile, competencies, plan, attempts, reflections, learning loop, chat
  analyst.py             performance analyst: plateaus, recurring mistakes, hint dependence (computed, no LLM)
  domain.py              Domain Pack loader and the tools interface
  telegram.py            commands, chat, voice and audio handling, shared by all bots
  views.py               /profile, /plan, /progress
  llm.py, audio.py       Groq chat and Whisper, ffmpeg
domains/
  public_speaking/       🎙 Public Speaking (see below)
  fitness/               🏋️ Fitness: strength training, progression, recovery
  adhd/                  🧠 ADHD Coach: executive function skills through small experiments
  _template/             copy this to add a domain
yt2mp3_bot.py            a separate utility bot, not a mentor
```

## How the mentor works

Each message is **one turn of one agent**. The system prompt is Mentor Core + Domain Pack. The last message carries
the **MENTOR STATE**: profile, plan, current competency levels, the running task, recent attempts, reflections and
the analyst's signals. The model returns the reply and the memory updates as JSON, and the code applies them.

- **Modes**: EXPLORE, DIAGNOSE, LEARN, PRACTICE, REVIEW, REFLECT. The mentor picks one each turn. Use `/practice`,
  `/learn`, `/review`, `/diagnose`, `/reflect` or `/explore` (optionally followed by text) to choose it yourself.
- **Learning loop**: challenge, independent attempt, feedback on ONE thing, reference example, revision, reflection,
  progress update. The running task and the number of hints given are stored.
- **Evidence guardrails** (enforced in code, not just asked for in the prompt):
  - a level changes only with evidence: an attempt this turn, or DIAGNOSE/REVIEW mode;
  - it moves one step at a time;
  - level 4 needs an attempt without hints, and level 5 needs success without hints on two different tasks;
  - unknown competency ids are dropped, and hints given on a task can't be un-given.
- **Attempts** store the user's actual words or transcript, never the model's summary. Revisions are linked to the original.
- **Analyst signals** are fed back to the mentor:
  - a plateau (4+ attempts at the same level), so it diagnoses the cause instead of giving more of the same;
  - recurring mistakes;
  - hint dependence;
  - no revisions;
  - inactivity;
  - a foundation gap (an unmet dependency).

## Domain Pack: 🎙 Public Speaking

- 11 competencies with dependencies: core message, structure, argumentation, storytelling, conciseness, fluency,
  vocal delivery, language accuracy, natural language, audience fit, impromptu.
- Scenarios: 📚 English class, 💼 job interview (UX by default), ⚔️ BP debate, 🎤 speech.
- Knowledge sections, with rules of thumb and conventions labelled as such:
  - frameworks (PREP, SCQA, Minto, STAR, BP argument);
  - mistakes by level;
  - annotated reference answers;
  - a practice library;
  - level rubrics;
  - a roadmap;
  - sources.

**Recordings.** Send audio (voice message, m4a, mp3…) and pick what it was. You can also put a word in the caption
to skip the question: `class`, `interview`, `debate`, `speech`, `transcript`.
1. ffmpeg converts the audio, and **Praat** measures voice (de Jong & Wempe syllable nuclei): pace, articulation,
   pauses and pitch variability.
2. **Whisper** transcribes with a filler-heavy prompt in the detected language, so "um / ээ / типа" are kept.
   The transcript is sent as a `.txt` file.
3. **Specialist checkers** run in parallel: conciseness (seconds saved, computed from timestamps), structure
   (the best-fitting framework), language (quotes checked against the transcript) and delivery (measured, no LLM).
4. Their findings go to the **mentor as evidence**. You get **one** priority plus a next action, and the full
   findings are behind 🔍 **Details**. `/progress` also shows voice trends across recordings.
5. **💬 Message to mentor** transcribes the audio and treats it as a normal chat message.
   **📄 Transcript only** just returns the text.

## Domain Pack: 🏋️ Fitness

- Strength training for health and physique, with limited time per session.
- 10 competencies:
  - technique, effort control (RIR), training log, progressive overload;
  - session design, program balance, recovery, nutrition basics;
  - consistency, self-programming.
- The mentor reviews workout logs sent as text, and voice messages are transcribed.
- It changes a routine only for a listed reason (a missing movement pattern, joint pain, a real plateau, equipment
  or schedule changes, motivation), and then with the smallest change.
- Knowledge is based on WHO 2020, the ACSM position stand and meta-analyses on volume, frequency, rest and protein.
  Numbers are labelled as averages.
- Token: `BOT_TOKEN_FITNESS`.

## Domain Pack: 🧠 ADHD Coach

- Coaching for adults with ADHD. Your "work" is real life: you run small experiments (3-7 days, logged ✅/❌)
  and the mentor reviews what actually happened.
- 11 competencies:
  - knowing your ADHD, external brain (capture system), getting started;
  - planning and priorities, time management, focus and distraction;
  - emotional regulation, routines and habits, energy basics;
  - self-advocacy, self-coaching.
- The coaching style is set in the pack: very short messages, one tiny step at a time, no shame, and a failed
  experiment counts as data. It designs for bad days and outside cues rather than willpower.
- Safety rules:
  - it never diagnoses or advises on medication (it refers you to your prescriber);
  - it suggests a professional for low mood, anxiety or burnout;
  - mentions of self-harm get crisis guidance first.
- Sources: NICE NG87, the World Federation of ADHD consensus statement (2021), CBT for adult ADHD (Safren,
  Solanto) and implementation intentions. Popular ideas (rejection sensitivity, body doubling, the
  "interest-based nervous system") are marked as having limited evidence.
- Token: `BOT_TOKEN_ADHD`.

## Run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env     # GROQ_API_KEY, BOT_TOKEN_PUBLIC_SPEAKING, BOT_TOKEN_FITNESS, BOT_TOKEN_ADHD, ALLOWED_USER_IDS
.venv/bin/python -m mentor                    # every domain that has a token
.venv/bin/python -m mentor public_speaking    # just one
```

This needs `ffmpeg` (`brew install ffmpeg`). Plain `BOT_TOKEN` still works for the public speaking bot.

Commands: `/profile` · `/plan` · `/progress` · `/practice` · `/learn` · `/review` · `/diagnose` · `/reflect` ·
`/explore` · `/forget` (deletes your data in this bot).

## Add a domain

1. Copy `domains/_template` to `domains/<name>` and fill in `domain.toml` (competency map) and the `.md` sections.
   [`domains/_template/README.md`](domains/_template/README.md) explains each file.
2. Optional: add `tools.py` for domain abilities (see `domains/public_speaking/tools.py`).
3. Create a bot with @BotFather, add `BOT_TOKEN_<NAME>` to `.env`, then restart. The core doesn't change.

## Limits

- Telegram bots can download files of 20 MB at most (about 20 min of m4a at 128 kbps).
- The whole Domain Pack goes into every prompt (about 6k tokens with the core). Keep packs dense.
- Language mistakes in recordings come from the transcript, and Whisper sometimes "fixes" grammar.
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
