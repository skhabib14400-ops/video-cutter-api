import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
from flask import Flask, request, jsonify, send_file, after_this_request
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

TIME_PATTERN = re.compile(r'^\d{1,2}:\d{2}(:\d{2})?$')

def is_valid_time(t):
    return bool(t and TIME_PATTERN.match(t.strip()))

def get_cookies_path():
    cookies_data = os.environ.get('YOUTUBE_COOKIES')
    if not cookies_data:
        return None

    path = '/tmp/yt_cookies.txt'
    # DeployVera-র এক লাইনের কুকিজকেও আসল Netscape ফরম্যাটে রূপান্তর করা হচ্ছে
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

@app.route('/', methods=['GET'])
def home():
    return jsonify({
        "status": "online",
        "message": "Video Cutter & HD Downloader API is running smoothly!"
    })

@app.route('/api/process', methods=['POST'])
def process_video():
    data = request.get_json()
    if not data or not data.get('url'):
        return jsonify({"error": "Video URL is required"}), 400

    video_url = data['url'].strip()
    is_trim = bool(data.get('trim', False))
    start_time = data.get('start', '00:00:00')
    end_time = data.get('end', '00:01:00')

    if is_trim and (not is_valid_time(start_time) or not is_valid_time(end_time)):
        return jsonify({"error": "Invalid time format. Use HH:MM:SS"}), 400

    base_url = request.host_url.rstrip('/')
    encoded_url = urllib.parse.quote(video_url, safe='')

    formats_list = []
    qualities = [
        {"label": "1080p (Full HD)", "height": "1080"},
        {"label": "720p (HD)", "height": "720"},
        {"label": "480p (SD)", "height": "480"},
        {"label": "360p (Saver)", "height": "360"},
    ]

    for q in qualities:
        if is_trim:
            dl_url = f"{base_url}/api/download?url={encoded_url}&height={q['height']}&fmt=mp4&trim=1&start={start_time}&end={end_time}"
            size_label = f"MP4 • Clip ({start_time} - {end_time})"
        else:
            dl_url = f"{base_url}/api/download?url={encoded_url}&height={q['height']}&fmt=mp4&trim=0"
            size_label = "MP4 Video"

        formats_list.append({
            "quality": q['label'],
            "size": size_label,
            "downloadUrl": dl_url
        })

    if is_trim:
        mp3_url = f"{base_url}/api/download?url={encoded_url}&fmt=mp3&trim=1&start={start_time}&end={end_time}"
        mp3_label = f"MP3 • Clip ({start_time} - {end_time})"
    else:
        mp3_url = f"{base_url}/api/download?url={encoded_url}&fmt=mp3&trim=0"
        mp3_label = "MP3 Audio"

    formats_list.append({
        "quality": "320kbps Audio",
        "size": mp3_label,
        "downloadUrl": mp3_url
    })

    return jsonify({"title": "Select Quality to Download", "formats": formats_list})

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

    temp_dir = tempfile.mkdtemp()
    cookies_file = get_cookies_path()

    def build_cmd(use_fallback_client=False):
        if fmt == 'mp3':
            out_tpl = os.path.join(temp_dir, 'audio.%(ext)s')
            c = [
                'yt-dlp', '--no-cache-dir', '--concurrent-fragments', '4',
                '-x', '--audio-format', 'mp3', '--audio-quality', '0',
                '-o', out_tpl, '--no-playlist'
            ]
        else:
            out_tpl = os.path.join(temp_dir, 'video.%(ext)s')
            f_sel = f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={height}][ext=mp4]/best[height<={height}]/best"
            c = [
                'yt-dlp', '--no-cache-dir', '--concurrent-fragments', '4',
                '-f', f_sel, '--merge-output-format', 'mp4',
                '-o', out_tpl, '--no-playlist'
            ]

        if cookies_file:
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

    target_name = 'audio.mp3' if fmt == 'mp3' else 'video.mp4'
    final_file = os.path.join(temp_dir, target_name)
    download_name = ('trimmed_audio.mp3' if fmt == 'mp3' else 'trimmed_clip.mp4') if is_trim else ('audio.mp3' if fmt == 'mp3' else f'video_{height}p.mp4')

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
