FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml requirements-api.txt ./
COPY evidence_ai ./evidence_ai
COPY mineru_book.py ./
RUN pip install --upgrade pip \
    && pip install -r requirements-api.txt \
    && pip install "mineru>=4.0,<5"

COPY . .

CMD ["uvicorn", "evidence_ai.api:app", "--host", "0.0.0.0", "--port", "8000"]

