FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" \
    "fastapi>=0.115" \
    "uvicorn[standard]>=0.32" \
    "httpx>=0.28" \
    "python-docx>=1.1" \
    "pypdf>=5.0" \
    "openpyxl>=3.1" \
    "python-pptx>=1.0"

COPY src/ /app/src/
COPY web/ /app/web/
COPY data/kb_v1/ /app/data/kb_v1/

EXPOSE 8000

CMD ["uvicorn", "gateway.app:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000"]
