FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV HOST=0.0.0.0 PORT=7860 POSTLENS_NO_BROWSER=1 POSTLENS_DB=/tmp/postlens_pro.db
EXPOSE 7860
CMD ["python", "app.py"]
