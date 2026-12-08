"""Blend a feminized and masculinized copy of a voice to obscure the speaker's gender.

Usage: python dual_gender.py input.mp3 output.mp3 [--fem-pitch 230] [--masc-pitch 100]
Input: mp3, wav, flac, ogg, plus m4a/aac on macOS (via afconvert). Output: mp3, wav, flac, ogg.
"""
import argparse
import os
import subprocess
import sys
import tempfile

import numpy as np
import parselmouth
import soundfile as sf
from parselmouth.praat import call


def change_gender(snd, formant_ratio, pitch_median, pitch_range):
    # Praat args: min/max pitch for analysis (Hz), formant shift ratio,
    # new pitch median (Hz), pitch range factor, duration factor
    return call(snd, "Change gender", 75, 600, formant_ratio, pitch_median, pitch_range, 1.0)


def load_audio(path):
    if not os.path.isfile(path):
        sys.exit(f"Input not found: {path}")
    try:
        return sf.read(path, always_2d=True)
    except sf.LibsndfileError:
        # Formats libsndfile can't read (e.g. m4a/AAC): convert with macOS afconvert
        with tempfile.TemporaryDirectory() as tmp:
            wav = os.path.join(tmp, "in.wav")
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16", path, wav], check=True)
            return sf.read(wav, always_2d=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--fem-pitch", type=float, default=190)
    p.add_argument("--masc-pitch", type=float, default=140)
    p.add_argument("--fem-formant", type=float, default=1.03)
    p.add_argument("--masc-formant", type=float, default=0.97)
    p.add_argument("--pitch-range", type=float, default=0.7, help="<1 flattens intonation")
    p.add_argument("--fem-weight", type=float, default=0.5)
    a = p.parse_args()

    data, sr = load_audio(a.input)
    snd = parselmouth.Sound(data.mean(axis=1), sampling_frequency=sr)

    fem = change_gender(snd, a.fem_formant, a.fem_pitch, a.pitch_range).values[0]
    masc = change_gender(snd, a.masc_formant, a.masc_pitch, a.pitch_range).values[0]

    n = min(len(fem), len(masc))
    mix = a.fem_weight * fem[:n] + (1 - a.fem_weight) * masc[:n]
    mix *= 0.9 / max(np.abs(mix).max(), 1e-9)

    sf.write(a.output, mix, int(snd.sampling_frequency))


if __name__ == "__main__":
    main()
