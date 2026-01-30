import pandas as pd
import requests
import io
from datetime import timedelta

def get_nbp_rates(start_date, end_date):
    """
    Pobiera kursy średnie USD z API NBP dla zadanego zakresu dat.
    
    Mechanizm:
    Dzieli zapytanie na podokresy (paczki) po 365 dni, aby ominąć 
    techniczny limit API NBP, który pozwala pobrać max 367 dni w jednym żądaniu.
    """
    all_rates = {}
    current_start = start_date
    
    while current_start <= end_date:
        # Wyznaczamy koniec obecnej paczki (max rok do przodu)
        current_end = current_start + timedelta(days=365)
        if current_end > end_date:
            current_end = end_date
            
        start_str = current_start.strftime('%Y-%m-%d')
        end_str = current_end.strftime('%Y-%m-%d')
        
        url = f"http://api.nbp.pl/api/exchangerates/rates/a/usd/{start_str}/{end_str}/?format=json"
        
        try:
            response = requests.get(url)
            if response.status_code == 200:
                data = response.json()
                for rate in data['rates']:
                    all_rates[rate['effectiveDate']] = rate['mid']
            # Ignorujemy 404 (brak kursów w weekendy), te luki uzupełni funkcja fill_missing_rates
        except Exception as e:
            print(f"⚠️ Błąd połączenia z NBP ({start_str}-{end_str}): {e}")

        # Przesuwamy kursor na kolejny dzień po obecnej paczce
        current_start = current_end + timedelta(days=1)

    return pd.Series(all_rates)

def fill_missing_rates(rates_series, start_date, end_date):
    """
    Uzupełnia braki w tabeli kursowej (dni wolne od pracy, weekendy).
    Stosuje metodę 'Forward Fill' (ffill) - bierze kurs z ostatniego dostępnego dnia.
    """
    if rates_series.empty:
        return rates_series
    full_range = pd.date_range(start=start_date, end=end_date)
    rates_df = rates_series.reindex(full_range.strftime('%Y-%m-%d'))
    rates_df = rates_df.ffill()
    return rates_df

def safe_parse_date(series):
    """
    Inteligentne parsowanie dat.
    Próbuje formatu europejskiego (DD/MM/RRRR), a w razie błędów
    przełącza się na format ISO (RRRR-MM-DD), typowy dla Excela.
    """
    dates = pd.to_datetime(series, dayfirst=True, errors='coerce')
    # Jeśli więcej niż 50% to błędy (NaT), próbujemy innego formatu
    if dates.isna().sum() > (len(series) * 0.5):
        dates = pd.to_datetime(series, errors='coerce')
    return dates

def find_col(df, keywords, exclude_keywords=None):
    """
    Znajduje nazwę kolumny w DataFrame pasującą do słów kluczowych.
    
    Argumenty:
    keywords -- lista słów, których szukamy (np. 'Tax')
    exclude_keywords -- lista słów zakazanych (np. 'Rate', '%').
                        Pozwala odróżnić kwotę podatku od stawki podatku.
    """
    if df is None or df.empty: return None
    df_cols_lower = [str(c).lower().strip() for c in df.columns]
    
    for key in keywords:
        key_lower = key.lower()
        for col_idx, col_name_lower in enumerate(df_cols_lower):
            if key_lower in col_name_lower:
                # Sprawdzenie wykluczeń
                if exclude_keywords:
                    if any(bad_word.lower() in col_name_lower for bad_word in exclude_keywords):
                        continue
                return df.columns[col_idx]
    return None

def clean_number(series):
    """
    Konwertuje kolumny tekstowe na liczby.
    Usuwa waluty ('USD'), zamienia przecinki na kropki, usuwa spacje i znaki %.
    """
    s = series.astype(str).str.replace('USD', '', regex=False).str.strip()
    s = s.str.replace(',', '.', regex=False)
    s = s.str.replace('\xa0', '', regex=False) # Spacja nierozdzielająca
    s = s.str.replace('%', '', regex=False)     # Usuwa %, żeby nie psuło konwersji
    return pd.to_numeric(s, errors='coerce').fillna(0)

