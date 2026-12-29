import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
from flask import Flask, request, jsonify, send_file, after_this_request
from flask_cors import CORS
import yt_dlp

app = Flask(__name__)
# Blogger থেকে আসা রিকোয়েস্ট এলাউ করার জন্য CORS চালু করা হলো
CORS(app)

TIME_PATTERN = re.compile(r'^\d{1,2}:\d{2}(:\d{2})?$')

def is_valid_time(t):
    return bool(t and TIME_PATTERN.match(t.strip()))

@app.route('/', methods=['GET'])
def home():
    return jsonify({
        "status": "online",
        "message": "4K Video Cutter & Downloader API is running smoothly!"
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

    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'skip_download': True,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(video_url, download=False)
            title = info.get('title', 'Video Clip')
    except Exception as e:
        return jsonify({"error": f"Could not fetch video: {str(e)}"}), 400

    base_url = request.host_url.rstrip('/')
    encoded_url = urllib.parse.quote(video_url, safe='')

    formats_list = []
    qualities = [
        {"label": "2160p (4K UHD)", "height": "2160"},
        {"label": "1440p (2K QHD)", "height": "1440"},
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

    # 320kbps MP3 Audio অপশন যুক্ত করা হলো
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

    return jsonify({
        "title": title,
        "formats": formats_list
    })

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

    if fmt == 'mp3':
        output_template = os.path.join(temp_dir, 'audio.%(ext)s')
        final_file = os.path.join(temp_dir, 'audio.mp3')
        download_name = 'trimmed_audio.mp3' if is_trim else 'audio_320kbps.mp3'
        cmd = [
            'yt-dlp',
            '-x',
            '--audio-format', 'mp3',
            '--audio-quality', '0',
            '-o', output_template,
            '--no-playlist'
        ]
    else:
        output_template = os.path.join(temp_dir, 'video.%(ext)s')
        final_file = os.path.join(temp_dir, 'video.mp4')
        download_name = 'trimmed_clip.mp4' if is_trim else f'video_{height}p.mp4'
        format_selector = f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[height<={height}][ext=mp4]/best[height<={height}]"
        cmd = [
            'yt-dlp',
            '-f', format_selector,
            '--merge-output-format', 'mp4',
            '-o', output_template,
            '--no-playlist'
        ]

    # শুধুমাত্র নির্দিষ্ট অংশ কেটে ডাউনলোড করার কমান্ড
    if is_trim:
        cmd.extend(['--download-sections', f'*{start_time}-{end_time}'])
        cmd.append('--force-keyframes-at-cuts')

    cmd.append(video_url)

    try:
        subprocess.run(cmd, check=True, timeout=300)
    except subprocess.TimeoutExpired:
        shutil.rmtree(temp_dir, ignore_errors=True)
        return jsonify({"error": "Processing timed out. Try a shorter clip."}), 504
    except subprocess.CalledProcessError:
        shutil.rmtree(temp_dir, ignore_errors=True)
        return jsonify({"error": "Failed to process media. The link may be private or unsupported."}), 500

    if not os.path.exists(final_file):
        files = os.listdir(temp_dir)
        if files:
            final_file = os.path.join(temp_dir, files[0])
        else:
            shutil.rmtree(temp_dir, ignore_errors=True)
            return jsonify({"error": "Processed file not found."}), 500

    @after_this_request
    def cleanup(response):
        shutil.rmtree(temp_dir, ignore_errors=True)
        return response

    return send_file(final_file, as_attachment=True, download_name=download_name)

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    app.run(host='0.0.0.0', port=port)
