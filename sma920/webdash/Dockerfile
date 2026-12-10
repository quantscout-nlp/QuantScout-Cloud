FROM python:3.13-slim
RUN pip install --no-cache-dir tzdata
WORKDIR /app
COPY app.py massive_bars.py index.html universal_watchlist.txt snapshot.jso[n] ./
CMD ["python", "app.py"]