def process_trades(df, full_rates):
    """
    Przetwarza zamknięte pozycje (akcje/CFD).
    Oblicza Przychód i Koszt uzyskania przychodu w PLN wg kursu z dnia poprzedzającego (D-1).
    """
    if df is None or df.empty: return 0, 0, 0, "Brak pozycji."

    # Wykrywanie kolumn
    col_profit = find_col(df, ['Profit', 'Zysk', 'Net Profit'])
    col_amount = find_col(df, ['Amount', 'Kwota'])
    col_open = find_col(df, ['Open Date', 'Data otwarcia', 'Open'])
    col_close = find_col(df, ['Close Date', 'Data zamknięcia', 'Close'])

    if not col_profit or not col_amount:
        return 0,0,0, f"Brak kolumn Profit/Amount."

    # Parsowanie i czyszczenie
    if col_open: df['Date_Open_Parsed'] = safe_parse_date(df[col_open])
    if col_close: df['Date_Close_Parsed'] = safe_parse_date(df[col_close])

    df['Profit_Clean'] = clean_number(df[col_profit])
    df['Amount_Clean'] = clean_number(df[col_amount])

    # Mapowanie kursów walut (D-1)
    if 'Date_Open_Parsed' in df.columns and 'Date_Close_Parsed' in df.columns:
        df['Ref_Date_Open'] = (df['Date_Open_Parsed'] - timedelta(days=1)).dt.strftime('%Y-%m-%d')
        df['Ref_Date_Close'] = (df['Date_Close_Parsed'] - timedelta(days=1)).dt.strftime('%Y-%m-%d')
        
        if full_rates.empty:
            df['Kurs_Otwarcia'] = 0
            df['Kurs_Zamkniecia'] = 0
        else:
            df['Kurs_Otwarcia'] = df['Ref_Date_Open'].map(full_rates).fillna(0)
            df['Kurs_Zamkniecia'] = df['Ref_Date_Close'].map(full_rates).fillna(0)
    else:
        df['Kurs_Otwarcia'] = 0
        df['Kurs_Zamkniecia'] = 0

    # Obliczenia podatkowe
    df['Koszt_PLN'] = df['Amount_Clean'] * df['Kurs_Otwarcia']
    df['Przychod_PLN'] = (df['Amount_Clean'] + df['Profit_Clean']) * df['Kurs_Zamkniecia']
    df['Dochod_PLN'] = df['Przychod_PLN'] - df['Koszt_PLN']

    return df['Przychod_PLN'].sum(), df['Koszt_PLN'].sum(), df['Dochod_PLN'].sum(), len(df)

def process_dividends(df, full_rates):
    """
    Przetwarza dywidendy.
    Oblicza podatek należny w Polsce (19%) i pomniejsza go o podatek zapłacony u źródła (WHT).
    """
    if df is None or df.empty: return 0, 0, 0, "Brak dywidend."

    col_date = find_col(df, ['Date', 'Payment Date', 'Data'])
    col_net = find_col(df, ['Net Dividend', 'Netto', 'Net'])
    
    # SZUKANIE PODATKU: Szukamy 'Amount'/'Tax', ale ignorujemy 'Rate'/'%'
    col_wht = find_col(df, 
                       keywords=['Withholding Tax Amount', 'WHT Amount', 'Tax Amount', 'Podatek Kwota'], 
                       exclude_keywords=['Rate', '%', 'Stawka'])

    if not col_date or not col_net or not col_wht:
        return 0, 0, 0, 0

    # Parsowanie danych
    df['Date_Parsed'] = safe_parse_date(df[col_date])
    df['Net_Clean'] = clean_number(df[col_net])
    df['WHT_Clean'] = clean_number(df[col_wht])

    # Brutto = Netto + Podatek pobrany
    df['Dywidenda_Brutto_USD'] = df['Net_Clean'] + df['WHT_Clean']

    # Kurs waluty (D-1)
    if not full_rates.empty:
        df['Ref_Date'] = (df['Date_Parsed'] - timedelta(days=1)).dt.strftime('%Y-%m-%d')
        df['Kurs_Dyw'] = df['Ref_Date'].map(full_rates).fillna(0)
    else:
        df['Kurs_Dyw'] = 0

    # Przeliczenie na PLN
    df['Dywidenda_Brutto_PLN'] = df['Dywidenda_Brutto_USD'] * df['Kurs_Dyw']
    df['Podatek_Zagr_PLN'] = df['WHT_Clean'] * df['Kurs_Dyw']
    
    # Obliczenie dopłaty w Polsce
    df['Podatek_Nalezny_Teoria_PLN'] = df['Dywidenda_Brutto_PLN'] * 0.19
    df['Podatek_Do_Doplaty_PLN'] = (df['Podatek_Nalezny_Teoria_PLN'] - df['Podatek_Zagr_PLN']).clip(lower=0)

    return df['Dywidenda_Brutto_PLN'].sum(), df['Podatek_Zagr_PLN'].sum(), df['Podatek_Do_Doplaty_PLN'].sum(), len(df)

