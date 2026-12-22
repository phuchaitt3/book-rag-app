# Tesseract as the worker image has it (Debian package), plus tessdata_best and Pillow (#342).
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-vie tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pillow==12.0.0
ADD --checksum=sha256:b6b49293d95d0b6dbd8780174627e82c75be957b6f4ed9862155540d6b00bb45 https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/4.1.0/vie.traineddata /tessdata/best/vie.traineddata
ADD --checksum=sha256:8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/4.1.0/eng.traineddata /tessdata/best/eng.traineddata
RUN ln -s /usr/share/tesseract-ocr/5/tessdata /tessdata/fast && chmod -R a+r /tessdata
RUN apt-get update && apt-get install -y --no-install-recommends fonts-liberation && rm -rf /var/lib/apt/lists/*
