# Uma imagem para todos os pipelines. Cada job do Cloud Run escolhe o que rodar:
#   python -m fogo.main
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Não roda como root
RUN useradd --create-home vigia
USER vigia

CMD ["python", "-m", "fogo.main"]