def analyze_excel(file_content):
    """
    Główna funkcja orkiestrująca.
    1. Wczytuje Excela.
    2. Pobiera kursy NBP dla zakresu dat z pliku.
    3. Uruchamia obliczenia dla akcji i dywidend.
    4. Zwraca raport tekstowy i DataFrame.
    """
    try:
        xls = pd.ExcelFile(io.BytesIO(file_content))
        
        # Znajdowanie arkuszy (elastyczne nazwy)
        sheet_trades = next((s for s in xls.sheet_names if 'closed' in s.lower()), None)
        df_trades = pd.read_excel(xls, sheet_trades) if sheet_trades else pd.DataFrame()

        sheet_divs = next((s for s in xls.sheet_names if 'div' in s.lower()), None)
        df_divs = pd.read_excel(xls, sheet_divs) if sheet_divs else pd.DataFrame()

        # Ustalanie zakresu dat do pobrania kursów
        dates = []
        if not df_trades.empty:
            d_open = find_col(df_trades, ['Open', 'Data'])
            d_close = find_col(df_trades, ['Close', 'Data'])
            if d_open: dates.extend(safe_parse_date(df_trades[d_open]).dropna().tolist())
            if d_close: dates.extend(safe_parse_date(df_trades[d_close]).dropna().tolist())
        
        if not df_divs.empty:
            d_div = find_col(df_divs, ['Date', 'Payment'])
            if d_div: dates.extend(safe_parse_date(df_divs[d_div]).dropna().tolist())

        if not dates:
            return "Błąd: Nie udało się odczytać żadnych dat z pliku.", None

        min_date = min(dates) - timedelta(days=5) # Margines na D-1 i weekendy
        max_date = max(dates)

        # Pobieranie i uzupełnianie kursów
        raw_rates = get_nbp_rates(min_date, max_date)
        full_rates = fill_missing_rates(raw_rates, min_date, max_date)

        # Właściwe obliczenia
        t_przych, t_koszt, t_dochod, t_count = process_trades(df_trades, full_rates)
        d_brutto, d_zagr_podatek, d_doplata, d_count = process_dividends(df_divs, full_rates)

        summary_text = f"""
        RAPORT FINANSOWY (PRZELICZONY PO KURSACH NBP):
        
        SEKCJA AKCJE (PIT-38 C):
        - Przychód: {t_przych:.2f} PLN
        - Koszty: {t_koszt:.2f} PLN
        - ZYSK/STRATA: {t_dochod:.2f} PLN
        
        SEKCJA DYWIDENDY (PIT-38 G):
        - Dywidendy Brutto: {d_brutto:.2f} PLN
        - Podatek zapłacony za granicą (WHT): {d_zagr_podatek:.2f} PLN
        - PODATEK DO DOPŁATY W POLSCE: {d_doplata:.2f} PLN
        """

        return summary_text, df_trades

    except Exception as e:
        import traceback
        return f"Błąd krytyczny: {str(e)}\n{traceback.format_exc()}", None