#!/usr/bin/env python3
"""Turn screencasts into shareable MP4s: trim, speed up, shrink, transcribe (wizard or CLI).

`vid` or `vid FILE` in a terminal starts the wizard; any option makes it a plain CLI
(`vid -h`). Needs ffmpeg + ffprobe; transcripts need faster-whisper in VIDEO_PYTHON.
Originals are kept; the wizard asks at the very end whether to trash them. Nothing is
deleted, only trashed. Every run is logged to ~/.local/state/vid/history.log.

.env (all optional):
  VIDEO_DIR        folder the wizard starts in (default ~/Videos)
  VIDEO_PLAYER     preview command (default: mpv if installed, else xdg-open)
  VIDEO_MODEL_DIR  folders holding faster-whisper models (space-separated)
  VIDEO_MODEL      default model or transcriber command
  VIDEO_PYTHON     python with faster-whisper (default: $AIML_VENV_PATH, else this one)
  VIDEO_CUDA_LIBS  folders with CUDA 12 libraries (libcublas.so.12) for GPU transcripts
"""
import argparse, json, os, re, shlex, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(os.environ.get("SHCRIPTS_DIR") or Path(__file__).resolve().parents[2])
HISTORY = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "vid/history.log"
VIDEO_OUT = (".mp4", ".mkv", ".mov")
AUDIO_OUT = {".m4a": ["aac", "-b:a", "160k"], ".mp3": ["libmp3lame", "-q:a", "2"]}
FFMPEG = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-stats", "-y"]
WIZARD = False  # the launcher tees output, so isatty() is not enough there

# ── basics ───────────────────────────────────────────────────────────────────

class Fail(Exception): pass

def die(msg): raise Fail(msg)

def paint(code, text, stream=sys.stdout):
    if os.environ.get("NO_COLOR") or not (WIZARD or stream.isatty()): return text
    return f"\033[{code}m{text}\033[0m"

def log(msg, code="36"): print(paint(code, "vid: ", sys.stderr) + msg, file=sys.stderr, flush=True)

def record(kind, text):
    """Append to the recovery log."""
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    with HISTORY.open("a") as f: f.write(f"{time.strftime('%F %T')} {kind:7} {text}\n")

def announce(msg):
    log(msg, "1;35")
    record("ENCODER", msg)

def setting(name):
    value = os.environ.get(name)
    env = ROOT / ".env"
    if value is None and env.is_file():
        m = re.search(rf"^{name}=(.*?)\s*$", env.read_text(), re.M)
        value = m and m[1]
        if value and value[0] in "\"'" and value[-1] == value[0]: value = value[1:-1]
    return value

def expand(path): return Path(os.path.expandvars(path)).expanduser()

def trash(path):
    path = path.absolute()  # the log must say where it was
    tool = ["trash-put"] if shutil.which("trash-put") else ["gio", "trash"]
    if subprocess.run([*tool, "--", str(path)]).returncode: die(f"could not trash {path}")
    record("TRASH", str(path))
    log(f"moved to Trash: {path}", "33")

def publish(made, target):
    if target.exists(): trash(target)
    shutil.move(made, target)
    size = f"{target.stat().st_size / 1e6:.1f} MB"
    record("DONE", f"{target.resolve()} {size}")
    log(f"{target.name}: {size}", "1;32")
    print(target, flush=True)

def run(cmd):
    record("FFMPEG", shlex.join(cmd))
    if not (WIZARD or sys.stderr.isatty()): cmd = [x for x in cmd if x != "-stats"]
    if subprocess.run(cmd).returncode: die("ffmpeg failed")

# ── parsing ──────────────────────────────────────────────────────────────────

def seconds(text):
    if not re.fullmatch(r"(\d+:){0,2}\d+(\.\d+)?|\.\d+", text): die(f"bad time: {text!r}")
    total = 0.0
    for part in text.split(":"): total = total * 60 + float(part)
    return total

