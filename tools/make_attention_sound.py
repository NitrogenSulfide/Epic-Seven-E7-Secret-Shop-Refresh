"""Generate e7_gui_assets/attention.wav, the "Needs attention" alert tone.

Original synthesized sound (no samples): three short descending two-tone beeps,
stereo 16-bit 44.1 kHz, peak-matched to end.wav so it is no louder than the
other session sounds. Run: python tools/make_attention_sound.py
"""
import array
import math
import wave
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / 'e7_gui_assets'
RATE = 44100


def peak(path):
    with wave.open(str(path)) as source:
        samples = array.array('h', source.readframes(source.getnframes()))
    return max(abs(s) for s in samples) / 32767


def tone(freq, seconds, level):
    count = int(RATE * seconds)
    fade = int(RATE * .008)
    out = []
    for i in range(count):
        envelope = min(1, i / fade, (count - i) / fade) * math.exp(-3 * i / count)
        value = math.sin(2 * math.pi * freq * i / RATE) + .25 * math.sin(4 * math.pi * freq * i / RATE)
        out.append(value / 1.25 * envelope * level)
    return out


def main():
    level = peak(ASSETS / 'end.wav')
    gap = [0.0] * int(RATE * .05)
    mono = []
    for _ in range(3):
        mono += tone(988, .09, level) + tone(740, .12, level) + gap
    frames = array.array('h')
    for value in mono:
        sample = int(max(-1, min(1, value)) * 32767)
        frames.extend((sample, sample))
    with wave.open(str(ASSETS / 'attention.wav'), 'wb') as target:
        target.setnchannels(2)
        target.setsampwidth(2)
        target.setframerate(RATE)
        target.writeframes(frames.tobytes())


if __name__ == '__main__':
    main()
