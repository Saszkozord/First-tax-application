# 1. Wybieramy bazowy obraz systemu, godny z naszą wersją interpretera
FROM python:3.11-slim
# 2. Ustawiamy katalog roboczy wewnątrz kontenera
WORKDIR /app

# 3. wykorzystując cache Dockera kopiujemy plik requirements.txt i instalujemy zależności
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 4. Kopiujemy resztę plików aplikacji do kontenera
COPY . .

# 5. Otwieramy port 8000 (domyślny dla Chainlit) + uruchamiamy aplikację i pozwalamy an dostęp z zewnątrz
EXPOSE 8000

CMD ["chainlit", "run", "src/app.py", "--host", "0.0.0.0", "--port", "8000"]