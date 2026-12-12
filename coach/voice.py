"""Acoustic voice analysis, ported from the my-voice-analysis approach.

my-voice-analysis (Shahabks) runs the de Jong & Wempe (2009) Praat script
"syllable nuclei": intensity peaks that are loud enough, separated by a dip,
and voiced = syllables. From syllables + silences it derives rate of speech,
articulation rate, pauses and pitch statistics. Same idea here, in Parselmouth.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import parselmouth


class AudioError(Exception):
    pass


async def _ffmpeg(*args: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise AudioError(f"ffmpeg failed: {err.decode(errors='ignore')[-400:]}")


async def prepare(src: Path, workdir: Path) -> dict[str, Path]:
    """m4a/ogg/mp3/... -> 16 kHz mono WAV (for Praat) + small Opus files (for Whisper upload)."""
    wav = workdir / "speech.wav"
    upload = workdir / "speech.ogg"
    probe = workdir / "probe.ogg"
    await _ffmpeg("-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav))
    # Opus at 32 kbps is about 0.24 MB/min, so long recordings stay under Groq's upload limit.
    await _ffmpeg("-i", str(wav), "-c:a", "libopus", "-b:a", "32k", str(upload))
    await _ffmpeg("-i", str(wav), "-t", "30", "-c:a", "libopus", "-b:a", "32k", str(probe))
    return {"wav": wav, "upload": upload, "probe": probe}


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """[start, end) index ranges where mask is True."""
    padded = np.concatenate([[False], mask, [False]]).astype(int)
    diff = np.diff(padded)
    return list(zip(np.where(diff == 1)[0], np.where(diff == -1)[0]))


def analyze_voice(
    wav_path: Path,
    silence_db: float = 25.0,   # same defaults as the de Jong & Wempe script
    min_pause: float = 0.3,
    min_dip: float = 2.0,
) -> dict:
    snd = parselmouth.Sound(str(wav_path))
    total = float(snd.get_total_duration())
    if total < 3:
        raise AudioError("Recording is too short (under 3 seconds).")

    intensity = snd.to_intensity(minimum_pitch=50.0, time_step=0.01)
    iv = intensity.values[0]
    times = intensity.xs()
    dt = float(intensity.dx)

    # Silence threshold: 99th percentile minus silence_db (as in the Praat script).
    threshold = max(float(np.quantile(iv, 0.99)) - silence_db, float(iv.min()))
    sounding = iv > threshold

    # Pauses = silent runs >= min_pause, excluding leading and trailing silence.
    silent_runs = [(s, e) for s, e in _runs(~sounding) if (e - s) * dt >= min_pause]
    if silent_runs and silent_runs[0][0] == 0:
        silent_runs = silent_runs[1:]
    if silent_runs and silent_runs[-1][1] >= len(iv):
        silent_runs = silent_runs[:-1]
    pause_lens = [(e - s) * dt for s, e in silent_runs]

    sound_idx = np.where(sounding)[0]
    if len(sound_idx) == 0:
        raise AudioError("No speech detected in the recording.")
    speech_span = (sound_idx[-1] - sound_idx[0] + 1) * dt
    phonation_time = max(speech_span - sum(pause_lens), 0.1)

    # Pitch.
    pitch = snd.to_pitch(time_step=0.01, pitch_floor=60.0, pitch_ceiling=500.0)
    f0_all = pitch.selected_array["frequency"]
    p_times = pitch.xs()

    # Syllable nuclei: local intensity peaks above threshold, with a dip
    # of >= min_dip dB before the next peak, located in a voiced frame.
    peaks = [
        i for i in range(1, len(iv) - 1)
        if iv[i] > threshold and iv[i] > iv[i - 1] and iv[i] >= iv[i + 1]
    ]
    nuclei = []
    for j, p in enumerate(peaks):
        if j + 1 < len(peaks):
            q = peaks[j + 1]
            if iv[p] - iv[p:q + 1].min() < min_dip:
                continue
        k = int(np.clip(np.searchsorted(p_times, times[p]), 0, len(f0_all) - 1))
        if f0_all[k] > 0:
            nuclei.append(p)
    syllables = len(nuclei)

    f0 = f0_all[f0_all > 0]
    if len(f0) >= 20:
        semitones = 12 * np.log2(f0 / 100.0)
        pitch_stats = {
            "f0_mean_hz": round(float(f0.mean()), 1),
            "f0_median_hz": round(float(np.median(f0)), 1),
            "f0_min_hz": round(float(np.quantile(f0, 0.05)), 1),
            "f0_max_hz": round(float(np.quantile(f0, 0.95)), 1),
            # Expressiveness in semitones, so it doesn't depend on voice height.
            "pitch_variability_st": round(float(semitones.std()), 2),
            "pitch_range_st": round(float(np.quantile(semitones, 0.95) - np.quantile(semitones, 0.05)), 1),
        }
    else:
        pitch_stats = {k: None for k in (
            "f0_mean_hz", "f0_median_hz", "f0_min_hz", "f0_max_hz",
            "pitch_variability_st", "pitch_range_st")}

    loud = iv[sounding]
    return {
        "duration_s": round(total, 1),
        "speaking_time_s": round(phonation_time, 1),
        "syllables": syllables,
        "rate_of_speech_syl_s": round(syllables / speech_span, 2),        # incl. pauses
        "articulation_rate_syl_s": round(syllables / phonation_time, 2),  # excl. pauses
        "speech_to_total_ratio": round(phonation_time / speech_span, 2),
        "pauses": len(pause_lens),
        "pauses_per_min": round(len(pause_lens) / (speech_span / 60), 1),
        "long_pauses_over_2s": sum(1 for p in pause_lens if p > 2.0),
        "mean_pause_s": round(float(np.mean(pause_lens)), 2) if pause_lens else 0.0,
        "loudness_variability_db": round(float(loud.std()), 1) if len(loud) else None,
        **pitch_stats,
    }
