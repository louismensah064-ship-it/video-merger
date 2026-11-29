import os
import time
import uuid
import subprocess
import requests
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import FileResponse
from pydantic import BaseModel

app = FastAPI()
API_SECRET = "my-secret-password-123"
OUTPUT_DIR = "/tmp/videos"
os.makedirs(OUTPUT_DIR, exist_ok=True)

class MergeRequest(BaseModel):
    scene1_url: str
    scene2_url: str

class CompressRequest(BaseModel):
    video_url: str

def download_file(url: str, dest: str):
    r = requests.get(url, stream=True, timeout=60)
    r.raise_for_status()
    with open(dest, "wb") as f:
        for chunk in r.iter_content(chunk_size=8192):
            f.write(chunk)

def cleanup_old_files(max_age_seconds: int = 3600):
    now = time.time()
    for fname in os.listdir(OUTPUT_DIR):
        fpath = os.path.join(OUTPUT_DIR, fname)
        if os.path.isfile(fpath) and (now - os.path.getmtime(fpath)) > max_age_seconds:
            try:
                os.remove(fpath)
            except OSError:
                pass

@app.get("/")
def health_check():
    return {"status": "awake"}

@app.post("/compress")
def compress_video(req: CompressRequest, x_secret: str = Header(None)):
    if x_secret != API_SECRET:
        raise HTTPException(status_code=401, detail="Unauthorized")

    cleanup_old_files(3600)
    job_id = str(uuid.uuid4())
    raw_path = f"{OUTPUT_DIR}/{job_id}_raw.mp4"
    out_filename = f"{job_id}_final.mp4"
    out_path = f"{OUTPUT_DIR}/{out_filename}"

    try:
        download_file(req.video_url, raw_path)
        size_mb = os.path.getsize(raw_path) / (1024 * 1024)

        if size_mb <= 5.0:
            os.rename(raw_path, out_path)
            return {
                "filename": out_filename,
                "compressed": False,
                "size_mb": round(size_mb, 2)
            }

        cmd = [
            "ffmpeg", "-y",
            "-threads", "1",
            "-i", raw_path,
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-b:v", "3000k",
            "-maxrate", "3400k",
            "-bufsize", "4800k",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-ar", "44100",
            "-movflags", "+faststart",
            "-threads", "1",
            out_path
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        new_size_mb = os.path.getsize(out_path) / (1024 * 1024)
        return {
            "filename": out_filename,
            "compressed": True,
            "size_mb": round(new_size_mb, 2)
        }
    finally:
        if os.path.exists(raw_path):
            os.remove(raw_path)

@app.post("/merge")
def merge_videos(req: MergeRequest, x_secret: str = Header(None)):
    if x_secret != API_SECRET:
        raise HTTPException(status_code=401, detail="Unauthorized")

    cleanup_old_files(3600)
    job_id = str(uuid.uuid4())
    in1 = f"{OUTPUT_DIR}/{job_id}_1.mp4"
    in2 = f"{OUTPUT_DIR}/{job_id}_2.mp4"
    out = f"{OUTPUT_DIR}/{job_id}_final.mp4"

    try:
        download_file(req.scene1_url, in1)
        download_file(req.scene2_url, in2)

        cmd = [
            "ffmpeg", "-y",
            "-threads", "1",
            "-i", in1,
            "-i", in2,
            "-filter_complex",
            "[0:v]fps=30,format=yuv420p,setsar=1[v0];"
            "[1:v]fps=30,format=yuv420p,setsar=1[v1];"
            "[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a0];"
            "[1:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a1];"
            "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]",
            "-map", "[v]",
            "-map", "[a]",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "24",
            "-profile:v", "high",
            "-level", "4.1",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-ar", "44100",
            "-movflags", "+faststart",
            "-threads", "1",
            out
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    finally:
        for f in (in1, in2):
            if os.path.exists(f):
                os.remove(f)

    return {"filename": f"{job_id}_final.mp4"}

@app.get("/files/{filename}")
def get_video(filename: str):
    path = os.path.join(OUTPUT_DIR, filename)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type="video/mp4")

@app.delete("/files/{filename}")
def delete_video(filename: str, x_secret: str = Header(None)):
    if x_secret != API_SECRET:
        raise HTTPException(status_code=401, detail="Unauthorized")
    path = os.path.join(OUTPUT_DIR, filename)
    if os.path.exists(path):
        os.remove(path)
        return {"deleted": filename}
    return {"deleted": False, "detail": "Already removed"}