def span(text, duration):
    a, sep, b = text.strip().partition("-")
    if not sep: die(f"bad section {text!r}, expected A-B")
    start = seconds(a) if a else 0.0
    end = duration if b in ("", "end") else min(seconds(b), duration)
    if end <= start: die(f"empty section: {text!r}")
    return start, end

def speed(text, duration):
    """"2" -> (None, 2.0); "1:00-3:00=8" -> ((60, 180), 8.0)."""
    section, _, n = text.strip().rpartition("=")
    try: n = float(n.rstrip("x"))
    except ValueError: die(f"bad speed: {text!r}")
    if not 0.1 <= n <= 100: die("speed must be between 0.1 and 100")
    return span(section, duration) if section else None, n

def size_bytes(text):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([KMG])B?", text, re.I)
    if not m: die(f"bad size {text!r}, like 25M")
    return int(float(m[1]) * 1000 ** (" KMG".index(m[2].upper())))

def probe(path):
    def ffprobe(*args):
        r = subprocess.run(["ffprobe", "-v", "error", *args, str(path)], capture_output=True, text=True)
        if r.returncode: die(f"cannot read {path}: {r.stderr.strip()}")
        return r.stdout
    info = json.loads(ffprobe("-show_streams", "-show_format", "-of", "json"))
    try:
        duration = float(info["format"]["duration"])
    except (KeyError, ValueError):  # some browser-recorded webm files have none
        times = ffprobe("-show_entries", "packet=pts_time", "-of", "csv=p=0").split()
        duration = max((float(t.strip(",")) for t in times if t.strip(",") != "N/A"), default=0)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
    return duration, video, audio

# ── encoding ─────────────────────────────────────────────────────────────────

def timeline(start, end, cuts, speeds, base):
    """[(from, to, speed)] covering start..end minus cuts."""
    edges = {start, end} | {t for a, b in cuts + [s for s, _ in speeds] for t in (a, b) if start < t < end}
    edges = sorted(edges)
    out = []
    for a, b in zip(edges, edges[1:]):
        mid = (a + b) / 2
        if b - a < 0.02 or any(x <= mid < y for x, y in cuts): continue
        out.append((a, b, next((n for (x, y), n in speeds if x <= mid < y), base)))
    return out

def graph(source, segs, tracks, want_video, height=None):
    """ffmpeg inputs and filter graph producing [v] and/or [a]."""
    inputs, f, pads = [], [], ""
    for i, (a, b, rate) in enumerate(segs):
        inputs += ["-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(source)]
        if want_video:
            f.append(f"[{i}:v:0]setpts=(PTS-STARTPTS)/{rate}[v{i}]")
            pads += f"[v{i}]"
        if tracks:
            src = "".join(f"[{i}:a:{t}]" for t in range(tracks))
            mix = f"amix=inputs={tracks}:normalize=0," if tracks > 1 else ""
            tempo = []  # atempo sounds right only between 0.5 and 2, so chain it
            while rate > 2: tempo.append("atempo=2"); rate /= 2
            while rate < 0.5: tempo.append("atempo=0.5"); rate /= 0.5
            f.append(f"{src}{mix}asetpts=PTS-STARTPTS,{','.join(tempo + [f'atempo={rate:.6f}'])}[a{i}]")
            pads += f"[a{i}]"
    f.append(f"{pads}concat=n={len(segs)}:v={int(want_video)}:a={int(bool(tracks))}"
             + ("[vc]" if want_video else "") + ("[a]" if tracks else ""))
    if want_video:
        scale = f"-2:'trunc(min({height},ih)/2)*2'" if height else "'trunc(iw/2)*2':'trunc(ih/2)*2'"
        f.append(f"[vc]fps=30,scale={scale},format=yuv420p[v]")
    return inputs, ";".join(f)

@lru_cache
def device(gpu):
    if gpu:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                           capture_output=True, text=True)
        return f"GPU {r.stdout.strip() or 'NVIDIA'} (NVENC)"
    info = Path("/proc/cpuinfo")
    model = re.search(r"model name\s*:\s*(.*)", info.read_text()) if info.exists() else None
    return f"CPU {model[1] if model else 'unknown'} ({os.cpu_count()} threads)"

