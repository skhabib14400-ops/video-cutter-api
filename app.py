import os
import re
import shutil
import subprocess
import tempfile
import threading
import requests
from flask import Flask, request, jsonify, send_file, after_this_request, Response
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

process_semaphore = threading.Semaphore(2)
TIME_PATTERN = re.compile(r'^\d{1,2}:\d{2}(:\d{2})?$')
MAX_CLIP_SECONDS = 420

def is_valid_time(t):
    return bool(t and TIME_PATTERN.match(t.strip()))

def time_to_seconds(t):
    parts = [int(p) for p in t.strip().split(':')]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]

def get_cookies_path():
    cookies_data = os.environ.get('YOUTUBE_COOKIES')
    if not cookies_data:
        return None
    path = '/tmp/yt_cookies.txt'
    matches = re.findall(
        r'(\S+)\s+(TRUE|FALSE)\s+(\S+)\s+(TRUE|FALSE)\s+(\d+)\s+(\S+)\s+(\S+)',
        cookies_data
    )
    if matches:
        with open(path, 'w', encoding='utf-8') as f:
            f.write('# Netscape HTTP Cookie File\n')
            for m in matches:
                f.write('\t'.join(m) + '\n')
        return path
    with open(path, 'w', encoding='utf-8') as f:
        f.write(cookies_data)
    return path

def fetch_tiktok_tikwm(video_url):
    try:
        r = requests.post(
            'https://www.tikwm.com/api/',
            data={'url': video_url, 'hd': 1},
            timeout=15
        )
        data = r.json()
        if data.get('code') == 0 and data.get('data'):
            d = data['data']
            play_url = d.get('hdplay') or d.get('play')
            return {
                'title': d.get('title', 'TikTok Video'),
                'duration': d.get('duration', 60),
                'previewUrl': play_url,
                'thumbnail': d.get('cover') or d.get('origin_cover'),
                'audioUrl': d.get('music')
            }
    except Exception:
        pass
    return None

@app.route('/', methods=['GET'])
def home():
    return jsonify({
        "status": "online",
        "message": "Fast Video Cutter & HD Downloader API is running!"
    })

@app.route('/api/preview', methods=['GET'])
def preview_video():
    video_url = request.args.get('url', '').strip()
    if not video_url:
        return jsonify({"error": "Missing URL"}), 400

    if 'tiktok.com' in video_url.lower():
        tt = fetch_tiktok_tikwm(video_url)
        if tt and tt.get('previewUrl'):
            return jsonify(tt)

    cookies_file = get_cookies_path()
    cmd = [
        'yt-dlp', '--no-cache-dir', '-f', 'best[ext=mp4]/best',
        '--print', '%(url)s\n%(thumbnail)s\n%(duration)s',
        '--no-playlist',
        '--user-agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36'
    ]
    if cookies_file and ('youtube.com' in video_url or 'youtu.be' in video_url):
        cmd.extend(['--cookies', cookies_file])
    cmd.append(video_url)

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
        if res.returncode == 0 and res.stdout.strip():
            lines = [l.strip() for l in res.stdout.strip().splitlines()]
            stream_url = lines[0] if len(lines) > 0 and lines[0].startswith('http') else None
            thumb_url = lines[1] if len(lines) > 1 and lines[1].startswith('http') else None
            dur_raw = lines[2] if len(lines) > 2 else '60'
            try:
                dur_sec = max(5, int(float(dur_raw)))
            except Exception:
                dur_sec = 60
            return jsonify({"previewUrl": stream_url, "thumbnail": thumb_url, "duration": dur_sec})
    except Exception:
        pass

    return jsonify({"previewUrl": None, "thumbnail": None, "duration": 60})

@app.route('/api/stream', methods=['GET'])
def proxy_stream():
    target_url = request.args.get('u', '').strip()
    if not target_url or not target_url.startswith('http'):
        return jsonify({"error": "Invalid stream URL"}), 400
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36'
    }
    if 'Range' in request.headers:
        headers['Range'] = request.headers['Range']
    try:
        r = requests.get(target_url, headers=headers, stream=True, timeout=20)
        resp_headers = {}
        for h in ['Content-Type', 'Content-Length', 'Content-Range', 'Accept-Ranges']:
            if h in r.headers:
                resp_headers[h] = r.headers[h]
        return Response(
            r.iter_content(chunk_size=65536),
            status=r.status_code,
            headers=resp_headers
        )
    except Exception:
        return jsonify({"error": "Stream failed"}), 502

