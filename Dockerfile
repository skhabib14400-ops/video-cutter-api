FROM python:3.11-slim

# ভিডিও ও অডিও কাটা এবং জোড়া লাগানোর জন্য FFmpeg ইনস্টল
RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 5000

CMD ["sh", "-c", "gunicorn --bind 0.0.0.0:${PORT:-5000} --timeout 300 app:app"]
