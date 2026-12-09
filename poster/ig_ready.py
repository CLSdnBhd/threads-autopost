#!/usr/bin/env python3
"""Make a reel video match Instagram/Facebook's preferred upload format.

Instagram re-compresses hard (blurry reels) when a file is off-spec, e.g. 96 kHz audio,
60 fps, very high bitrate, no colour tags, or the index (moov) at the end of the file.
This checks the file with ffprobe and, only if something is off, writes a fixed copy:
  H.264 High, yuv420p, 1080x1920 max, <=30 fps, ~8 Mbps (VBR, capped 10 Mbps),
  BT.709 colour tags, AAC 48 kHz 192k, moov at the front.
A file that only lacks colour tags / fast-start is fixed WITHOUT re-encoding (no quality loss).
If ffmpeg isn't installed it returns the original file unchanged.

  python3 poster/ig_ready.py <video> [--out fixed.mp4]   check (and fix) one file
"""
import json, os, shutil, subprocess, sys, tempfile

MAX_FPS = 30
MAX_KBPS = 10000


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def moov_first(path):
    with open(path, "rb") as f:
        head = f.read(4 * 1024 * 1024)
    m, d = head.find(b"moov"), head.find(b"mdat")
    return m != -1 and (d == -1 or m < d)


def problems(path):
    """Return (needs_reencode_reasons, needs_remux_reasons)."""
    info = probe(path)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    enc, mux = [], []
    if v is None:
        return ["no video stream"], []
    num, den = (v.get("r_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den or 1)
    if v.get("codec_name") != "h264":
        enc.append(f"codec {v.get('codec_name')}")
    if v.get("pix_fmt") != "yuv420p":
        enc.append(f"pixel format {v.get('pix_fmt')}")
    if fps > MAX_FPS + 0.5:
        enc.append(f"{fps:g} fps")
    if int(v.get("width", 0)) > 1080 or int(v.get("height", 0)) > 1920:
        enc.append(f"{v.get('width')}x{v.get('height')}")
    kbps = int(v.get("bit_rate") or info["format"].get("bit_rate") or 0) // 1000
    if kbps > MAX_KBPS:
        enc.append(f"{kbps} kbps video")
    if a is not None and (a.get("codec_name") != "aac" or int(a.get("sample_rate", 0)) not in (44100, 48000)):
        enc.append(f"audio {a.get('codec_name')} {a.get('sample_rate')} Hz")
    if v.get("color_transfer") in (None, "unknown") or v.get("color_primaries") in (None, "unknown"):
        mux.append("no colour tags")
    if not moov_first(path):
        mux.append("index at end")
    return enc, mux


TAGS = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]


def fix(path, out):
    enc, mux = problems(path)
    if not enc and not mux:
        return path, []
    if enc:
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", path,
               "-vf", f"scale='min(1080,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease:flags=lanczos,"
                      f"fps={MAX_FPS},format=yuv420p,"
                      "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709",
               "-c:v", "libx264", "-profile:v", "high", "-level", "4.1", "-preset", "slow",
               "-b:v", "8M", "-maxrate", "10M", "-bufsize", "16M", "-g", "60",
               *TAGS, "-c:a", "aac", "-ar", "48000", "-b:a", "192k", "-ac", "2",
               "-movflags", "+faststart", out]
    else:  # tags / fast-start only: copy streams, no quality loss
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", path, "-c", "copy",
               "-bsf:v", "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1",
               "-movflags", "+faststart", out]
    subprocess.run(cmd, check=True)
    return out, enc + mux


def ready(path):
    """Return (path_to_upload, list_of_fixes). Never raises: falls back to the original."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return path, []
    try:
        out = os.path.join(tempfile.mkdtemp(prefix="igready-"), os.path.basename(path))
        return fix(path, out)
    except Exception as e:
        print(f"  ig_ready: couldn't fix {os.path.basename(path)} ({str(e)[:120]}); uploading original")
        return path, []


if __name__ == "__main__":
    src = sys.argv[1]
    if "--out" in sys.argv:
        p, fixes = fix(src, sys.argv[sys.argv.index("--out") + 1])
    else:
        p, fixes = ready(src)
    print(("fixed: " + ", ".join(fixes) + f" -> {p}") if fixes else "already Instagram-ready")