@app.route('/api/download', methods=['GET'])
def download_video():
    video_url = request.args.get('url')
    height = request.args.get('height', '720')
    fmt = request.args.get('fmt', 'mp4')
    is_trim = request.args.get('trim', '0') == '1'
    start_time = request.args.get('start', '00:00:00')
    end_time = request.args.get('end', '00:01:00')

    if not video_url:
        return jsonify({"error": "Missing URL"}), 400
    if fmt == 'mp4' and not height.isdigit():
        return jsonify({"error": "Invalid resolution"}), 400
    if is_trim and (not is_valid_time(start_time) or not is_valid_time(end_time)):
        return jsonify({"error": "Invalid time format"}), 400

    dur = max(1, time_to_seconds(end_time) - time_to_seconds(start_time)) if is_trim else 0
    if is_trim and dur > MAX_CLIP_SECONDS:
        return jsonify({"error": "Maximum clip length is 7 minutes (420 seconds)."}), 400

    h_int = int(height) if height.isdigit() else 720
    is_yt = ('youtube.com' in video_url.lower() or 'youtu.be' in video_url.lower())

    if not is_yt:
        if h_int >= 720:
            f_sel = "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best"
        else:
            f_sel = f"best[height<={height}][ext=mp4]/best[ext=mp4]/best"
    else:
        if h_int <= 720:
            f_sel = f"best[height<={height}][ext=mp4]/bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={height}]/best"
        else:
            f_sel = f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={height}][ext=mp4]/best[height<={height}]/best"

    with process_semaphore:
        temp_dir = tempfile.mkdtemp()
        cookies_file = get_cookies_path()
        target_name = 'audio.mp3' if fmt == 'mp3' else 'video.mp4'
        final_file = os.path.join(temp_dir, target_name)
        download_name = ('trimmed_audio.mp3' if fmt == 'mp3' else 'trimmed_clip.mp4') if is_trim else ('audio.mp3' if fmt == 'mp3' else f'video_{height}p.mp4')

        if 'tiktok.com' in video_url.lower():
            tt = fetch_tiktok_tikwm(video_url)
            if tt and tt.get('previewUrl'):
                try:
                    src = tt['audioUrl'] if (fmt == 'mp3' and tt.get('audioUrl')) else tt['previewUrl']
                    ff_cmd = ['ffmpeg', '-y', '-analyzeduration', '1000000', '-probesize', '1000000']
                    if is_trim:
                        ff_cmd.extend(['-ss', start_time, '-t', str(dur)])
                    ff_cmd.extend(['-i', src])
                    if fmt == 'mp3':
                        ff_cmd.extend(['-vn', '-ab', '320k', final_file])
                    else:
                        ff_cmd.extend(['-c', 'copy', '-movflags', '+faststart', final_file])
                    subprocess.run(ff_cmd, check=True, capture_output=True, timeout=90)
                    if os.path.exists(final_file):
                        @after_this_request
                        def cleanup_tt(response):
                            shutil.rmtree(temp_dir, ignore_errors=True)
                            return response
                        return send_file(final_file, as_attachment=True, download_name=download_name)
                except Exception:
                    pass

        if is_trim and fmt == 'mp4':
            try:
                g_cmd = ['yt-dlp', '--no-cache-dir', '-f', f_sel, '-g', '--no-playlist']
                if cookies_file and is_yt:
                    g_cmd.extend(['--cookies', cookies_file])
                g_cmd.append(video_url)

                g_res = subprocess.run(g_cmd, capture_output=True, text=True, timeout=30)
                if g_res.returncode == 0:
                    urls = [u.strip() for u in g_res.stdout.strip().splitlines() if u.strip().startswith('http')]
                    if len(urls) == 1:
                        ff_cmd = [
                            'ffmpeg', '-y', '-analyzeduration', '1000000', '-probesize', '1000000',
                            '-ss', start_time, '-t', str(dur), '-i', urls[0],
                            '-c', 'copy', '-movflags', '+faststart', final_file
                        ]
                        subprocess.run(ff_cmd, check=True, capture_output=True, timeout=120)
                    elif len(urls) >= 2:
                        ff_cmd = [
                            'ffmpeg', '-y', '-analyzeduration', '1000000', '-probesize', '1000000',
                            '-ss', start_time, '-t', str(dur), '-i', urls[0],
                            '-analyzeduration', '1000000', '-probesize', '1000000',
                            '-ss', start_time, '-t', str(dur), '-i', urls[1],
                            '-c', 'copy', '-map', '0:v:0', '-map', '1:a:0', '-movflags', '+faststart', final_file
                        ]
                        subprocess.run(ff_cmd, check=True, capture_output=True, timeout=120)

                    if os.path.exists(final_file) and os.path.getsize(final_file) > 1000:
                        @after_this_request
                        def cleanup_fast(response):
                            shutil.rmtree(temp_dir, ignore_errors=True)
                            return response
                        return send_file(final_file, as_attachment=True, download_name=download_name)
            except Exception:
                pass

        def build_cmd(use_fallback_client=False):
            if fmt == 'mp3':
                out_tpl = os.path.join(temp_dir, 'audio.%(ext)s')
                c = ['yt-dlp', '--no-cache-dir', '--concurrent-fragments', '4', '-x', '--audio-format', 'mp3', '--audio-quality', '0', '-o', out_tpl, '--no-playlist']
            else:
                out_tpl = os.path.join(temp_dir, 'video.%(ext)s')
                c = ['yt-dlp', '--no-cache-dir', '--concurrent-fragments', '4', '-f', f_sel, '--merge-output-format', 'mp4', '-o', out_tpl, '--no-playlist']

            if cookies_file and is_yt:
                c.extend(['--cookies', cookies_file])
            elif use_fallback_client:
                c.extend(['--extractor-args', 'youtube:player_client=android,tv_samsung'])

            if is_trim:
                c.extend(['--download-sections', f'*{start_time}-{end_time}'])

            c.append(video_url)
            return c

        try:
            res = subprocess.run(build_cmd(False), capture_output=True, text=True, timeout=240)
            if res.returncode != 0:
                res = subprocess.run(build_cmd(True), capture_output=True, text=True, timeout=240)
                if res.returncode != 0:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    return jsonify({"error": "Download failed", "details": res.stderr[-400:]}), 500
        except subprocess.TimeoutExpired:
            shutil.rmtree(temp_dir, ignore_errors=True)
            return jsonify({"error": "Processing timed out. Try a shorter clip."}), 504

        if not os.path.exists(final_file):
            files = os.listdir(temp_dir)
            if files:
                final_file = os.path.join(temp_dir, files[0])
            else:
                shutil.rmtree(temp_dir, ignore_errors=True)
                return jsonify({"error": "Output file not found."}), 500

        @after_this_request
        def cleanup(response):
            shutil.rmtree(temp_dir, ignore_errors=True)
            return response

        return send_file(final_file, as_attachment=True, download_name=download_name)

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
