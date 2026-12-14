FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install Python dependencies (prebuilt manylinux wheels for Python 3.11)
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Pre-download NLTK stopwords and GloVe-50 embeddings into the image
RUN python -c "import nltk; nltk.download('stopwords', quiet=True); \
import gensim.downloader as api; api.load('glove-wiki-gigaword-50')"

# Copy project files
COPY . .

# Railway injects PORT at runtime; default 8080 locally
EXPOSE 8080

# Must use shell form so ${PORT} expands at runtime
CMD sh -c "gunicorn app:app --bind 0.0.0.0:${PORT:-8080} --workers 1 --timeout 120"