def gpu_works():
    test = ["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=s=256x256:d=0.1",
            "-c:v", "h264_nvenc", "-f", "null", "-"]
    return subprocess.run(test, capture_output=True).returncode == 0

def render(segs, part, args, src):
    """Write the edited media to part; its extension picks audio or video."""
    duration, video, audio = src
    length = sum((b - a) / rate for a, b, rate in segs)
    tracks = 0 if args.mute else len(audio)
    if args.audio_only:
        codec = AUDIO_OUT.get(part.suffix, ["pcm_s16le"])  # wav: transcript input
        inputs, f = graph(args.input, segs, tracks, False)
        announce(f"audio: {codec[0]} on {device(False)}")
        return run(FFMPEG + inputs + ["-filter_complex", f, "-map", "[a]", "-c:a", *codec, str(part)])

    faststart = [] if part.suffix == ".mkv" else ["-movflags", "+faststart"]
    untouched = (segs == [(0.0, duration, 1.0)] and video["codec_name"] == "h264"
                 and video.get("pix_fmt") == "yuv420p" and len(audio) <= 1
                 and not (args.height or args.cpu)
                 and (not args.size or args.input.stat().st_size <= args.size))
    if untouched:
        acodec = "none" if not tracks else "copy" if audio[0]["codec_name"] == "aac" else "aac"
        announce(f"no video encoder, copying h264 as is; audio: {acodec}")
        return run(FFMPEG + ["-i", str(args.input), "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy",
                             *(["-c:a", acodec] if tracks else ["-an"]), *faststart, str(part)])

    inputs, f = graph(args.input, segs, tracks, True, args.height)
    abitrate = min(128_000, max(32_000, int(args.size * 8 / length * 0.15))) if args.size else 128_000
    sound = ["-map", "[a]", "-c:a", "aac", "-b:a", str(abitrate)] if tracks else ["-an"]
    codec = "h264_nvenc" if args.gpu else "libx264"
    bitrate = None
    for _ in range(4):  # quality first; only if over budget, aim for a bitrate
        if bitrate:
            rate = ["-b:v", str(bitrate), "-maxrate", str(int(bitrate * 1.5)), "-bufsize", str(bitrate * 2)]
            if args.gpu: rate += ["-multipass", "fullres"]
        else:
            rate = ["-rc", "vbr", "-cq", "28", "-b:v", "0"] if args.gpu else ["-crf", "23"]
        announce(f"video: {codec} on {device(args.gpu)}, {f'{bitrate // 1000} kbit/s' if bitrate else 'normal quality'}; "
                 f"audio: {'aac' if tracks else 'none'}; decoding and filters on CPU")
        run(FFMPEG + inputs + ["-filter_complex", f, "-map", "[v]", "-c:v", codec,
                               "-preset", "p5" if args.gpu else "medium", *rate, *sound, *faststart, str(part)])
        got = part.stat().st_size
        if not args.size or got <= args.size: return
        bitrate = int(bitrate * args.size / got * 0.92 if bitrate else
                      args.size * 8 / length * 0.95 - (abitrate if tracks else 0))
        if bitrate < 20_000: break
        log(f"{got / 1e6:.1f} MB is over budget, encoding again", "33")
    die("could not fit the size budget; lower the height, speed up, split or raise it")

# ── transcripts ──────────────────────────────────────────────────────────────

def models():
    """{name: folder} of local faster-whisper models."""
    found = {}
    for d in (setting("VIDEO_MODEL_DIR") or "").split():
        for m in sorted(expand(d).glob("*/model.bin")):
            found.setdefault(m.parent.name.removeprefix("faster-whisper-"), m.parent)
    return found

def default_model():
    local = models()
    return setting("VIDEO_MODEL") or ("large-v3-turbo" if "large-v3-turbo" in local else next(iter(local), "small.en"))

def sidecars(model):
    return [".txt"] if "{audio}" in model else [".txt", ".srt"]  # a custom command gives text only

