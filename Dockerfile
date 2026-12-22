FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 vpn
COPY app app
COPY assets/banners/*.jpg assets/banners/
COPY migrations migrations
COPY alembic.ini .
USER vpn
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
