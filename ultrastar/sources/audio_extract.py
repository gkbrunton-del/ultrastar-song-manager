"""ffmpeg steps for a downloaded video: the song's MP3, and a silent copy of
the video (UltraStar plays the MP3; the song folders keep the video without
sound).  Uses the system ffmpeg (winget Gyan.FFmpeg puts it on PATH) and
falls back to the one bundled with the imageio-ffmpeg package."""
import glob
import os
import shutil
import subprocess


def find_ffmpeg():
    """-> path of ffmpeg, or None."""
    p = shutil.which("ffmpeg")
    if p:
        return p
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        for pat in (os.path.join(local, "Microsoft", "WinGet", "Links", "ffmpeg.exe"),
                    os.path.join(local, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*",
                                 "*", "bin", "ffmpeg.exe"),
                    r"C:\ffmpeg\bin\ffmpeg.exe"):
            hits = sorted(glob.glob(pat))
            if hits:
                return hits[-1]
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _run(cmd):
    flags = 0x08000000 if os.name == "nt" else 0          # no console window
    r = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                       creationflags=flags)
    if r.returncode != 0:
        tail = "\n".join((r.stderr or "").strip().splitlines()[-6:])
        raise RuntimeError(f"ffmpeg failed ({r.returncode}):\n{tail}")


def mp3_cmd(ffmpeg, video, mp3, artist="", title=""):
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", video,
           "-vn", "-map", "0:a:0", "-c:a", "libmp3lame", "-b:a", "320k"]
    if artist:
        cmd += ["-metadata", f"artist={artist}"]
    if title:
        cmd += ["-metadata", f"title={title}"]
    return cmd + [mp3]


def silent_video_cmd(ffmpeg, video, out, copy=True):
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", video,
           "-map", "0:v:0", "-an"]
    if copy:
        cmd += ["-c:v", "copy"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p"]
    return cmd + ["-movflags", "+faststart", out]


def extract_mp3(video, mp3, artist="", title="", ffmpeg=None):
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    _run(mp3_cmd(ffmpeg, video, mp3, artist, title))
    return mp3


def silent_video(video, out, vcodec="", ffmpeg=None):
    """Copy the video without its sound to out (.mp4).  H.264 is copied as it
    is (no quality loss); anything else is re-encoded to H.264."""
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found (winget install Gyan.FFmpeg)")
    h264 = (vcodec or "").lower().startswith(("avc", "h264"))
    if h264:
        try:
            _run(silent_video_cmd(ffmpeg, video, out, copy=True))
            return out
        except RuntimeError:
            pass
    _run(silent_video_cmd(ffmpeg, video, out, copy=False))
    return out


def find_ffprobe(ffmpeg=None):
    """-> path of ffprobe (on PATH or beside ffmpeg), or None."""
    p = shutil.which("ffprobe")
    if p:
        return p
    ffmpeg = ffmpeg or find_ffmpeg()
    if ffmpeg:
        name = "ffprobe.exe" if ffmpeg.lower().endswith(".exe") else "ffprobe"
        beside = os.path.join(os.path.dirname(ffmpeg), name)
        if os.path.isfile(beside):
            return beside
    return None


def parse_ffmpeg_info(text):
    """(height, seconds) from what 'ffmpeg -i <file>' prints (None when absent)."""
    import re
    h = m = None
    v = re.search(r"Stream #.*?Video:.*?(\d{2,5})x(\d{2,5})", text)
    if v:
        h = int(v.group(2))
    d = re.search(r"Duration:\s*(\d+):(\d\d):(\d\d(?:\.\d+)?)", text)
    if d:
        m = int(d.group(1)) * 3600 + int(d.group(2)) * 60 + float(d.group(3))
    return h, m


def probe_video(path, ffmpeg=None):
    """(height in pixels, length in seconds) of a local video, None for what
    can't be told: ffprobe, else what ffmpeg -i prints, else OpenCV."""
    import json
    flags = 0x08000000 if os.name == "nt" else 0
    probe = find_ffprobe(ffmpeg)
    if probe:
        try:
            r = subprocess.run([probe, "-v", "error", "-select_streams", "v:0",
                                "-show_entries", "stream=height:format=duration", "-of", "json",
                                path], capture_output=True, text=True, errors="replace",
                               creationflags=flags, timeout=60)
            data = json.loads(r.stdout or "{}")
            streams = data.get("streams") or [{}]
            h = streams[0].get("height")
            dur = (data.get("format") or {}).get("duration")
            if h:
                return int(h), float(dur) if dur else None
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    ffmpeg = ffmpeg or find_ffmpeg()
    if ffmpeg:
        try:
            r = subprocess.run([ffmpeg, "-hide_banner", "-i", path], capture_output=True,
                               text=True, errors="replace", creationflags=flags, timeout=60)
            h, dur = parse_ffmpeg_info(r.stderr or "")
            if h:
                return h, dur
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        import cv2
        cap = cv2.VideoCapture(path)
        try:
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            fps, frames = cap.get(cv2.CAP_PROP_FPS), cap.get(cv2.CAP_PROP_FRAME_COUNT)
        finally:
            cap.release()
        return (h or None), (frames / fps if fps and frames else None)
    except Exception:
        return None, None