def transcribe(media, target, tmp, args):
    """Transcribe media into target.txt (and .srt)."""
    work, model, env = str(tmp / "transcript"), args.model, dict(os.environ)
    if "{audio}" in model:  # your own command, e.g. an agent CLI
        wav = str(tmp / "speech.wav")
        run(FFMPEG + ["-i", str(media), "-ac", "1", "-ar", "16000", wav])
        cmd = [a.replace("{audio}", wav).replace("{out}", work + ".txt") for a in shlex.split(model)]
        announce(f"transcribing with: {model}")
    else:
        local = models().get(model) or (expand(model) if expand(model).is_dir() else None)
        venv = os.environ.get("AIML_VENV_PATH")
        python = setting("VIDEO_PYTHON") or (f"{venv}/bin/python" if venv else sys.executable)
        libs = [*(setting("VIDEO_CUDA_LIBS") or "").split(), os.environ.get("LD_LIBRARY_PATH", "")]
        env["LD_LIBRARY_PATH"] = ":".join(filter(None, libs))
        cmd = [python, str(ROOT / "utils/video/transcribe.py"), str(media), str(local or model),
               work, "cpu" if args.cpu else "auto"]
        announce(f"transcribing with faster-whisper {model}, "
                 + (f"from {local}" if local else "not found locally so it may download"))
    record("COMMAND", shlex.join(cmd))
    try: r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, env=env)
    except OSError as e: die(f"cannot run transcriber: {e}")
    if r.returncode: die(f"transcription failed ({r.returncode})")
    if "{audio}" not in model: announce(f"transcribed on {r.stdout.strip()}")
    elif not Path(work + ".txt").exists() and r.stdout.strip(): Path(work + ".txt").write_text(r.stdout)
    for ext in sidecars(model):
        if not Path(work + ext).exists(): die("transcription produced no text")
        publish(work + ext, target.with_suffix(ext))

# ── CLI ──────────────────────────────────────────────────────────────────────

HELP = """
# vid: video or screencast -> shareable MP4
$ vid [FILE]             wizard with previews (needs a terminal)
$ vid FILE [options]     no questions; the original is never changed

# Edit
  -s, --start T        drop everything before T
  -e, --end T          drop everything after T
  -c, --cut A-B        remove a section (repeatable)
  -x, --speed N        speed up everything; A-B=N one section (repeatable)

# Shrink
  -S, --size 25M       stay under this size (K, M, G; 1M = 1,000,000 bytes)
  -H, --height 720     downscale (never upscales)
      --split T,T      split at these times (-S applies to each part)

# Audio and text
  -m, --mute           remove audio
  -a, --audio-only     extract audio (.m4a, or -o name.mp3)
  -T, --transcribe     also write NAME.txt and NAME.srt
      --transcript-only
      --model M        model name or folder, or your own command with {audio}
                       (16 kHz wav) and {out} (text file; or print the text)

# Output
  -o, --output NAME    .mp4 (default), .mkv or .mov; bare names stay beside FILE
  -f, --force          replace existing output (old one goes to Trash)
      --cpu            don't use the GPU (it is skipped anyway if unavailable)
  -y, --yes            no wizard, even with no other options

Times are SS, MM:SS or HH:MM:SS of the ORIGINAL video. A-B may omit a side: 2:00-

# Examples
$ vid rec.webm -s 0:05 -e 4:30 -x 1.5 -S 25M -o demo
$ vid rec.mkv -x 1:00-3:00=8 -c 4:10-4:25 -T
$ vid rec.mkv -y                                  # just convert
$ vid rec.mkv --transcript-only --model 'codex exec "Transcribe {audio} into {out}"'

# Scripting
  stdout: output paths only, one per line. Non-zero exit on failure.
  Recovery log: ~/.local/state/vid/history.log
"""

