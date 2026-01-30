import chainlit as cl
from openai import AzureOpenAI
import os
from dotenv import load_dotenv

# Import naszej logiki biznesowej (plik logic.py w folderze src)
from logic import analyze_excel

# 1. Konfiguracja środowiska
# Ładujemy zmienne z pliku .env (klucze API, endpointy)
load_dotenv()

# Inicjalizacja klienta Azure OpenAI
client = AzureOpenAI(
    api_key=os.getenv("AZURE_OPENAI_KEY"),
    api_version="2024-02-15-preview",
    azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT")
)

# Nazwa wdrożenia modelu (Deployment Name) z Azure AI Studio
DEPLOYMENT_NAME = os.getenv("AZURE_DEPLOYMENT_NAME", "gpt-35-turbo")

@cl.on_chat_start
async def start():
    """
    Funkcja uruchamiana JEDNOKROTNIE na początku sesji użytkownika.
    Odpowiada za pobranie pliku i wstępną analizę.
    """
    # Powitanie
    await cl.Message(content="👋 Cześć! Jestem Twoim asystentem podatkowym AI.\nProszę, prześlij plik Excel z eToro").send()

    # Oczekiwanie na plik od użytkownika
    files = None
    while files is None:
        files = await cl.AskFileMessage(
            content="Czekam na plik .xlsx...",
            accept=["application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
            max_size_mb=10,
            timeout=180
        ).send()

    text_file = files[0]

    # Informacja o przetwarzaniu
    msg = cl.Message(content=f"⏳ Przetwarzam plik: {text_file.name}...\nPobieram kursy NBP i przeliczam dywidendy...")
    await msg.send()

    # --- UŻYCIE MODUŁU LOGICZNEGO ---
    # Odczytujemy zawartość pliku z pamięci
    with open(text_file.path, "rb") as f:
        file_content = f.read()
    
    # Wywołujemy funkcję z logic.py 
    summary_text, df = analyze_excel(file_content)

    if df is None:
        # Obsługa błędu (np. zły format pliku)
        msg.content = f"❌ Błąd analizy: {summary_text}"
        await msg.update()
    else:
        # Sukces - zapisujemy wygenerowany raport w sesji użytkownika
        # To jest nasza "pamięć" dla AI
        cl.user_session.set("financial_context", summary_text)
        
        # Wyświetlamy raport użytkownikowi
        msg.content = f"✅ Analiza zakończona!\n\n{summary_text}"
        await msg.update()
        
        # Sugestia pytań
        await cl.Message(content="Możesz teraz dopytać o szczegóły, np.:\n- 'Ile dokładnie podatku mam dopłacić od dywidend?'\n- 'Która transakcja była najbardziej stratna?'").send()

@cl.on_message
async def main(message: cl.Message):
    """
    Główna pętla czatu. Obsługuje każde kolejne pytanie użytkownika.
    """
    # Pobieramy kontekst finansowy (ten wyliczony na początku)
    context = cl.user_session.get("financial_context")

    # Zabezpieczenie: Jeśli użytkownik nie wgrał pliku, a próbuje pisać
    if not context:
        await cl.Message(content="Najpierw musisz wgrać plik Excel! Odśwież stronę, aby spróbować ponownie.").send()
        return

    # Budowanie promptu systemowego (Instrukcja dla AI)
    # Wstrzykujemy tutaj raport finansowy (RAG Lite)
    system_prompt = f"""Jesteś ekspertem finansowym i doradcą podatkowym specjalizującym się w polskim prawie (PIT-38).
    
    Twoim zadaniem jest odpowiadać na pytania użytkownika w oparciu o poniższy RAPORT FINANSOWY wygenerowany z jego pliku:
    
    === POCZĄTEK RAPORTU ===
    {context}
    === KONIEC RAPORTU ===
    
    Wytyczne:
    1. Bazuj TYLKO na danych z raportu. Nie wymyślaj liczb.
    2. Jeśli użytkownik pyta o dywidendy, wyjaśnij mechanizm odliczenia podatku zapłaconego u źródła.
    3. Bądź konkretny i pomocny. Odpowiadaj w języku polskim.
    """

    # Wysłanie zapytania do Azure OpenAI
    response = client.chat.completions.create(
        model=DEPLOYMENT_NAME,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": message.content}
        ],
        temperature=0.5, # Niższa temperatura = bardziej precyzyjne odpowiedzi (dobre dla finansów)
    )

    # Odesłanie odpowiedzi
    ai_answer = response.choices[0].message.content
    await cl.Message(content=ai_answer).send()