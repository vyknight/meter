"""Streaming voice blend shared by Meter's live and file modes."""
from contextlib import ExitStack
from dataclasses import dataclass
import threading

import numpy as np
import sounddevice as sd

BLOCK = 512


@dataclass(frozen=True)
class VoiceSettings:
    lower: float = 0.5
    higher: float = 0.5
    metallicity: float = 0.0
    auto_steps: bool = False
    voice_layers: bool = True
    lower_degree: float = 0.25
    higher_degree: float = 1 / 3


class VoiceBlend:
    """Overlap two moving delay taps per voice to shift pitch continuously."""

    def __init__(self, rate):
        self.rate = rate
        self.window = max(4, round(rate * 0.035))
        self.history = np.zeros(self.window + 2, dtype='float32')
        self.position = 0
        self.phases = [0.0, 0.0, 0.0]
        self.voice_level = None
        self.step = 0
        self.hold = 0
        self.base_pitch = None

    def step_ratio(self, source, samples):
        # Estimate periodicity over a short trailing window at roughly 8 kHz.
        stride = max(1, round(self.rate / 8000))
        frame = source[-self.window::stride].astype(float)
        frame -= frame.mean()
        level = float(np.sqrt(np.mean(samples ** 2)))
        if level < 0.002:
            return 1.0
        rate = self.rate / stride
        shortest = max(2, int(rate / 500))
        longest = min(len(frame) // 2, round(rate / 65))
        if shortest >= longest:
            return 1.0
        # Compare equal-length segments so shorter lags receive no extra weight.
        ref = frame[longest:]
        corr = np.correlate(frame, ref, 'valid')[::-1]
        energy = np.concatenate(([0.0], np.cumsum(frame * frame)))
        powers = (energy[len(ref):] - energy[:-len(ref)])[::-1]
        scores = corr / np.sqrt(np.maximum(powers * np.dot(ref, ref), 1e-16))
        peaks = np.where((scores[1:-1] >= scores[:-2]) & (scores[1:-1] > scores[2:]))[0] + 1
        peaks = peaks[peaks >= shortest]
        if not len(peaks) or scores[peaks].max() < 0.76:
            return 1.0
        lag = peaks[scores[peaks] >= 0.94 * scores[peaks].max()][0]
        pitch = rate / lag
        if self.base_pitch is None:
            self.base_pitch = pitch
            self.voice_level = level
        seconds = len(samples) / self.rate
        # Quantize emphasis around the speaker's recent pitch and loudness.
        emphasis = 2 * np.log2(level / self.voice_level) + 4 * np.log2(pitch / self.base_pitch)
        self.hold = max(0, self.hold - seconds)
        if self.hold == 0 and abs(emphasis - self.step) > 0.65:
            next_step = int(np.clip(round(emphasis), -3, 3))
            if next_step != self.step:
                self.step = next_step
                self.hold = 0.12
        self.voice_level += (level - self.voice_level) * (1 - np.exp(-seconds / 0.55))
        self.base_pitch += (pitch - self.base_pitch) * (1 - np.exp(-seconds / 1.5))
        return 2 ** (self.step * 0.35 / 12)

    def process(self, samples, settings):
        source = np.concatenate((self.history, samples))
        index = np.arange(len(samples))
        time = index + self.position
        result = np.zeros(len(samples), dtype='float32')
        ratio = self.step_ratio(source, samples) if settings.auto_steps else 1.0
        voices = ((0, -12 * settings.lower_degree, settings.lower),
                  (1, 12 * settings.higher_degree, settings.higher))
        if not settings.voice_layers:
            voices = ((2, 0, 1.0),) if settings.auto_steps else ()
            if not settings.auto_steps:
                result[:] = samples
        for voice, semitones, gain in voices:
            speed = (1 - ratio * 2 ** (semitones / 12)) / self.window
            for offset in (0, 0.5):
                phase = (self.phases[voice] + index * speed + offset) % 1
                point = len(self.history) + index - phase * self.window - 1
                left = point.astype(int)
                tap = source[left] + (point - left) * (source[left + 1] - source[left])
                result += gain * np.sin(np.pi * phase) ** 2 * tap
            self.phases[voice] = (self.phases[voice] + len(samples) * speed) % 1
        self.history[:] = source[-len(self.history):]
        self.position += len(samples)
        if settings.metallicity:
            carrier = np.cos(2 * np.pi * 65 * time / self.rate)
            result *= 1 + settings.metallicity * (carrier - 1)
        return np.clip(result, -1, 1, out=result)


class LiveSession:
    def __init__(self, mic, output, settings, notices, report_level):
        self.mic, self.output = mic, output
        self.settings = settings
        self.report_level = report_level
        self.notices = notices
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.blocks = None
        self.rate = 0

    def start_recording(self):
        with self.lock:
            self.blocks = []

    def finish_recording(self):
        with self.lock:
            blocks, self.blocks = self.blocks, None
        return self.rate, blocks

    def run(self):
        try:
            with ExitStack() as stack:
                device = self.mic if self.output is None else self.output
                self.rate = int(sd.query_devices(device)['default_samplerate'])
                settings = dict(samplerate=self.rate, blocksize=BLOCK, dtype='float32')
                destination = None
                if self.output is not None:
                    channels = min(2, sd.query_devices(self.output)['max_output_channels'])
                    destination = stack.enter_context(sd.OutputStream(device=self.output, channels=channels, **settings))
                source = stack.enter_context(sd.InputStream(device=self.mic, channels=1, **settings))
                processor = VoiceBlend(self.rate)
                while not self.stop.is_set():
                    samples, overflow = source.read(BLOCK)
                    changed = processor.process(samples[:, 0], self.settings)
                    with self.lock:
                        if self.blocks is not None:
                            self.blocks.append(changed)
                    self.report_level(changed)
                    if destination is not None:
                        destination.write(np.repeat(changed[:, None], channels, axis=1))
        except Exception as exc:
            self.notices.put(f'Audio failed — {exc}')