def show_help():
    for line in HELP.strip("\n").splitlines():
        if line.startswith("# "): line = paint("1;33", line[2:])
        elif line.startswith("$"): line = paint("32", " " + line[1:])
        else: line = re.sub(r"^(  )(-.*?|    --.*?)(  +|$)", lambda m: m[1] + paint("1;36", m[2]) + m[3], line)
        print(line)
    print(f"\nLocal models: {', '.join(models()) or 'none (set VIDEO_MODEL_DIR)'}")

class Parser(argparse.ArgumentParser):
    def error(self, message): die(f"{message} (see vid -h)")

def cli(argv_in):
    p = Parser(add_help=False, allow_abbrev=False)
    p.add_argument("input", type=Path)
    for short_flag, long_flag in (("-s", "--start"), ("-e", "--end"), ("-S", "--size"), ("-o", "--output")):
        p.add_argument(short_flag, long_flag)
    p.add_argument("-H", "--height", type=int)
    p.add_argument("-c", "--cut", action="append", default=[])
    p.add_argument("-x", "--speed", action="append", default=[])
    p.add_argument("--split"); p.add_argument("--model")
    for flags in (["-m", "--mute"], ["-a", "--audio-only"], ["-T", "--transcribe"], ["--transcript-only"],
                  ["-f", "--force"], ["--cpu"], ["-y", "--yes"]):
        p.add_argument(*flags, action="store_true")
    argv = []
    for a in argv_in:  # "-c -0:05" would otherwise be read as an option
        if argv and argv[-1] in ("-c", "--cut", "-x", "--speed") and a.startswith("-"):
            argv[-1] = ("--cut=" if argv[-1] in ("-c", "--cut") else "--speed=") + a
        else: argv.append(a)
    args = p.parse_args(argv)

    if not args.input.is_file(): die(f"no such file: {args.input}")
    args.size = size_bytes(args.size) if args.size else None
    args.transcribe = bool(args.transcribe or args.transcript_only or args.model)
    args.model = args.model or default_model()
    args.audio_only = args.audio_only or args.transcript_only  # cut and speed still apply
    src = duration, video, audio = probe(args.input)
    if duration <= 0: die("cannot determine duration")
    if (args.audio_only or args.transcribe) and (args.mute or not audio): die("no audio to use")
    if not args.audio_only and not video: die("input has no video")

    start = seconds(args.start) if args.start else 0.0
    end = min(seconds(args.end), duration) if args.end else duration
    if end <= start: die(f"nothing left: video is {duration:.1f}s")
    cuts = [span(c, duration) for c in args.cut]
    given = [speed(x, duration) for x in args.speed]
    base = next((n for s, n in reversed(given) if not s), 1.0)
    speeds = sorted((s, n) for s, n in given if s)
    if any(b[0][0] < a[0][1] for a, b in zip(speeds, speeds[1:])): die("speed sections overlap")
    points = sorted(seconds(t.strip()) for t in args.split.split(",")) if args.split else []
    bounds = [start, *[t for t in points if start < t < end], end]
    parts = [s for s in (timeline(a, b, cuts, speeds, base) for a, b in zip(bounds, bounds[1:])) if s]
    if not parts: die("everything was cut")

    ext = ".wav" if args.transcript_only else ".m4a" if args.audio_only else ".mp4"
    allowed = () if args.transcript_only else AUDIO_OUT if args.audio_only else VIDEO_OUT
    if args.output:
        out = Path(args.output).expanduser()
        if os.sep not in args.output: out = args.input.parent / out
        if args.transcript_only and out.suffix in (".txt", ".srt"): out = out.with_suffix(ext)
        elif out.suffix.lower() not in allowed: out = out.with_name(out.name + ext)
    else:
        out = args.input.with_suffix(ext)
        if out.exists() and out.samefile(args.input): out = out.with_name(out.stem + "-share" + ext)
    outs = [out] if len(parts) == 1 else [out.with_name(f"{out.stem}-{i}{out.suffix}") for i in range(1, len(parts) + 1)]

    targets = [] if args.transcript_only else list(outs)
    if args.transcribe: targets += [o.with_suffix(e) for o in outs for e in sidecars(args.model)]
    for o in targets:
        if not o.parent.is_dir(): die(f"no such directory: {o.parent}")
        if o.exists() and o.samefile(args.input): die("output would overwrite the input")
        if o.exists() and not args.force and not (WIZARD and yes(f"{o.name} exists. Replace (old one to Trash)?", False)):
            die(f"{o} exists (use -f or -o)")

    args.gpu = not args.cpu and not args.audio_only and gpu_works()
    if not (args.gpu or args.cpu or args.audio_only): log("GPU unavailable, using CPU", "33")

    record("RUN", f"cd {shlex.quote(os.getcwd())} && {shlex.join(['vid', *argv_in])}")
    made = []
    try:
        for segs, o in zip(parts, outs):
            with tempfile.TemporaryDirectory(dir=o.parent, prefix=".vid-") as d:
                part = Path(d) / ("out" + o.suffix.lower())
                render(segs, part, args, src)
                if not args.transcript_only:
                    publish(part, o)
                    made.append(o)
                    part = o
                if args.transcribe: transcribe(part, o, Path(d), args)
    except (Fail, KeyboardInterrupt) as e:
        record("FAIL", str(e) or "interrupted")
        raise
    return made

