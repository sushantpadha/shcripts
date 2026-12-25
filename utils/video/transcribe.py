"""faster-whisper on one file, writing OUT.txt and OUT.srt. Run by scripts/video/vid.py with VIDEO_PYTHON.

Args: AUDIO MODEL OUT auto|cpu. Prints the device and language used.
"""
import subprocess
import sys

audio, model, out, wanted = sys.argv[1:]

import numpy as np
from faster_whisper import WhisperModel

# decode with system ffmpeg: faster-whisper's own decoder failed with the installed PyAV
raw = subprocess.check_output(["ffmpeg", "-v", "error", "-nostdin", "-i", audio,
                               "-ac", "1", "-ar", "16000", "-f", "f32le", "-"])

def stamp(t):
    ms = round(t * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

for device, kind in ([("cuda", "int8_float16")] if wanted == "auto" else []) + [("cpu", "int8")]:
    try:
        whisper = WhisperModel(model, device=device, compute_type=kind)
        segments, info = whisper.transcribe(np.frombuffer(raw, np.float32), vad_filter=True)
        lines = [(s.start, s.end, s.text.strip()) for s in segments]
        break
    except Exception as e:
        if device == "cpu":
            raise
        print(f"GPU transcription failed ({e}), using CPU", file=sys.stderr)

with open(out + ".txt", "w") as f:
    f.writelines(text + "\n" for _, _, text in lines)
with open(out + ".srt", "w") as f:
    f.writelines(f"{i}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n" for i, (a, b, text) in enumerate(lines, 1))
print(f"{device} ({kind}), language {info.language}, {len(lines)} lines")