# ── wizard ───────────────────────────────────────────────────────────────────

VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi"}
LETTERS = "abcdefghijklmnoprtuwxyz"  # q, s, v are commands
COLUMNS = ("path", "length", "format", "size", "modified", "accessed")
session = {}     # letter -> (path, note): files opened or made in this run
current = None   # video that a bare "v" shows
folder = None    # working folder
order, descending = "modified", True

def short(path): return str(path).replace(str(Path.home()), "~", 1)

def clock(t):
    h, m, s = int(t // 3600), int(t % 3600 // 60), f"{int(t * 10) % 600 / 10:04.1f}".removesuffix(".0")
    return f"{h}:{m:02}:{s}" if h else f"{m}:{s}"

def remember(path, note):
    for key, (known, _) in session.items():
        if known == path.resolve(): return key
    n = len(session)
    key = LETTERS[n % len(LETTERS)] + (str(n // len(LETTERS)) if n >= len(LETTERS) else "")
    session[key] = (path.resolve(), note)
    return key

def to_path(text):
    """A typed or pasted path; relative ones start at the working folder."""
    text = text.strip().strip("'\"")  # dragged-in files arrive quoted
    if text.startswith("file://"): text = unquote(text[7:])
    return folder / Path(text).expanduser()

def find(text, shown=()):
    """A session letter, a number from the list, or a path."""
    if text in session: path = session[text][0]
    elif text.isdigit() and 0 < int(text) <= len(shown): path = shown[int(text) - 1]
    else: path = to_path(text)
    if not path.is_file(): die(f"no such file: {path}")
    return path

def viewing(answer, shown=()):
    """Handle "v" / "v X"; True if the answer was a preview request."""
    if answer != "v" and not answer.startswith("v "): return False
    target = answer[2:].strip()
    if not target and not current: die("nothing to view yet, try v 1")
    path = find(target, shown) if target else current
    player = setting("VIDEO_PLAYER") or ("mpv" if shutil.which("mpv") else "xdg-open")
    try:
        subprocess.Popen([*shlex.split(player), str(path)], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        die(f"cannot run {player}: {e}")
    log(f"opened {path.name}")
    return True

def ask(prompt, check=None, default=""):
    """Prompt until check(answer) passes. An empty answer returns default unchecked."""
    while True:
        answer = input(paint("1;36", prompt) + " ").strip()
        if not answer: return default
        try:
            if viewing(answer): continue
            if check: check(answer)
            return answer
        except (Fail, ValueError) as e:
            log(str(e), "1;31")

def field(label, example, default, check=None):
    """One question; "" means keep the default."""
    return ask(f"{label} ({example}) [{default}]:", check)

def choose(label, options, default):
    def check(text):
        if text not in options: die("choose: " + ", ".join(options))
    return field(f"{label}: {', '.join(options)}", options[1], default, check) or default

def yes(prompt, default=True):
    answer = ask(f"{prompt} [{'Y/n' if default else 'y/N'}]").lower()
    return answer.startswith("y") if answer else default

@lru_cache(maxsize=None)
def details(path, size, mtime, atime):
    """(length, format) for the list, leaving the access time as it was."""
    try:
        duration, video, audio = probe(path)
    except Fail:
        return 0.0, "unreadable"
    finally:
        try: os.utime(path, ns=(atime, mtime))
        except OSError: pass
    codecs = "/".join(s["codec_name"] for s in [video, *audio[:1]] if s)
    res = f" {video['width']}x{video['height']}" if video else ""
    return duration, f"{path.suffix[1:].lower()} {codecs}{res}"

def show():
    """Print the folder and session; returns the listed paths."""
    found = []
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        paths = (Path(base) / n for n in files if not n.startswith("."))
        found += [(p, p.stat()) for p in paths if p.suffix.lower() in VIDEO_EXTS and p.is_file()]
    with ThreadPoolExecutor(8) as pool:
        info = pool.map(lambda x: details(x[0], x[1].st_size, x[1].st_mtime_ns, x[1].st_atime_ns), found)
        rows = [dict(file=p, path=str(p.relative_to(folder)), length=d, format=f, size=st.st_size,
                     modified=st.st_mtime, accessed=st.st_atime) for (p, st), (d, f) in zip(found, info)]
    rows.sort(key=lambda r: r[order], reverse=descending)

    print(f"\n{paint('1;33', short(folder))}  (by {order}, {'high to low' if descending else 'low to high'})")
    width = max((len(r["format"]) for r in rows[:30]), default=6)
    print(paint("1", f"   #    length  {'format':<{width}}       size  modified      accessed      path"))
    for i, r in enumerate(rows[:30], 1):
        when = [time.strftime("%d %b %H:%M" if time.time() - r[k] < 300 * 86400 else "%d %b  %Y",
                              time.localtime(r[k])) for k in ("modified", "accessed")]
        print(f"  {paint('1;33', f'{i:2}')}  {clock(r['length']):>8}  {r['format']:<{width}}  "
              f"{r['size'] / 1e6:6.1f} MB  {when[0]:<12}  {when[1]:<12}  {r['path']}")
    if len(rows) > 30: print(f"  {len(rows) - 30} more: sort, or cd into a subfolder")
    for key, (p, note) in session.items():
        print(f"  {paint('1;35', f'{key:>2}')}  {short(p)}  ({note}{'' if p.exists() else ', gone'})")
    print(paint("2", "number, letter or path | cd DIR | s COLUMN | v N | q"))
    return [r["file"] for r in rows[:30]]

def pick_video(first):
    """Ask for the next video. None means quit."""
    global folder, order, descending
    shown = None
    while True:
        if shown is None: shown = show()
        answer = input(paint("1;36", f"Video (2) [{'1' if first and shown else 'quit'}]:") + " ").strip()
        if answer == "q": return None
        if not answer: return shown[0] if first and shown else None
        command, _, rest = answer.partition(" ")
        try:
            if viewing(answer, shown): continue
            if command == "s" and rest:
                column = next((c for c in COLUMNS if c.startswith(rest.lower())), None)
                if not column: die("sort by: " + ", ".join(COLUMNS))
                descending = not descending if column == order else column not in ("path", "format")
                order, shown = column, None
            elif command == "cd" or to_path(answer).is_dir():
                target = to_path(rest if command == "cd" else answer)
                if not target.is_dir(): die(f"no such folder: {target}")
                folder, shown = target.resolve(), None
            else:
                return find(answer, shown)
        except Fail as e:
            log(str(e), "1;31")

def questions(path):
    """Ask what to do with path; returns CLI arguments."""
    duration, video, audio = probe(path)
    if not video: die("input has no video")
    print(f"\n{paint('1;33', path.name)}: {clock(duration)}, {video['height']}p, "
          f"{path.stat().st_size / 1e6:.1f} MB  (v views it)")
    argv = [str(path)]
    def add(flag, value):
        if value: argv.extend([flag, value])

    add("-s", field("Start at", "0:05", "0:00", seconds))
    add("-e", field("End at", "4:30", clock(duration), seconds))
    sound = choose("Audio", ("keep", "remove", "only"), "keep") if audio else "keep"
    text = choose("Transcribe", ("no", "yes", "only"), "no") if audio and sound != "remove" else "no"
    if text != "no":
        def known(m):
            if m not in models() and "{audio}" not in m and not expand(m).is_dir():
                die("type a listed model, a model folder, or a command with {audio}")
        model = field(f"Model: {', '.join(models())}, folder or command", "small.en", default_model(), known)
        argv += ["--model", model or default_model()]
    media = text != "only"
    if not media: argv.append("--transcript-only")
    else:
        if text == "yes": argv.append("-T")
        if sound != "keep": argv.append("-m" if sound == "remove" else "-a")
    picture = media and sound != "only"

    speeds = field("Speed", "1.5,1:00-3:00=8", "1", lambda t: [speed(x, duration) for x in t.split(",")])
    for x in speeds.split(","): add("-x", x.strip())
    if picture: add("-S", field("Max size", "25M", "no limit", size_bytes))
    if yes("More (cut, downscale, split)?", False):
        cuts = field("Cut out", "4:10-4:25", "nothing", lambda t: [span(c, duration) for c in t.split(",")])
        for c in cuts.split(","): add("-c", c.strip())
        if picture: add("-H", field("Height", "720", video["height"], int))
        points = field("Split at", "5:00,10:00", "no split", lambda t: [seconds(x.strip()) for x in t.split(",")])
        add("--split", points)

    ext = ".txt"
    if media:
        formats = tuple(e[1:] for e in (VIDEO_OUT if picture else AUDIO_OUT))
        ext = "." + choose("Format", formats, formats[0])
    default, n = path.stem, 1
    while path.with_name(default + ext).exists():
        n += 1
        default = f"{path.stem}-{n}"
    name = field("Name", "demo", default) or default
    add("-o", name if name.lower().endswith(ext) else name + ext)
    print("\n  " + paint("32", shlex.join(["vid", *argv, "-y"])))
    if not yes("Go?"): die("cancelled")
    return [*argv, "-y"]

def wizard(path=None):
    global current, folder
    folder = expand(setting("VIDEO_DIR") or "~/Videos")
    if not folder.is_dir(): folder = Path.cwd()
    first, used = True, set()  # used: originals that produced something
    while True:
        path = path or pick_video(first)
        if not path: break
        first = False
        try:
            key = remember(path, "original")
            current = path.resolve()
            made = cli(questions(current))
            if made:
                if session[key][1] == "original": used.add(current)
                keys = [remember(o, f"from {key}") for o in made]
                current = made[0].resolve()
                log(f"saved as {', '.join(keys)}; type v to view", "1;32")
        except Fail as e:  # a bad file or a "no" must not end the session
            log(str(e), "1;31")
        path = None

    for original in sorted(used):
        if original.exists() and yes(f"Move original {short(original)} to Trash?", False):
            try: trash(original)
            except Fail as e: log(str(e), "1;31")
    if session: log(f"log: {short(HISTORY)}")

def main():
    global WIZARD
    argv = sys.argv[1:]
    if {"-h", "--help"} & set(argv): return show_help()
    file_only = len(argv) == 1 and not argv[0].startswith("-")
    if (not argv or file_only) and sys.stdin.isatty():
        WIZARD = True
        if argv and not Path(argv[0]).is_file(): die(f"no such file: {argv[0]}")
        wizard(Path(argv[0]) if argv else None)
    elif argv:
        cli(argv)
    else:
        show_help()
        sys.exit(1)

if __name__ == "__main__":
    try: main()
    except Fail as e: log(str(e), "1;31"); sys.exit(1)
    except (KeyboardInterrupt, EOFError): log("interrupted", "1;31"); sys.exit(130)
