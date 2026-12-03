# cspell:words zarejestowana
"""
Moduł inicjalizacyjny i migracyjny bazy danych.
"""
import mysql.connector
from app.config import DB_CONFIG, BUFOR_LOOKBACK_DAYS, BUFOR_LOOKAHEAD_DAYS
import os
from werkzeug.security import generate_password_hash
import time
import threading
from datetime import date, timedelta
import uuid
from app.db_tables import resolve_table_name
from app.core.database import get_db_connection, get_table_name, set_active_database_name

def _ensure_zasyp_pause_columns(cursor):
    """Add pause metadata without replacing existing production rows."""
    for col, col_def in [
        ('is_paused', 'TINYINT(1) NOT NULL DEFAULT 0'),
        ('pauza_start', 'DATETIME NULL DEFAULT NULL'),
        ('pauza_sekundy', 'INT NOT NULL DEFAULT 0'),
    ]:
        try:
            cursor.execute(f"ALTER TABLE zasyp_etapy ADD COLUMN IF NOT EXISTS {col} {col_def}")
        except Exception:
            try:
                cursor.execute(f"ALTER TABLE zasyp_etapy ADD COLUMN {col} {col_def}")
            except Exception:
                pass

def _create_tables(cursor):
    """Create all base tables if they don't exist."""
    cursor.execute("CREATE TABLE IF NOT EXISTS uzytkownicy (id INT AUTO_INCREMENT PRIMARY KEY, login VARCHAR(50) UNIQUE, haslo VARCHAR(255), rola VARCHAR(20))")
    try:
        cursor.execute("ALTER TABLE uzytkownicy MODIFY haslo VARCHAR(255)")
    except Exception:
        pass
        
    try:
        cursor.execute("ALTER TABLE uzytkownicy ADD COLUMN grupa VARCHAR(50) DEFAULT NULL")
    except Exception:
        pass

    try:
        cursor.execute("ALTER TABLE uzytkownicy ADD COLUMN is_active TINYINT(1) NOT NULL DEFAULT 1")
    except Exception:
        pass
    
    cursor.execute("CREATE TABLE IF NOT EXISTS pracownicy (id INT AUTO_INCREMENT PRIMARY KEY, imie_nazwisko VARCHAR(100))")
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS uzytkownicy_uprawnienia (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_id INT NOT NULL,
            page_key VARCHAR(100) NOT NULL,
            access TINYINT(1) NOT NULL DEFAULT 1,
            readonly TINYINT(1) NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_user_page (user_id, page_key),
            INDEX idx_user_id (user_id)
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS zgloszenia_bledow (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_login VARCHAR(100),
            page_url VARCHAR(255),
            opis TEXT,
            status VARCHAR(20) DEFAULT 'nowe',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Tabela dla blokad stanowisk produkcyjnych AGRO
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agro_stanowiska (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(100) UNIQUE NOT NULL,
            typ VARCHAR(50),
            is_locked BOOLEAN DEFAULT 0,
            current_pallet_id INT NULL,
            current_plan_id INT NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        )
    """)
    
    # Inicjalizacja stacji jeśli puste
    cursor.execute("SELECT COUNT(*) FROM agro_stanowiska")
    if cursor.fetchone()[0] == 0:
        cursor.execute("INSERT INTO agro_stanowiska (nazwa, typ) VALUES ('Parcianka (Big-Bag)', 'bigbag'), ('Zasyp Manualny', 'zasyp')")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS plan_produkcji (
            id INT AUTO_INCREMENT PRIMARY KEY,
            data_planu DATE NOT NULL,
            sekcja VARCHAR(50) NOT NULL,
            produkt VARCHAR(100) NOT NULL,
            tonaz FLOAT,
            status VARCHAR(20) DEFAULT 'zaplanowane',
            real_start DATETIME,
            real_stop DATETIME,
            tonaz_rzeczywisty FLOAT,
            kolejnosc INT DEFAULT 0,
            typ_produkcji VARCHAR(20) DEFAULT 'worki_zgrzewane_25',
            typ_zlecenia VARCHAR(50) DEFAULT '',
            wyjasnienie_rozbieznosci TEXT,
            data_produkcji DATE DEFAULT NULL,
            rodzaj_palety VARCHAR(50) DEFAULT 'krajowa',
            nr_partii VARCHAR(100) DEFAULT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Tabela produkcyjna dla linii AGRO (analogiczna do plan_produkcji)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS plan_produkcji_agro (
            id INT AUTO_INCREMENT PRIMARY KEY,
            data_planu DATE NOT NULL,
            sekcja VARCHAR(50) NOT NULL,
            produkt VARCHAR(100) NOT NULL,
            tonaz FLOAT,
            status VARCHAR(20) DEFAULT 'zaplanowane',
            real_start DATETIME,
            real_stop DATETIME,
            tonaz_rzeczywisty FLOAT,
            kolejnosc INT DEFAULT 0,
            typ_produkcji VARCHAR(20) DEFAULT 'agro',
            nazwa_zlecenia VARCHAR(255) DEFAULT '',
            typ_zlecenia VARCHAR(50) DEFAULT '',
            nr_receptury VARCHAR(64) DEFAULT '',
            zasyp_id INT NULL DEFAULT NULL,
            wyjasnienie_rozbieznosci TEXT,
            uszkodzone_worki INT DEFAULT 0,
            is_deleted BOOLEAN DEFAULT 0,
            deleted_at DATETIME NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            data_produkcji DATE DEFAULT NULL,
            rodzaj_palety VARCHAR(50) DEFAULT 'krajowa'
        )
    """)

    # Tabela dla planowania AGRO (oddzielna od PSD/plan_produkcji)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS plan_agro (
            id INT AUTO_INCREMENT PRIMARY KEY,
            data_planu DATE NOT NULL,
            produkt VARCHAR(100) NOT NULL,
            tonaz FLOAT,
            status VARCHAR(20) DEFAULT 'zaplanowane',
            real_start DATETIME,
            real_stop DATETIME,
            tonaz_rzeczywisty FLOAT,
            kolejnosc INT DEFAULT 0,
            typ_produkcji VARCHAR(50) DEFAULT 'agro',
            nr_receptury VARCHAR(64) DEFAULT '',
            nazwa_zlecenia VARCHAR(255) DEFAULT '',
            wyjasnienie_rozbieznosci TEXT,
            uszkodzone_worki INT DEFAULT 0,
            start_machine_counter INT DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS czyszczenie_separatorow (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(50) NOT NULL,
            data_planu DATE NOT NULL,
            data_wykonania DATETIME NULL,
            login_wykonawcy VARCHAR(100) NULL,
            status VARCHAR(20) DEFAULT 'pending',
            komentarz TEXT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS osip_transfers (
            id INT AUTO_INCREMENT PRIMARY KEY,
            transfer_code VARCHAR(50) UNIQUE NOT NULL,
            source_warehouse VARCHAR(50) NOT NULL,
            destination_warehouse VARCHAR(50) NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'PLANNED',
            created_by VARCHAR(100) NOT NULL,
            dispatched_by VARCHAR(100) NULL,
            completed_by VARCHAR(100) NULL,
            notes TEXT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            dispatched_at DATETIME NULL,
            completed_at DATETIME NULL,
            email_sent_at DATETIME NULL,
            email_sent_to VARCHAR(255) NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS osip_transfer_items (
            id INT AUTO_INCREMENT PRIMARY KEY,
            transfer_id INT NOT NULL,
            pallet_id INT NULL,
            nr_palety VARCHAR(50) NULL,
            product_name VARCHAR(255) NOT NULL,
            item_type VARCHAR(20) NOT NULL DEFAULT 'raw',
            requested_qty DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
            loaded_qty DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
            unit VARCHAR(10) NOT NULL DEFAULT 'kg',
            status VARCHAR(20) NOT NULL DEFAULT 'PLANNED',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (transfer_id) REFERENCES osip_transfers(id) ON DELETE CASCADE
        )
    """)

    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS palety_workowanie (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT,
            waga FLOAT,
            tara FLOAT DEFAULT 0,
            waga_brutto FLOAT DEFAULT 0,
            status VARCHAR(20) DEFAULT 'do_przyjecia',
            is_blocked TINYINT(1) DEFAULT 0,
            dodal_login VARCHAR(100) DEFAULT NULL,
            nr_palety VARCHAR(100) DEFAULT NULL,
            nr_plomby VARCHAR(100) DEFAULT NULL,
            data_dodania DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (plan_id) REFERENCES plan_produkcji(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS palety_agro (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT,
            waga FLOAT,
            tara FLOAT DEFAULT 0,
            waga_brutto FLOAT DEFAULT 0,
            data_dodania DATETIME DEFAULT CURRENT_TIMESTAMP,
            status VARCHAR(20) DEFAULT 'do_przyjecia',
            is_blocked TINYINT(1) DEFAULT 0,
            dodal_login VARCHAR(100) DEFAULT NULL,
            nr_palety VARCHAR(100) DEFAULT NULL,
            nr_plomby VARCHAR(100) DEFAULT NULL,
            data_potwierdzenia DATETIME NULL,
            czas_potwierdzenia_s INT NULL,
            czas_rzeczywistego_potwierdzenia TIME NULL,
            waga_potwierdzona FLOAT NULL,
            FOREIGN KEY (plan_id) REFERENCES plan_produkcji_agro(id) ON DELETE CASCADE
        )
    """)

    for tbl in ['palety_workowanie', 'palety_agro']:
        try:
            cursor.execute(f"ALTER TABLE {tbl} ADD COLUMN IF NOT EXISTS is_blocked TINYINT(1) DEFAULT 0")
        except Exception:
            try:
                cursor.execute(f"ALTER TABLE {tbl} ADD COLUMN is_blocked TINYINT(1) DEFAULT 0")
            except Exception:
                pass

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_palety (
            id INT AUTO_INCREMENT PRIMARY KEY,
            paleta_workowanie_id INT NULL,
            plan_id INT NULL,
            data_planu DATE NULL,
            produkt VARCHAR(100) NULL,
            waga_netto FLOAT DEFAULT 0,
            waga_brutto FLOAT DEFAULT 0,
            tara FLOAT DEFAULT 0,
            user_login VARCHAR(100) DEFAULT NULL,
            nr_palety VARCHAR(100) DEFAULT NULL,
            nr_plomby VARCHAR(100) DEFAULT NULL,
            linia VARCHAR(20) NOT NULL DEFAULT 'PSD',
            lokalizacja VARCHAR(100) DEFAULT 'MGW01',
            nr_partii VARCHAR(100) DEFAULT NULL,
            data_produkcji DATE DEFAULT NULL,
            data_przydatnosci DATE DEFAULT NULL,
            typ_opakowania VARCHAR(50) DEFAULT 'bags',
            is_blocked TINYINT(1) DEFAULT 0,
            data_potwierdzenia DATETIME DEFAULT CURRENT_TIMESTAMP,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_mp_linia (linia),
            INDEX idx_mp_lokalizacja (lokalizacja),
            INDEX idx_mp_nr_palety (nr_palety)
        )
    """)

    # Backwards compatibility: ensure view or table exists for magazyn_palety_agro
    try:
        cursor.execute("""
            CREATE OR REPLACE VIEW magazyn_palety_agro AS
            SELECT * FROM magazyn_palety WHERE linia = 'AGRO'
        """)
    except Exception:
        pass
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS dziennik_zmiany (
            id INT AUTO_INCREMENT PRIMARY KEY,
            data_wpisu DATE,
            sekcja VARCHAR(50),
            problem TEXT,
            czas_start DATETIME,
            czas_stop DATETIME,
            status VARCHAR(30) DEFAULT 'zgłoszone',
            kategoria VARCHAR(50),
            pracownik_id INT,
            linia VARCHAR(20) DEFAULT 'PSD',
            data_zakonczenia DATETIME NULL
        )
    """)

    # Tabela historii ruchów palet (traceability)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS palety_historia (
            id INT AUTO_INCREMENT PRIMARY KEY,
            event_id CHAR(36) NULL,
            paleta_id INT NULL,
            nr_palety VARCHAR(100) NULL,
            linia VARCHAR(20) NOT NULL,
            typ_palety VARCHAR(50) DEFAULT 'wyrob_gotowy',
            entity_type VARCHAR(50) NULL,
            operation_id VARCHAR(100) NULL,
            akcja VARCHAR(50) NOT NULL,
            lokalizacja_zrodlowa VARCHAR(100) NULL,
            lokalizacja_docelowa VARCHAR(100) NULL,
            quantity_before DECIMAL(14,3) NULL,
            quantity_after DECIMAL(14,3) NULL,
            komentarz TEXT NULL,
            user_login VARCHAR(100) NULL,
            data_ruchu DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE KEY uq_palety_historia_event_id (event_id),
            INDEX idx_ph_sscc_time (nr_palety, data_ruchu),
            INDEX idx_ph_operation_id (operation_id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_surowce (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(255) NOT NULL,
            stan_magazynowy FLOAT DEFAULT 0,
            lokalizacja VARCHAR(64) DEFAULT NULL,
            nr_palety VARCHAR(100) DEFAULT NULL,
            nr_partii VARCHAR(100) DEFAULT NULL,
            data_produkcji DATE DEFAULT NULL,
            data_przydatnosci DATE DEFAULT NULL,
            typ_opakowania VARCHAR(50) DEFAULT 'bags',
            is_blocked TINYINT(1) DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            INDEX idx_magazyn_surowce_nazwa (nazwa(250)),
            INDEX idx_magazyn_surowce_lokal (lokalizacja)
        )
    """)

    cursor.execute("CREATE TABLE IF NOT EXISTS magazyn_opakowania ("
                   "id INT AUTO_INCREMENT PRIMARY KEY,"
                   "nazwa VARCHAR(255) NOT NULL,"
                   "typ_opakowania VARCHAR(50) DEFAULT 'Karton',"
                   "stan_magazynowy FLOAT DEFAULT 0,"
                   "lokalizacja VARCHAR(64) DEFAULT NULL,"
                   "nr_palety VARCHAR(100) DEFAULT NULL,"
                   "created_at DATETIME DEFAULT CURRENT_TIMESTAMP,"
                   "updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,"
                   "INDEX idx_magazyn_opakowania_nazwa (nazwa(250)),"
                   "INDEX idx_magazyn_opakowania_lokal (lokalizacja),"
                   "INDEX idx_magazyn_opakowania_typ (typ_opakowania)"
                   ")")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_opakowania_rolki (
            id INT AUTO_INCREMENT PRIMARY KEY,
            parent_opakowanie_id INT NOT NULL,
            kod_rolki VARCHAR(64) NOT NULL UNIQUE,
            nr_rolki INT NOT NULL DEFAULT 1,
            ilosc_szt INT NOT NULL,
            waga_kg DECIMAL(10,3) NULL DEFAULT NULL,
            status VARCHAR(24) NOT NULL DEFAULT 'NA_PALECIE',
            lp01_opakowanie_id INT NULL DEFAULT NULL,
            zrodlo VARCHAR(32) NOT NULL DEFAULT 'PODZIAL',
            created_by VARCHAR(100) NULL DEFAULT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            INDEX idx_mor_parent_status (parent_opakowanie_id, status),
            INDEX idx_mor_lp01_opak (lp01_opakowanie_id)
        ) ENGINE=InnoDB
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_dostawy (
            id VARCHAR(64) PRIMARY KEY,
            order_ref VARCHAR(100) NULL,
            supplier VARCHAR(255) NULL,
            delivery_date DATE NULL,
            status VARCHAR(50) DEFAULT 'OCZEKUJE',
            items JSON NULL,
            created_by VARCHAR(100) NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            requires_lab TINYINT(1) DEFAULT 0,
            linia VARCHAR(20) DEFAULT 'PSD',
            lokalizacja_z VARCHAR(100) NULL,
            lokalizacja_do VARCHAR(100) NULL,
            INDEX idx_md_status (status),
            INDEX idx_md_linia (linia),
            INDEX idx_md_created_at (created_at)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS slownik_surowcow (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(255) NOT NULL UNIQUE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_dodatki (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(255) NOT NULL,
            linia VARCHAR(20) DEFAULT 'PSD',
            stan_magazynowy FLOAT DEFAULT 0,
            lokalizacja VARCHAR(100) NULL,
            nr_palety VARCHAR(100) NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_archiwum (
            id INT AUTO_INCREMENT PRIMARY KEY,
            original_id INT NULL,
            nr_palety VARCHAR(50) NULL,
            nazwa VARCHAR(255) NULL,
            typ_palety VARCHAR(50) NULL,
            linia VARCHAR(10) NULL,
            nr_partii VARCHAR(100) NULL,
            waga_ostatnia FLOAT NULL,
            lokalizacja_ostatnia VARCHAR(100) NULL,
            data_archiwizacji DATETIME DEFAULT CURRENT_TIMESTAMP,
            user_login VARCHAR(100) NULL,
            komentarz TEXT NULL,
            INDEX idx_ma_nr_palety (nr_palety),
            INDEX idx_ma_original_id (original_id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wiaderka_maluchy (
            id INT AUTO_INCREMENT PRIMARY KEY,
            kod_wiadra VARCHAR(50),
            nr_sscc VARCHAR(50),
            plan_id INT,
            szarza_id INT,
            status VARCHAR(50),
            oczekiwana_ilosc_surowcow INT NULL,
            waga_calkowita DECIMAL(10,2) DEFAULT 0,
            operator_nawazyl_login VARCHAR(100),
            data_produkcji DATETIME,
            data_przydatnosci DATETIME,
            data_rozpoczecia DATETIME,
            data_skompletowania DATETIME,
            data_zakonczenia DATETIME,
            operator VARCHAR(100),
            linia VARCHAR(50),
            mieszalnik_kod VARCHAR(50),
            data_zasypania DATETIME,
            operator_zasypal_login VARCHAR(100)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wiaderka_maluchy_pozycje (
            id INT AUTO_INCREMENT PRIMARY KEY,
            wiaderko_id INT,
            stacja_kod VARCHAR(50),
            surowiec_nazwa VARCHAR(255),
            waga_faktyczna DECIMAL(10,2) DEFAULT 0,
            data_nawazenia DATETIME,
            operator_login VARCHAR(100)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS slownik_surowcow (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(255) NOT NULL UNIQUE,
            symbol VARCHAR(50) DEFAULT NULL,
            typ VARCHAR(50) DEFAULT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        )
    """)


    # magazyn_agro_surowce and magazyn_agro_opakowania are now unified into the primary tables
    cursor.execute("CREATE TABLE IF NOT EXISTS obsada_zmiany (id INT AUTO_INCREMENT PRIMARY KEY, data_wpisu DATE, sekcja VARCHAR(50), pracownik_id INT, FOREIGN KEY (pracownik_id) REFERENCES pracownicy(id) ON DELETE CASCADE)")
    cursor.execute("CREATE TABLE IF NOT EXISTS obsada_liderzy (data_wpisu DATE PRIMARY KEY, lider_psd_id INT NULL, lider_agro_id INT NULL, FOREIGN KEY (lider_psd_id) REFERENCES pracownicy(id) ON DELETE SET NULL, FOREIGN KEY (lider_agro_id) REFERENCES pracownicy(id) ON DELETE SET NULL)")
    cursor.execute("CREATE TABLE IF NOT EXISTS obecnosc (id INT AUTO_INCREMENT PRIMARY KEY, data_wpisu DATE, pracownik_id INT, typ VARCHAR(50), ilosc_godzin FLOAT DEFAULT 0, komentarz TEXT, FOREIGN KEY (pracownik_id) REFERENCES pracownicy(id) ON DELETE CASCADE)")
    cursor.execute("CREATE TABLE IF NOT EXISTS wnioski_wolne (id INT AUTO_INCREMENT PRIMARY KEY, pracownik_id INT NOT NULL, typ VARCHAR(50) NOT NULL, data_od DATE NOT NULL, data_do DATE NOT NULL, czas_od TIME NULL, czas_do TIME NULL, powod TEXT, status VARCHAR(20) DEFAULT 'pending', zlozono DATETIME DEFAULT CURRENT_TIMESTAMP, decyzja_dnia DATETIME NULL, lider_id INT NULL, FOREIGN KEY (pracownik_id) REFERENCES pracownicy(id) ON DELETE CASCADE)")
    cursor.execute("CREATE TABLE IF NOT EXISTS nadgodziny (id INT AUTO_INCREMENT PRIMARY KEY, pracownik_id INT NOT NULL, data DATE NOT NULL, ilosc_nadgodzin FLOAT NOT NULL, powod TEXT, status VARCHAR(20) DEFAULT 'pending', zlozono DATETIME DEFAULT CURRENT_TIMESTAMP, decyzja_dnia DATETIME NULL, lider_id INT NULL, FOREIGN KEY (pracownik_id) REFERENCES pracownicy(id) ON DELETE CASCADE)")
    cursor.execute("CREATE TABLE IF NOT EXISTS raporty_koncowe (id INT AUTO_INCREMENT PRIMARY KEY, data_raportu DATE, sekcja VARCHAR(50), lider_id INT, lider_uwagi TEXT, summary_json LONGTEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP, FOREIGN KEY (lider_id) REFERENCES pracownicy(id) ON DELETE SET NULL)")
    cursor.execute("CREATE TABLE IF NOT EXISTS plan_history (id INT AUTO_INCREMENT PRIMARY KEY, plan_id INT NULL, action VARCHAR(50), changes LONGTEXT, user_login VARCHAR(100), created_at DATETIME DEFAULT CURRENT_TIMESTAMP)")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS dur_komentarze (
            id INT AUTO_INCREMENT PRIMARY KEY,
            awaria_id INT NOT NULL,
            autor_id INT,
            tresc TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (awaria_id) REFERENCES dziennik_zmiany(id) ON DELETE CASCADE,
            FOREIGN KEY (autor_id) REFERENCES pracownicy(id) ON DELETE SET NULL
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS szarze (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT NOT NULL,
            waga FLOAT NOT NULL,
            data_dodania DATETIME DEFAULT CURRENT_TIMESTAMP,
            godzina TIME,
            pracownik_id INT,
            status VARCHAR(20) DEFAULT 'zarejestowana',
            uwagi TEXT,
            FOREIGN KEY (plan_id) REFERENCES plan_produkcji(id) ON DELETE CASCADE,
            FOREIGN KEY (pracownik_id) REFERENCES pracownicy(id) ON DELETE SET NULL
        )
    """)

    # AGRO batches belong to AGRO plans; the dashboard fallback queries this
    # physical table even before any batch has been registered.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS szarze_agro (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT NOT NULL,
            waga FLOAT NOT NULL,
            data_dodania DATETIME DEFAULT CURRENT_TIMESTAMP,
            godzina TIME,
            pracownik_id INT,
            status VARCHAR(20) DEFAULT 'zarejestowana',
            uwagi TEXT,
            nr_szarzy INT NULL,
            FOREIGN KEY (plan_id) REFERENCES plan_produkcji_agro(id) ON DELETE CASCADE,
            FOREIGN KEY (pracownik_id) REFERENCES pracownicy(id) ON DELETE SET NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS dosypki (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT NOT NULL,
            szarza_id INT NULL,
            nazwa VARCHAR(255) NOT NULL,
            kg FLOAT NOT NULL,
            kg_wydozowane FLOAT NULL,
            kg_planowane FLOAT NULL,
            data_zlecenia DATETIME DEFAULT CURRENT_TIMESTAMP,
            pracownik_id INT NULL,
            potwierdzone BOOLEAN DEFAULT 0,
            potwierdzil_pracownik_id INT NULL,
            data_potwierdzenia DATETIME NULL,
            anulowana BOOLEAN DEFAULT 0,
            data_anulowania DATETIME NULL,
            anulowal_login VARCHAR(100) NULL,
            FOREIGN KEY (plan_id) REFERENCES plan_produkcji(id) ON DELETE CASCADE,
            FOREIGN KEY (pracownik_id) REFERENCES pracownicy(id) ON DELETE SET NULL,
            FOREIGN KEY (potwierdzil_pracownik_id) REFERENCES pracownicy(id) ON DELETE SET NULL
        )
    """)

    # Zasyp — pomiar etapów (1-6) dla zlecenia w toku (obsługa PSD + AGRO przez kolumnę linia)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS zasyp_etapy (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(10) NOT NULL,
            plan_id INT NOT NULL,
            data_planu DATE NOT NULL,
            etap TINYINT NOT NULL,
            czas_start DATETIME NULL,
            czas_stop DATETIME NULL,
            start_login VARCHAR(100) NULL,
            stop_login VARCHAR(100) NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_zasyp_etapy_linia_plan_etap (linia, plan_id, etap),
            INDEX idx_zasyp_etapy_linia_data (linia, data_planu),
            INDEX idx_zasyp_etapy_linia_plan (linia, plan_id)
        )
    """)

    _ensure_zasyp_pause_columns(cursor)

    # Zasyp — parametry per zlecenie (np. wielkość szarży do liczenia wydajności)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS zasyp_etapy_parametry (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(10) NOT NULL,
            plan_id INT NOT NULL,
            data_planu DATE NOT NULL,
            wielkosc_szarzy_kg FLOAT NULL,
            updated_by_login VARCHAR(100) NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_zasyp_etapy_param_linia_plan (linia, plan_id),
            INDEX idx_zasyp_etapy_param_linia_data (linia, data_planu),
            INDEX idx_zasyp_etapy_param_linia_plan (linia, plan_id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS powiadomienia (
            id INT AUTO_INCREMENT PRIMARY KEY,
            typ VARCHAR(50) NOT NULL,
            tytul VARCHAR(255) NOT NULL,
            tresc TEXT NOT NULL,
            odbiorca_rola VARCHAR(50) NOT NULL,
            odbiorca_login VARCHAR(100) NULL,
            link_url VARCHAR(255) NULL,
            plan_id INT NULL,
            created_by_user_id INT NULL,
            is_active BOOLEAN DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_powiadomienia_rola_data (odbiorca_rola, created_at),
            INDEX idx_powiadomienia_login_data (odbiorca_login, created_at),
            INDEX idx_powiadomienia_active (is_active, created_at),
            FOREIGN KEY (plan_id) REFERENCES plan_produkcji(id) ON DELETE SET NULL,
            FOREIGN KEY (created_by_user_id) REFERENCES uzytkownicy(id) ON DELETE SET NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS powiadomienia_odczyty (
            notification_id INT NOT NULL,
            user_id INT NOT NULL,
            read_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (notification_id, user_id),
            FOREIGN KEY (notification_id) REFERENCES powiadomienia(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES uzytkownicy(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS aktywne_sesje (
            session_id VARCHAR(64) PRIMARY KEY,
            user_id INT NOT NULL,
            login VARCHAR(50) NOT NULL,
            rola VARCHAR(20) DEFAULT '',
            pracownik_id INT NULL,
            display_name VARCHAR(100) NULL,
            ip_address VARCHAR(64) NULL,
            last_path VARCHAR(255) NULL,
            logged_in_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
            is_active BOOLEAN DEFAULT 1,
            INDEX idx_aktywne_sesje_seen (is_active, last_seen),
            INDEX idx_aktywne_sesje_user (user_id, is_active),
            FOREIGN KEY (user_id) REFERENCES uzytkownicy(id) ON DELETE CASCADE,
            FOREIGN KEY (pracownik_id) REFERENCES pracownicy(id) ON DELETE SET NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS push_subskrypcje (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_id INT NOT NULL,
            login VARCHAR(50) NOT NULL,
            rola VARCHAR(20) NOT NULL,
            endpoint TEXT NOT NULL,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            last_used DATETIME NULL,
            is_active BOOLEAN DEFAULT 1,
            UNIQUE KEY unique_endpoint (endpoint(512)),
            INDEX idx_push_user (user_id),
            INDEX idx_push_rola (rola),
            FOREIGN KEY (user_id) REFERENCES uzytkownicy(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS dziennik_zmian_statusu (
            id INT AUTO_INCREMENT PRIMARY KEY,
            awaria_id INT NOT NULL,
            stary_status VARCHAR(30),
            nowy_status VARCHAR(30) NOT NULL,
            zmieniony_przez INT,
            data_zmiany DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (awaria_id) REFERENCES dziennik_zmiany(id) ON DELETE CASCADE,
            FOREIGN KEY (zmieniony_przez) REFERENCES pracownicy(id) ON DELETE SET NULL
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bufor (
            id INT AUTO_INCREMENT PRIMARY KEY,
            zasyp_id INT NOT NULL,
            data_planu DATE NOT NULL,
            produkt VARCHAR(100) NOT NULL,
            nazwa_zlecenia VARCHAR(255) DEFAULT '',
            typ_produkcji VARCHAR(20) DEFAULT 'worki_zgrzewane_25',
            tonaz_rzeczywisty FLOAT DEFAULT 0,
            spakowano FLOAT DEFAULT 0,
            kolejka INT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            status VARCHAR(20) DEFAULT 'aktywny',
            UNIQUE KEY `bufor_uq_data_produkt_kolejka` (data_planu, produkt, kolejka),
            FOREIGN KEY (zasyp_id) REFERENCES plan_produkcji(id) ON DELETE CASCADE
        )
    """)

    # Osobna tabela bufora dla linii AGRO (FK do plan_produkcji_agro)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bufor_agro (
            id INT AUTO_INCREMENT PRIMARY KEY,
            zasyp_id INT NOT NULL,
            data_planu DATE NOT NULL,
            produkt VARCHAR(100) NOT NULL,
            nazwa_zlecenia VARCHAR(255) DEFAULT '',
            typ_produkcji VARCHAR(20) DEFAULT 'worki_zgrzewane_25',
            tonaz_rzeczywisty FLOAT DEFAULT 0,
            spakowano FLOAT DEFAULT 0,
            kolejka INT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            status VARCHAR(20) DEFAULT 'aktywny',
            UNIQUE KEY `bufor_agro_uq_data_produkt_kolejka` (data_planu, produkt, kolejka),
            FOREIGN KEY (zasyp_id) REFERENCES plan_produkcji_agro(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS produkty_receptury (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa_produktu VARCHAR(100) NOT NULL UNIQUE,
            nr_receptury VARCHAR(64) DEFAULT '',
            typ_produkcji VARCHAR(50) DEFAULT 'worki_zgrzewane_25',
            opakowanie_id INT NULL DEFAULT NULL,
            etykieta_id INT NULL DEFAULT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        )
    """)

    # Tabela składników receptury AGRO — powiązana przez nr_receptury z produkty_receptury
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS receptury_agro_skladniki (
            id              INT AUTO_INCREMENT PRIMARY KEY,
            nr_receptury    VARCHAR(64) NOT NULL,
            nazwa_produktu  VARCHAR(100) NOT NULL,
            kolejnosc       INT DEFAULT 0,
            skladnik_nazwa  VARCHAR(255) NOT NULL,
            ilosc_kg_szarza FLOAT NULL DEFAULT NULL,
            typ             VARCHAR(50) DEFAULT 'surowiec',
            aktywny         TINYINT(1) DEFAULT 1,
            created_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at      DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            INDEX idx_receptury_agro_nr (nr_receptury),
            INDEX idx_receptury_agro_aktywny (aktywny)
        )
    """)

    # MOM — rozliczenie materiałowe per zlecenie AGRO
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS slownik_etykiety_agro (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(255) UNIQUE NOT NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agro_plan_etykiety_rozliczenie (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT NOT NULL,
            opakowanie_id INT NOT NULL,
            nr_palety VARCHAR(64) NULL,
            nr_partii VARCHAR(100) NULL,
            nazwa_etykiety VARCHAR(255) NOT NULL,
            ilosc_zuzyta INT NOT NULL,
            stan_przed FLOAT NOT NULL,
            stan_po FLOAT NOT NULL,
            licznik_workow INT NOT NULL,
            autor_login VARCHAR(100) NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_aper_plan (plan_id),
            INDEX idx_aper_opak (opakowanie_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS raport_palet_strata_folii_korekty (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(16) NOT NULL,
            plan_id INT NOT NULL,
            strata_szt INT NOT NULL,
            updated_by VARCHAR(100) NOT NULL,
            updated_by_name VARCHAR(150) NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_raport_strata_linia_plan (linia, plan_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS raport_palet_strata_folii_opisy (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(16) NOT NULL,
            plan_id INT NOT NULL,
            opis TEXT NOT NULL,
            created_by VARCHAR(100) NOT NULL,
            created_by_name VARCHAR(150) NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_raport_strata_opisy_linia_plan (linia, plan_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS machine_telemetry_state (
            id INT PRIMARY KEY,
            payload_json LONGTEXT NOT NULL,
            broker_connected BOOLEAN NOT NULL DEFAULT 0,
            last_update_ts DOUBLE NOT NULL DEFAULT 0,
            writer_pid VARCHAR(64) NOT NULL DEFAULT '',
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS folio_walidacja_komentarze (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT NULL,
            link_id INT NULL,
            opakowanie_id INT NULL,
            sscc VARCHAR(64) NULL,
            kategoria VARCHAR(40) NOT NULL DEFAULT 'INNE',
            tresc TEXT NOT NULL,
            autor_login VARCHAR(100) NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_folio_wal_kom_plan (plan_id),
            INDEX idx_folio_wal_kom_link (link_id),
            INDEX idx_folio_wal_kom_opak (opakowanie_id),
            INDEX idx_folio_wal_kom_sscc (sscc)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS folio_walidacja_status (
            id INT AUTO_INCREMENT PRIMARY KEY,
            scope_type VARCHAR(16) NOT NULL,
            scope_id INT NOT NULL,
            status VARCHAR(24) NOT NULL DEFAULT 'ZWERYFIKOWANE',
            notatka VARCHAR(255) NULL,
            autor_login VARCHAR(100) NOT NULL,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_folio_walidacja_scope (scope_type, scope_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS folio_walidacja_potwierdzenia (
            id INT AUTO_INCREMENT PRIMARY KEY,
            link_id INT NULL,
            plan_id INT NULL,
            opakowanie_id INT NOT NULL,
            sscc VARCHAR(64) NULL,
            system_szt INT NOT NULL,
            system_kg DECIMAL(10,3) NULL,
            potwierdzone_szt INT NOT NULL,
            potwierdzone_kg DECIMAL(10,3) NULL,
            roznica_szt INT NOT NULL DEFAULT 0,
            roznica_kg DECIMAL(10,3) NULL,
            waga_worka_kg DECIMAL(10,5) NULL,
            uwagi VARCHAR(255) NULL,
            autor_login VARCHAR(100) NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_folio_wal_potw_link (link_id),
            INDEX idx_folio_wal_potw_opak (opakowanie_id),
            INDEX idx_folio_wal_potw_plan (plan_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mom_rozliczenia (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT NOT NULL,
            nazwa_zlecenia VARCHAR(255) DEFAULT '',
            data_planu DATE NOT NULL,
            produkt VARCHAR(100) NOT NULL,
            tonaz_planowany FLOAT DEFAULT 0,
            tonaz_rzeczywisty FLOAT DEFAULT 0,
            status VARCHAR(20) DEFAULT 'otwarty',
            zamknal_login VARCHAR(100) NULL,
            data_zamkniecia DATETIME NULL,
            uwagi TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_dozwolone_lokalizacje (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(100) NOT NULL UNIQUE,
            opis VARCHAR(255) DEFAULT '',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Unified Warehouse Movement Ledger
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_ruchy_unified (
            id INT AUTO_INCREMENT PRIMARY KEY,
            movement_type VARCHAR(20) NOT NULL,
            pallet_id INT NULL,
            pallet_code VARCHAR(100) NOT NULL,
            product_name VARCHAR(255) DEFAULT '',
            batch_number VARCHAR(100) DEFAULT '',
            source_location VARCHAR(100) DEFAULT '',
            target_location VARCHAR(100) DEFAULT '',
            quantity DECIMAL(12, 3) DEFAULT 0,
            unit VARCHAR(20) DEFAULT 'kg',
            user_login VARCHAR(100) DEFAULT 'system',
            reference_id VARCHAR(100) DEFAULT '',
            notes TEXT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_mru_pallet_code (pallet_code),
            INDEX idx_mru_movement_type (movement_type),
            INDEX idx_mru_created_at (created_at),
            INDEX idx_mru_batch (batch_number)
        )
    """)

    # ERP Production BOM Variance & Tolerance Ledger
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS produkcja_odchylki_recepturowe (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT NOT NULL,
            linia VARCHAR(20) NOT NULL DEFAULT 'PSD',
            kod_produktu VARCHAR(100) DEFAULT '',
            skladnik VARCHAR(255) NOT NULL,
            waga_recepturowa DECIMAL(10, 3) NOT NULL,
            waga_rzeczywista DECIMAL(10, 3) NOT NULL,
            odchylka_kg DECIMAL(10, 3) NOT NULL,
            odchylka_procent DECIMAL(6, 2) NOT NULL,
            tolerancja_procent DECIMAL(6, 2) NOT NULL DEFAULT 2.00,
            is_exceeded TINYINT(1) NOT NULL DEFAULT 0,
            user_login VARCHAR(100) DEFAULT 'system',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_por_plan_id (plan_id),
            INDEX idx_por_linia (linia),
            INDEX idx_por_created_at (created_at)
        )
    """)

    # Quality Control: Blokada LAB & Quality Release
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lab_blokady (
            id INT AUTO_INCREMENT PRIMARY KEY,
            pallet_id INT NOT NULL,
            pallet_code VARCHAR(100) NOT NULL,
            pallet_type VARCHAR(50) DEFAULT 'surowiec',
            linia VARCHAR(20) DEFAULT 'PSD',
            status VARCHAR(50) NOT NULL DEFAULT 'BLOKADA_LAB',
            powod_blokady TEXT,
            komentarz_lab TEXT,
            zablokowal_login VARCHAR(100) DEFAULT 'system',
            zwolnil_login VARCHAR(100) NULL,
            data_blokady DATETIME DEFAULT CURRENT_TIMESTAMP,
            data_zwolnienia DATETIME NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            INDEX idx_lb_pallet_code (pallet_code),
            INDEX idx_lb_status (status)
        )
    """)

    # Warehouse: Safety Stock & Reorder Point (Stany Minimalne i Punkt Zamówienia)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_stany_bezpieczenstwa (
            id INT AUTO_INCREMENT PRIMARY KEY,
            kod_pozycji VARCHAR(100) NOT NULL,
            nazwa VARCHAR(255) NOT NULL,
            typ VARCHAR(50) DEFAULT 'surowiec',
            linia VARCHAR(20) DEFAULT 'PSD',
            stan_minimalny DECIMAL(12, 3) NOT NULL DEFAULT 0,
            punkt_zamowienia DECIMAL(12, 3) NOT NULL DEFAULT 0,
            jednostka VARCHAR(20) DEFAULT 'kg',
            czas_dostawy_dni INT DEFAULT 7,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_pos_linia (kod_pozycji, linia),
            INDEX idx_msb_typ (typ)
        )
    """)

    # Skanery: Offline Scan Buffer & Idempotent Event Ledger
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS scanner_synced_events (
            id INT AUTO_INCREMENT PRIMARY KEY,
            client_uuid VARCHAR(100) NOT NULL UNIQUE,
            scan_action VARCHAR(50) NOT NULL,
            scanned_code VARCHAR(255) NOT NULL,
            user_login VARCHAR(100) DEFAULT 'system',
            status VARCHAR(20) DEFAULT 'PROCESSED',
            response_payload TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_sse_uuid (client_uuid)
        )
    """)

    # Inicjalizacja domyślnych lokalizacji
    cursor.execute("SELECT COUNT(*) as count FROM magazyn_dozwolone_lokalizacje")
    if cursor.fetchone()[0] == 0:
        default_locs = [
            'R01', 'R02', 'R03', 'R04', 'R05', 'R06', 'R07', 'R09',
            'MP01', 'MS01', 'BF_MS01', 'BF_MP01', 
            'MGW01', 'MGW02', 'MOP01', 'MDO01'
        ]
        for loc in default_locs:
            cursor.execute("INSERT INTO magazyn_dozwolone_lokalizacje (nazwa) VALUES (%s)", (loc,))
    else:
        cursor.execute("INSERT IGNORE INTO magazyn_dozwolone_lokalizacje (nazwa, opis) VALUES ('R09', 'Regał Półkowy R09')")
        cursor.execute("INSERT IGNORE INTO magazyn_dozwolone_lokalizacje (nazwa, opis) VALUES ('LP01', 'Linia Pakowania 01 - Maszyna')")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mom_pozycje (
            id INT AUTO_INCREMENT PRIMARY KEY,
            mom_id INT NOT NULL,
            surowiec_nazwa VARCHAR(255) NOT NULL,
            przesunieto_kg FLOAT DEFAULT 0,
            zuzycie_kg FLOAT DEFAULT 0,
            roznica_kg FLOAT DEFAULT 0,
            komentarz TEXT,
            FOREIGN KEY (mom_id) REFERENCES mom_rozliczenia(id) ON DELETE CASCADE
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS agro_workowanie_rozliczenie (
            id INT AUTO_INCREMENT PRIMARY KEY,
            plan_id INT NOT NULL,
            data_planu DATE NOT NULL,
            produkt VARCHAR(100) NOT NULL,
            opakowanie_id INT NULL,
            opakowanie_nazwa VARCHAR(255) NOT NULL,
            stan_przed FLOAT DEFAULT 0,
            wyprodukowano_szt INT DEFAULT 0,
            szt_na_palecie INT DEFAULT 0,
            kg_na_worek FLOAT DEFAULT 20,
            palety_kg_wykonane FLOAT DEFAULT 0,
            zuzyte_worki FLOAT DEFAULT 0,
            stan_po FLOAT DEFAULT 0,
            autor_login VARCHAR(100) NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_agro_work_rozl_data (data_planu),
            INDEX idx_agro_work_rozl_plan (plan_id),
            FOREIGN KEY (plan_id) REFERENCES plan_produkcji_agro(id) ON DELETE CASCADE,
            FOREIGN KEY (opakowanie_id) REFERENCES magazyn_opakowania(id) ON DELETE SET NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS przestoje_produkcyjne (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(20) NOT NULL DEFAULT 'AGRO',
            sekcja VARCHAR(50) NOT NULL DEFAULT 'Workowanie',
            plan_id INT NULL,
            produkt VARCHAR(255) NULL,
            data_przestoju DATE NOT NULL,
            godzina_start TIME NOT NULL,
            godzina_stop TIME NULL,
            czas_trwania_min INT NULL,
            kategoria VARCHAR(100) NOT NULL,
            opis TEXT NULL,
            zdjecie_url VARCHAR(500) NULL,
            zglaszajacy VARCHAR(100) NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            INDEX idx_przestoje_linia_sekcja (linia, sekcja),
            INDEX idx_przestoje_data (data_przestoju),
            INDEX idx_przestoje_plan (plan_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS przestoje_zasyp (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(20) NOT NULL DEFAULT 'AGRO',
            sekcja VARCHAR(50) NOT NULL DEFAULT 'Zasyp',
            plan_id INT NULL,
            produkt VARCHAR(255) NULL,
            data_przestoju DATE NOT NULL,
            godzina_start TIME NOT NULL,
            godzina_stop TIME NULL,
            czas_trwania_min INT NULL,
            kategoria VARCHAR(100) NOT NULL,
            opis TEXT NULL,
            zdjecie_url VARCHAR(500) NULL,
            zglaszajacy VARCHAR(100) NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            INDEX idx_przestoje_zasyp_linia_sekcja (linia, sekcja),
            INDEX idx_przestoje_zasyp_data (data_przestoju),
            INDEX idx_przestoje_zasyp_plan (plan_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS uzytkownik_email_settings (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_id INT NOT NULL,
            smtp_server VARCHAR(255) NOT NULL DEFAULT 'smtp.wp.pl',
            smtp_port INT NOT NULL DEFAULT 465,
            smtp_security VARCHAR(10) NOT NULL DEFAULT 'SSL',
            smtp_username VARCHAR(255) NOT NULL,
            smtp_password VARCHAR(255) NOT NULL,
            sender_name VARCHAR(100) NULL,
            is_active TINYINT(1) DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uk_user_email (user_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS zgloszenia_bledow (
            id BIGINT PRIMARY KEY,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            login VARCHAR(50) NOT NULL,
            opis TEXT NOT NULL,
            sciezka VARCHAR(255),
            zalaczniki JSON,
            status VARCHAR(30) DEFAULT 'nowy',
            INDEX idx_zgloszenia_login (login),
            INDEX idx_zgloszenia_status (status)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS zgloszenia_bledow_odpowiedzi (
            id INT AUTO_INCREMENT PRIMARY KEY,
            zgloszenie_id BIGINT NOT NULL,
            autor_login VARCHAR(50) NOT NULL,
            tresc TEXT NOT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_zgloszenie_id (zgloszenie_id)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS drukarki (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(100) NOT NULL,
            ip VARCHAR(100) NOT NULL,
            lokalizacja VARCHAR(255) DEFAULT '',
            aktywna TINYINT(1) DEFAULT 1,
            typ_drukarki VARCHAR(50) DEFAULT 'etykiet'
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS przypisania_raportow (
            id INT AUTO_INCREMENT PRIMARY KEY,
            typ_raportu VARCHAR(100) NOT NULL UNIQUE,
            nazwa_raportu VARCHAR(255) NOT NULL,
            nazwa_drukarki VARCHAR(255) DEFAULT '',
            aktywne TINYINT(1) DEFAULT 0
        )
    """)
    
    # Initialize default reports if not exists
    cursor.execute("SELECT id FROM przypisania_raportow WHERE typ_raportu = 'raport_palet_agro'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO przypisania_raportow (typ_raportu, nazwa_raportu, aktywne) VALUES ('raport_palet_agro', 'Raport Palet (Zakończenie Zlecenia AGRO)', 0)")

    cursor.execute("SELECT id FROM przypisania_raportow WHERE typ_raportu = 'raport_dostawy_zewnetrznej'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO przypisania_raportow (typ_raportu, nazwa_raportu, aktywne) VALUES ('raport_dostawy_zewnetrznej', 'Raport Dostawy Zewnętrznej (Przyjęcia)', 0)")

    cursor.execute("SELECT id FROM przypisania_raportow WHERE typ_raportu = 'raport_przesuniecia'")
    if not cursor.fetchone():
        cursor.execute("INSERT INTO przypisania_raportow (typ_raportu, nazwa_raportu, aktywne) VALUES ('raport_przesuniecia', 'Raport Przesunięcia (Ruchy)', 0)")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS produkcja_inwentaryzacja_sesje (
            id INT AUTO_INCREMENT PRIMARY KEY,
            typ VARCHAR(10) NOT NULL DEFAULT 'BB_MZ',
            status VARCHAR(20) DEFAULT 'OPEN',
            created_by VARCHAR(100),
            comment TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            closed_at DATETIME NULL,
            INDEX idx_prod_inv_status (status),
            INDEX idx_prod_inv_typ (typ)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS produkcja_inwentaryzacja_wpisy (
            id INT AUTO_INCREMENT PRIMARY KEY,
            sesja_id INT NOT NULL,
            zbiornik VARCHAR(20) NOT NULL,
            nazwa VARCHAR(255) DEFAULT '',
            nr_partii VARCHAR(100) DEFAULT '',
            waga DECIMAL(12,2) DEFAULT 0,
            komentarz TEXT,
            user_login VARCHAR(100),
            data_wpisu DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (sesja_id) REFERENCES produkcja_inwentaryzacja_sesje(id) ON DELETE CASCADE,
            INDEX idx_prod_inv_wpisy_sesja (sesja_id),
            UNIQUE KEY uq_prod_inv_wpisy_zbiornik (sesja_id, zbiornik)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_inwentaryzacja_produkcji_sesje (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(10) DEFAULT 'AGRO',
            status VARCHAR(20) DEFAULT 'OPEN',
            created_by VARCHAR(100),
            lokalizacja VARCHAR(100) DEFAULT 'WSZYSTKO',
            comment TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            closed_at DATETIME NULL,
            INDEX idx_mag_prod_inv_status (status),
            INDEX idx_mag_prod_inv_linia (linia)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_inwentaryzacja_produkcji_wpisy (
            id INT AUTO_INCREMENT PRIMARY KEY,
            sesja_id INT NOT NULL,
            ruch_id INT NULL,
            old_ruch_id INT NULL,
            zbiornik VARCHAR(20) NOT NULL,
            surowiec_nazwa VARCHAR(255) DEFAULT '',
            waga_systemowa DECIMAL(12,2) DEFAULT 0,
            waga_faktyczna DECIMAL(12,2) DEFAULT 0,
            user_login VARCHAR(100),
            data_wpisu DATETIME DEFAULT CURRENT_TIMESTAMP,
            paleta_id INT NULL,
            nr_palety VARCHAR(100) DEFAULT '',
            nr_partii VARCHAR(100) DEFAULT '',
            data_produkcji DATE NULL,
            data_przydatnosci DATE NULL,
            FOREIGN KEY (sesja_id) REFERENCES magazyn_inwentaryzacja_produkcji_sesje(id) ON DELETE CASCADE,
            INDEX idx_mag_prod_inv_wpisy_sesja (sesja_id),
            UNIQUE KEY uq_mag_prod_inv_wpisy_zbiornik (sesja_id, zbiornik)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_tasmy_przeliczniki (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(255) NOT NULL,
            waga_worka_kg DECIMAL(10, 4) NOT NULL,
            updated_by VARCHAR(100) NULL,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_mag_tasmy_przeliczniki_nazwa (nazwa)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS czyszczenie_magnesow (
            id INT AUTO_INCREMENT PRIMARY KEY,
            linia VARCHAR(10) NOT NULL,
            data_planu DATE NOT NULL,
            data_wykonania DATETIME NULL,
            login_wykonawcy VARCHAR(100) NULL,
            status VARCHAR(20) DEFAULT 'pending',
            komentarz TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_czyszczenie_magnesow_data_linia (data_planu, linia)
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_zamowienia (
            id INT AUTO_INCREMENT PRIMARY KEY,
            items JSON NOT NULL,
            operator_login VARCHAR(100) DEFAULT NULL,
            magazynier_login VARCHAR(100) DEFAULT NULL,
            komentarz TEXT DEFAULT NULL,
            status VARCHAR(20) DEFAULT 'NOWE',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            confirmed_at DATETIME DEFAULT NULL
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_kompletacja (
            id INT AUTO_INCREMENT PRIMARY KEY,
            order_ref VARCHAR(50) NOT NULL,
            surowiec_nazwa VARCHAR(255) NOT NULL,
            paleta_id INT NOT NULL,
            nr_palety VARCHAR(100) NOT NULL,
            lokalizacja_zrodlowa VARCHAR(100),
            lokalizacja_docelowa VARCHAR(100) DEFAULT 'MP01',
            ilosc_kg DECIMAL(10,2) NOT NULL,
            nr_partii VARCHAR(100),
            fifo_rank INT,
            is_blocked TINYINT(1) DEFAULT 0,
            powod_blokady VARCHAR(500) DEFAULT NULL,
            status ENUM('OCZEKUJE', 'SKOMPLETOWANA', 'POMINIETA', 'ANULOWANA') DEFAULT 'OCZEKUJE',
            operator_login VARCHAR(100),
            magazynier_login VARCHAR(100) DEFAULT NULL,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            completed_at DATETIME DEFAULT NULL,
            INDEX idx_kompletacja_order (order_ref),
            INDEX idx_kompletacja_status (status),
            INDEX idx_kompletacja_paleta (paleta_id)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS magazyn_wyjazdy_samochodowe (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nr_palety VARCHAR(100) NOT NULL,
            nazwa_produktu VARCHAR(255) NOT NULL,
            typ_palety VARCHAR(50) DEFAULT 'Surowiec',
            ilosc_kg DECIMAL(10,2) DEFAULT 0.00,
            nr_rejestracyjny VARCHAR(100) DEFAULT NULL,
            kierowca VARCHAR(255) DEFAULT NULL,
            odbiorca VARCHAR(255) DEFAULT NULL,
            nr_dokumentu_wz VARCHAR(100) DEFAULT NULL,
            uwagi TEXT DEFAULT NULL,
            magazynier VARCHAR(100) DEFAULT NULL,
            linia VARCHAR(50) DEFAULT 'AGRO',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_wyjazdy_nr_palety (nr_palety),
            INDEX idx_wyjazdy_nr_rej (nr_rejestracyjny),
            INDEX idx_wyjazdy_created (created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)
    _add_column_if_missing(cursor, 'magazyn_wyjazdy_samochodowe', 'linia', "VARCHAR(50) DEFAULT 'AGRO'", "dodanie linii magazynu do wyjazdów")
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS osip_email_settings (
            id INT PRIMARY KEY,
            smtp_server VARCHAR(150) NOT NULL DEFAULT 'smtp.gmail.com',
            smtp_port INT NOT NULL DEFAULT 465,
            smtp_security VARCHAR(10) NOT NULL DEFAULT 'SSL',
            smtp_username VARCHAR(150) NOT NULL DEFAULT '',
            smtp_password VARCHAR(255) NOT NULL DEFAULT '',
            sender_name VARCHAR(150) DEFAULT 'Magazyn Centralny -> OSIP',
            odbiorcy TEXT,
            auto_send_on_dispatch TINYINT(1) DEFAULT 0,
            daily_report_enabled TINYINT(1) DEFAULT 1,
            daily_report_time VARCHAR(10) DEFAULT '15:00',
            last_daily_report_date VARCHAR(20) DEFAULT NULL,
            is_active TINYINT(1) DEFAULT 1,
            updated_by VARCHAR(100) DEFAULT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
    """)
    _add_column_if_missing(cursor, 'osip_email_settings', 'daily_report_enabled', "TINYINT(1) DEFAULT 1", "dodanie daily_report_enabled do osip_email_settings")
    _add_column_if_missing(cursor, 'osip_email_settings', 'daily_report_time', "VARCHAR(10) DEFAULT '15:00'", "dodanie daily_report_time do osip_email_settings")
    _add_column_if_missing(cursor, 'osip_email_settings', 'last_daily_report_date', "VARCHAR(20) DEFAULT NULL", "dodanie last_daily_report_date do osip_email_settings")


def _add_column_if_missing(cursor, table, column, definition, description=""):
    """Helper to add column if it doesn't exist."""
    try:
        # Use information_schema instead of SHOW COLUMNS for better reliability
        cursor.execute(
            "SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s",
            (table, column)
        )
        if not cursor.fetchone():
            try:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                if description:
                    print(f"[MIGRATE] {description}")
            except Exception as e:
                print(f"[WARN] Failed to add column {table}.{column}: {e}")
    except Exception as e:
        print(f"[WARN] Error checking column {table}.{column}: {e}")

def _ensure_unique_index(cursor, table, index_name, columns, description=""):
    """Ensure that a UNIQUE index exists with the exact column order provided."""
    try:
        cursor.execute(
            """
            SELECT COLUMN_NAME
            FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = %s
              AND INDEX_NAME = %s
            ORDER BY SEQ_IN_INDEX
            """,
            (table, index_name),
        )
        existing_columns = [row[0] for row in cursor.fetchall() or []]
        desired_columns = list(columns)
        if existing_columns == desired_columns:
            return

        if existing_columns:
            try:
                cursor.execute(f"ALTER TABLE {table} DROP INDEX {index_name}")
            except Exception:
                pass

        cursor.execute(
            f"ALTER TABLE {table} ADD UNIQUE KEY {index_name} ({', '.join(desired_columns)})"
        )
        if description:
            print(f"[MIGRATE] {description}")
    except Exception as e:
        print(f"[WARN] Failed to ensure unique index {table}.{index_name}: {e}")

def _migrate_columns(cursor):
    """Add missing columns to existing tables (schema migrations)."""
    from app.services.auto_label_service import ensure_auto_label_schema
    ensure_auto_label_schema(cursor)
    from app.services.zasyp_excel_service import ensure_zasyp_excel_schema
    ensure_zasyp_excel_schema(cursor)
    # plan_produkcji columns
    _add_column_if_missing(cursor, "plan_produkcji", "typ_produkcji", "VARCHAR(20) DEFAULT 'worki_zgrzewane_25'", "Dodawanie kolumny 'typ_produkcji'")
    _add_column_if_missing(cursor, "plan_produkcji", "nazwa_zlecenia", "VARCHAR(255) DEFAULT ''", "Dodawanie kolumny 'nazwa_zlecenia'")
    _add_column_if_missing(cursor, "plan_produkcji", "typ_zlecenia", "VARCHAR(50) DEFAULT ''", "Dodawanie kolumny 'typ_zlecenia'")
    _add_column_if_missing(cursor, "plan_produkcji", "nr_receptury", "VARCHAR(64) DEFAULT ''", "Dodawanie kolumny 'nr_receptury'")
    _add_column_if_missing(cursor, "plan_produkcji", "uszkodzone_worki", "INT DEFAULT 0", "Dodawanie kolumny 'uszkodzone_worki'")
    _add_column_if_missing(cursor, "plan_produkcji", "odrzuty_przesiewacz", "FLOAT DEFAULT 0", "Dodawanie kolumny 'odrzuty_przesiewacz'")
    _add_column_if_missing(cursor, "plan_produkcji", "is_deleted", "BOOLEAN DEFAULT 0", "Dodawanie kolumny 'is_deleted' dla soft delete")
    _add_column_if_missing(cursor, "plan_produkcji", "deleted_at", "DATETIME NULL", "Dodawanie kolumny 'deleted_at' dla soft delete")
    _add_column_if_missing(cursor, "dosypki", "szarza_id", "INT NULL DEFAULT NULL", "Dodawanie kolumny 'szarza_id' do dosypek")
    _add_column_if_missing(cursor, "dosypki", "kg_wydozowane", "FLOAT NULL", "Dodawanie kolumny 'kg_wydozowane' do dosypek")
    _add_column_if_missing(cursor, "dosypki", "kg_planowane", "FLOAT NULL", "Dodawanie kolumny 'kg_planowane' do dosypek")
    _add_column_if_missing(cursor, "dosypki", "anulowana", "BOOLEAN DEFAULT 0", "Dodawanie kolumny 'anulowana' do dosypek")
    _add_column_if_missing(cursor, "dosypki", "data_anulowania", "DATETIME NULL", "Dodawanie kolumny 'data_anulowania' do dosypek")
    _add_column_if_missing(cursor, "dosypki", "anulowal_login", "VARCHAR(100) NULL", "Dodawanie kolumny 'anulowal_login' do dosypek")
    _add_column_if_missing(cursor, "dziennik_zmiany", "linia", "VARCHAR(20) DEFAULT 'PSD'", "Dodawanie kolumny 'linia' do dziennik_zmiany")
    _add_column_if_missing(cursor, "dziennik_zmiany", "data_zakonczenia", "DATETIME NULL", "Dodawanie kolumny 'data_zakonczenia' do dziennik_zmiany")
    
    # szarze columns
    _add_column_if_missing(cursor, "szarze", "nr_szarzy", "INT NULL", "Dodawanie kolumny 'nr_szarzy' do szarze")

    # Compatibility layer for new terminology: keep physical table `szarze`, expose `zasypy` view.
    try:
        cursor.execute("""
            CREATE OR REPLACE VIEW zasypy AS
            SELECT
                id,
                plan_id,
                waga,
                data_dodania,
                godzina,
                pracownik_id,
                status,
                uwagi,
                nr_szarzy,
                nr_szarzy AS nr_zasypu
            FROM szarze
        """)
    except Exception:
        pass
    try:
        cursor.execute("""
            CREATE OR REPLACE VIEW zasypy_agro AS
            SELECT
                id,
                plan_id,
                waga,
                data_dodania,
                godzina,
                pracownik_id,
                status,
                uwagi,
                nr_szarzy,
                nr_szarzy AS nr_zasypu
            FROM szarze_agro
        """)
    except Exception:
        pass
    
    # Update typ_zlecenia for known quality orders
    try:
        cursor.execute("UPDATE plan_produkcji SET typ_zlecenia='jakosc' WHERE LOWER(TRIM(produkt)) IN ('dezynfekcja linii','dezynfekcja')")
    except Exception:
        pass

    # Backfill typ_zlecenia='carry_over_ghost' dla ghost Zasypów stworzonych przed wprowadzeniem pola
    try:
        cursor.execute("""
            UPDATE plan_produkcji
            SET typ_zlecenia = 'carry_over_ghost'
            WHERE LOWER(sekcja) = 'zasyp'
              AND status = 'zakonczone'
              AND real_start IS NULL
              AND (nazwa_zlecenia LIKE 'PRZENIESIONE z%' OR nazwa_zlecenia LIKE 'carry-over z%' OR nazwa_zlecenia LIKE 'Carry-over%')
              AND (typ_zlecenia IS NULL OR typ_zlecenia = '')
        """)
    except Exception:
        pass
    
    # plan_produkcji: Link Workowanie to Zasyp (1:1 relationship for exact order tracking)
    _add_column_if_missing(cursor, "plan_produkcji", "zasyp_id", "INT NULL DEFAULT NULL", "Dodawanie kolumny 'zasyp_id' - FK linkujacy Workowanie z Zasyp 1:1")

    # zasyp_etapy: one row per hall + plan + szarża + etap
    _ensure_unique_index(
        cursor,
        "zasyp_etapy",
        "uq_zasyp_etapy_linia_plan_etap",
        ["linia", "plan_id", "szarza_nr", "etap"],
        "Aktualizacja unikalności zasyp_etapy do (linia, plan_id, szarza_nr, etap)",
    )

    # AGRO etap 3 i 4 są opcjonalnymi krokami dosypki; nie scalać ich z etapem 2.

    # plan_produkcji_agro columns (AGRO hall)
    _add_column_if_missing(cursor, "plan_produkcji_agro", "typ_produkcji", "VARCHAR(20) DEFAULT 'agro'", "Dodawanie kolumny 'typ_produkcji' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "nazwa_zlecenia", "VARCHAR(255) DEFAULT ''", "Dodawanie kolumny 'nazwa_zlecenia' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "typ_zlecenia", "VARCHAR(50) DEFAULT ''", "Dodawanie kolumny 'typ_zlecenia' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "nr_receptury", "VARCHAR(64) DEFAULT ''", "Dodawanie kolumny 'nr_receptury' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "uszkodzone_worki", "INT DEFAULT 0", "Dodawanie kolumny 'uszkodzone_worki' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "odrzuty_przesiewacz", "FLOAT DEFAULT 0", "Dodawanie kolumny 'odrzuty_przesiewacz' (AGRO)")
    
    # Dodawanie lokalizacji dla wyrobów gotowych
    _add_column_if_missing(cursor, "magazyn_palety", "lokalizacja", "VARCHAR(50) DEFAULT 'MGW01'", "Dodawanie kolumny 'lokalizacja' do magazyn_palety")
    _add_column_if_missing(cursor, "magazyn_palety_agro", "lokalizacja", "VARCHAR(50) DEFAULT 'MGW01'", "Dodawanie kolumny 'lokalizacja' do magazyn_palety_agro")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "wyjasnienie_rozbieznosci", "TEXT", "Dodawanie kolumny 'wyjasnienie_rozbieznosci' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "is_deleted", "BOOLEAN DEFAULT 0", "Dodawanie kolumny 'is_deleted' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "deleted_at", "DATETIME NULL", "Dodawanie kolumny 'deleted_at' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "zasyp_id", "INT NULL DEFAULT NULL", "Dodawanie kolumny 'zasyp_id' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji", "start_machine_counter", "INT DEFAULT 0", "Dodawanie kolumny 'start_machine_counter' (PSD)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "start_machine_counter", "INT DEFAULT 0", "Dodawanie kolumny 'start_machine_counter' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "stop_machine_counter", "INT DEFAULT 0", "Dodawanie kolumny 'stop_machine_counter' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji", "start_pallet_counter", "INT DEFAULT 0", "Dodawanie kolumny 'start_pallet_counter' (PSD)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "start_pallet_counter", "INT DEFAULT 0", "Dodawanie kolumny 'start_pallet_counter' (AGRO)")
    
    # Usunięcie nieprawidłowych unikalnych indeksów na lokalizacji (lokacje takie jak MP01, ZUŻYTE, OSIP mogą zawierać wiele palet)
    for tbl in ["magazyn_surowce", "magazyn_agro_surowce", "magazyn_opakowania", "magazyn_agro_opakowania"]:
        prefix = tbl.replace('magazyn_', '')
        for idx_name in [f"uq_{prefix}_lokal", f"uq_{prefix}_nazwa_lokal"]:
            try:
                cursor.execute(f"ALTER TABLE {tbl} DROP INDEX {idx_name}")
            except Exception: pass
    
    # palety_workowanie columns
    _add_column_if_missing(cursor, "palety_workowanie", "tara", "FLOAT DEFAULT 0", "Dodawanie kolumny 'tara' do palet")
    _add_column_if_missing(cursor, "palety_workowanie", "waga_brutto", "FLOAT DEFAULT 0", "Dodawanie kolumny 'waga_brutto' do palet")
    _add_column_if_missing(cursor, "palety_workowanie", "status", "VARCHAR(20) DEFAULT 'do_przyjecia'", "Dodawanie kolumny 'status' do palet")
    _add_column_if_missing(cursor, "palety_workowanie", "dodal_login", "VARCHAR(100) DEFAULT NULL", "Dodawanie kolumny 'dodal_login' do palet")
    _add_column_if_missing(cursor, "palety_workowanie", "data_potwierdzenia", "DATETIME NULL", "Dodawanie kolumny 'data_potwierdzenia' do palet")
    _add_column_if_missing(cursor, "palety_workowanie", "czas_potwierdzenia_s", "INT NULL", "Dodawanie kolumny 'czas_potwierdzenia_s' do palet")
    _add_column_if_missing(cursor, "palety_workowanie", "czas_rzeczywistego_potwierdzenia", "TIME NULL", "Dodawanie kolumny 'czas_rzeczywistego_potwierdzenia' do palet")
    # Store confirmed weight separately to avoid overwriting original Workowanie weight
    _add_column_if_missing(cursor, "palety_workowanie", "waga_potwierdzona", "FLOAT NULL", "Dodawanie kolumny 'waga_potwierdzona' do palet")

    # palety_agro columns (AGRO hall)
    _add_column_if_missing(cursor, "palety_agro", "tara", "FLOAT DEFAULT 0", "Dodawanie kolumny 'tara' do palet (AGRO)")
    _add_column_if_missing(cursor, "palety_agro", "waga_brutto", "FLOAT DEFAULT 0", "Dodawanie kolumny 'waga_brutto' do palet (AGRO)")
    _add_column_if_missing(cursor, "palety_agro", "status", "VARCHAR(20) DEFAULT 'do_przyjecia'", "Dodawanie kolumny 'status' do palet (AGRO)")
    _add_column_if_missing(cursor, "palety_agro", "dodal_login", "VARCHAR(100) DEFAULT NULL", "Dodawanie kolumny 'dodal_login' do palet (AGRO)")
    _add_column_if_missing(cursor, "palety_agro", "data_potwierdzenia", "DATETIME NULL", "Dodawanie kolumny 'data_potwierdzenia' do palet (AGRO)")
    _add_column_if_missing(cursor, "palety_agro", "czas_potwierdzenia_s", "INT NULL", "Dodawanie kolumny 'czas_potwierdzenia_s' do palet (AGRO)")
    _add_column_if_missing(cursor, "palety_agro", "czas_rzeczywistego_potwierdzenia", "TIME NULL", "Dodawanie kolumny 'czas_rzeczywistego_potwierdzenia' do palet (AGRO)")
    _add_column_if_missing(cursor, "palety_agro", "waga_potwierdzona", "FLOAT NULL", "Dodawanie kolumny 'waga_potwierdzona' do palet (AGRO)")
    
    # Dodanie nr_palety do tabel buforowych
    _add_column_if_missing(cursor, "palety_workowanie", "nr_palety", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_palety' do palety_workowanie")
    _add_column_if_missing(cursor, "palety_agro", "nr_palety", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_palety' do palety_agro")
    _add_column_if_missing(cursor, "palety_workowanie", "nr_plomby", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_plomby' do palety_workowanie")
    _add_column_if_missing(cursor, "palety_agro", "nr_plomby", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_plomby' do palety_agro")

    # aktywne_sesje columns
    _add_column_if_missing(cursor, "aktywne_sesje", "ip_address", "VARCHAR(64) NULL", "Dodawanie kolumny 'ip_address' do aktywne_sesje")

    # magazyn_palety columns & index unification
    _add_column_if_missing(cursor, "magazyn_palety", "linia", "VARCHAR(20) NOT NULL DEFAULT 'PSD'", "Dodawanie kolumny 'linia' do magazyn_palety")
    _add_column_if_missing(cursor, "magazyn_palety", "is_loaded", "TINYINT(1) DEFAULT 0", "Dodawanie kolumny 'is_loaded' do magazyn_palety")
    _add_column_if_missing(cursor, "magazyn_palety", "nr_palety", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_palety' do magazyn_palety")
    _add_column_if_missing(cursor, "magazyn_palety", "nr_plomby", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_plomby' do magazyn_palety")

    try:
        cursor.execute("ALTER TABLE magazyn_palety DROP INDEX uq_magazyn_palety_paleta_workowanie")
    except Exception:
        pass
    try:
        cursor.execute("ALTER TABLE magazyn_palety ADD UNIQUE INDEX uq_magazyn_palety_paleta_linia (paleta_workowanie_id, linia)")
    except Exception:
        pass
    try:
        cursor.execute("ALTER TABLE magazyn_palety ADD INDEX idx_magazyn_palety_linia (linia)")
    except Exception:
        pass

    # Legacy magazyn_palety_agro compatibility
    _add_column_if_missing(cursor, "magazyn_palety_agro", "nr_palety", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_palety' do magazyn_palety_agro")
    _add_column_if_missing(cursor, "magazyn_palety_agro", "nr_plomby", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_plomby' do magazyn_palety_agro")
    _add_column_if_missing(cursor, "magazyn_palety_agro", "linia", "VARCHAR(20) DEFAULT 'AGRO'", "Dodawanie kolumny 'linia' do magazyn_palety_agro")
    _add_column_if_missing(cursor, "magazyn_palety_agro", "user_login", "VARCHAR(100) DEFAULT NULL", "Dodawanie kolumny 'user_login' do magazyn_palety_agro")
    _add_column_if_missing(cursor, "magazyn_palety_agro", "data_potwierdzenia", "DATETIME DEFAULT CURRENT_TIMESTAMP", "Dodawanie kolumny 'data_potwierdzenia' do magazyn_palety_agro")
    _add_column_if_missing(cursor, "magazyn_palety_agro", "created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP", "Dodawanie kolumny 'created_at' do magazyn_palety_agro")
    
    _add_column_if_missing(cursor, "drukarki", "typ_drukarki", "VARCHAR(50) DEFAULT 'etykiet'", "Dodawanie kolumny 'typ_drukarki' do drukarki")
    
    # agro_mix_rozliczenie columns
    _add_column_if_missing(cursor, "agro_mix_rozliczenie", "zuzyte_kiedy", "DATETIME NULL", "Dodawanie kolumny 'zuzyte_kiedy' do agro_mix_rozliczenie")

    # agro_workowanie_rozliczenie — rozszerzenie o straty, liczniki MQTT i typ zdarzenia (Folio flow)
    _add_column_if_missing(cursor, "agro_workowanie_rozliczenie", "straty_worki", "FLOAT DEFAULT 0", "Dodawanie kolumny 'straty_worki' do agro_workowanie_rozliczenie")
    _add_column_if_missing(cursor, "agro_workowanie_rozliczenie", "licznik_start", "INT DEFAULT 0", "Dodawanie kolumny 'licznik_start' do agro_workowanie_rozliczenie")
    _add_column_if_missing(cursor, "agro_workowanie_rozliczenie", "licznik_stop", "INT DEFAULT 0", "Dodawanie kolumny 'licznik_stop' do agro_workowanie_rozliczenie")
    _add_column_if_missing(cursor, "agro_workowanie_rozliczenie", "pozostalo_na_rolce", "FLOAT DEFAULT 0", "Dodawanie kolumny 'pozostalo_na_rolce' do agro_workowanie_rozliczenie")
    _add_column_if_missing(cursor, "agro_workowanie_rozliczenie", "lokalizacja_zwrotu", "VARCHAR(100) DEFAULT NULL", "Dodawanie kolumny 'lokalizacja_zwrotu' do agro_workowanie_rozliczenie")
    _add_column_if_missing(cursor, "agro_workowanie_rozliczenie", "typ_zdarzenia", "VARCHAR(30) DEFAULT 'ROZLICZENIE'", "Dodawanie kolumny 'typ_zdarzenia' do agro_workowanie_rozliczenie")
    _add_column_if_missing(cursor, "agro_workowanie_rozliczenie", "link_id", "INT NULL DEFAULT NULL", "Dodawanie kolumny 'link_id' (FK do agro_plan_opakowania) do agro_workowanie_rozliczenie")

    # agro_plan_opakowania — licznik MQTT przy wsadzeniu rolki
    _add_column_if_missing(cursor, "agro_plan_opakowania", "licznik_start", "INT DEFAULT 0", "Dodawanie kolumny 'licznik_start' (MQTT) do agro_plan_opakowania")
    
    # raporty_koncowe columns
    _add_column_if_missing(cursor, "raporty_koncowe", "sekcja", "VARCHAR(50)", "Dodawanie kolumny 'sekcja' do raporty_koncowe")
    _add_column_if_missing(cursor, "raporty_koncowe", "lider_id", "INT", "Dodawanie kolumny 'lider_id' do raporty_koncowe")
    _add_column_if_missing(cursor, "raporty_koncowe", "summary_json", "LONGTEXT", "Dodawanie kolumny 'summary_json' do raporty_koncowe")
    _add_column_if_missing(cursor, "raporty_koncowe", "created_at", "DATETIME DEFAULT CURRENT_TIMESTAMP", "Dodawanie kolumny 'created_at' do raporty_koncowe")
    
    # dziennik_zmiany (awarii) columns
    # _add_column_if_missing(cursor, "dziennik_zmiany", "status_zglosnienia", "VARCHAR(30) DEFAULT 'zgłoszony'", "Dodawanie kolumny 'status_zglosnienia' do dziennik_zmiany")  # DEPRECATED: Using single 'status' field instead
    _add_column_if_missing(cursor, "dziennik_zmiany", "data_zakonczenia", "DATE NULL", "Dodawanie kolumny 'data_zakonczenia' do dziennik_zmiany")
    
    # user/employee columns
    _add_column_if_missing(cursor, "uzytkownicy", "grupa", "VARCHAR(50) DEFAULT ''", "Dodawanie kolumny 'grupa' do uzytkownicy")
    _add_column_if_missing(cursor, "pracownicy", "grupa", "VARCHAR(50) DEFAULT ''", "Dodawanie kolumny 'grupa' do pracownicy")
    _add_column_if_missing(cursor, "uzytkownicy", "pracownik_id", "INT NULL", "Dodawanie kolumny 'pracownik_id' do uzytkownicy")
    _add_column_if_missing(cursor, "uzytkownicy", "email", "VARCHAR(255) DEFAULT ''", "Dodawanie kolumny 'email' do uzytkownicy")
    _add_column_if_missing(cursor, "pracownicy", "email", "VARCHAR(255) DEFAULT ''", "Dodawanie kolumny 'email' do pracownicy")
    _add_column_if_missing(cursor, "pracownicy", "urlop_biezacy", "INT DEFAULT 0", "Dodawanie kolumny 'urlop_biezacy' do pracownicy")
    _add_column_if_missing(cursor, "pracownicy", "urlop_zalegly", "INT DEFAULT 0", "Dodawanie kolumny 'urlop_zalegly' do pracownicy")
    _add_column_if_missing(cursor, "pracownicy", "widoczny_agro", "TINYINT(1) DEFAULT 1", "Dodawanie kolumny 'widoczny_agro' do pracownicy")

    # bufor columns
    _add_column_if_missing(cursor, "bufor", "linia", "VARCHAR(10) DEFAULT 'PSD'", "Dodawanie kolumny 'linia' do bufor (rozróżnienie PSD/AGRO)")

    # magazyn ruch columns
    _add_column_if_missing(cursor, "magazyn_ruch", "zbiornik", "VARCHAR(100) DEFAULT NULL", "Dodawanie kolumny 'zbiornik' do magazyn_ruch (nr zbiornika przy pobraniu)")
    _add_column_if_missing(cursor, "magazyn_agro_ruch", "zbiornik", "VARCHAR(100) DEFAULT NULL", "Dodawanie kolumny 'zbiornik' do magazyn_agro_ruch (nr zbiornika przy pobraniu)")

    # magazyn ruch – referencja do ruchu źródłowego (np. ZWROT → PRODUKCJA)
    _add_column_if_missing(cursor, "magazyn_ruch", "ruch_zrodlowy_id", "INT NULL", "Dodawanie kolumny 'ruch_zrodlowy_id' do magazyn_ruch")
    _add_column_if_missing(cursor, "magazyn_agro_ruch", "ruch_zrodlowy_id", "INT NULL", "Dodawanie kolumny 'ruch_zrodlowy_id' do magazyn_agro_ruch")

    # notifications targeting and bug replies
    _add_column_if_missing(cursor, "powiadomienia", "odbiorca_login", "VARCHAR(100) NULL", "Dodawanie kolumny 'odbiorca_login' do powiadomienia")
    _add_column_if_missing(cursor, "zgloszenia_bledow", "odpowiedz_admina", "TEXT NULL", "Dodawanie kolumny 'odpowiedz_admina' do zgloszenia_bledow")
    _add_column_if_missing(cursor, "zgloszenia_bledow", "odpowiedz_timestamp", "DATETIME NULL", "Dodawanie kolumny 'odpowiedz_timestamp' do zgloszenia_bledow")
    _add_column_if_missing(cursor, "zgloszenia_bledow", "odpowiedz_by_login", "VARCHAR(50) NULL", "Dodawanie kolumny 'odpowiedz_by_login' do zgloszenia_bledow")

    # Traceability and packaging columns for all warehouse tables
    for tbl in ["magazyn_palety", "magazyn_palety_agro", "magazyn_surowce", "magazyn_agro_surowce", "magazyn_opakowania", "magazyn_agro_opakowania", "magazyn_ruch", "magazyn_agro_ruch"]:
        _add_column_if_missing(cursor, tbl, "lokalizacja", "VARCHAR(100) NULL", f"Dodawanie kolumny 'lokalizacja' do {tbl}")
        _add_column_if_missing(cursor, tbl, "nr_partii", "VARCHAR(100) NULL", f"Dodawanie kolumny 'nr_partii' do {tbl}")
        _add_column_if_missing(cursor, tbl, "data_produkcji", "DATE NULL", f"Dodawanie kolumny 'data_produkcji' do {tbl}")
        _add_column_if_missing(cursor, tbl, "data_przydatnosci", "DATE NULL", f"Dodawanie kolumny 'data_przydatnosci' do {tbl}")
        # For opakowania table, use 'Karton' as default, for others use 'bags'
        typ_default = "VARCHAR(50) DEFAULT 'Karton'" if tbl.endswith('opakowania') else "VARCHAR(50) DEFAULT 'bags'"
        _add_column_if_missing(cursor, tbl, "typ_opakowania", typ_default, f"Dodawanie kolumny 'typ_opakowania' do {tbl}")
        _add_column_if_missing(cursor, tbl, "is_blocked", "BOOLEAN DEFAULT 0", f"Dodawanie kolumny 'is_blocked' do {tbl}")

    for tbl in ["magazyn_surowce", "magazyn_agro_surowce", "magazyn_opakowania", "magazyn_agro_opakowania", "magazyn_dodatki"]:
        _add_column_if_missing(cursor, tbl, "nr_palety", "VARCHAR(100) NULL", f"Dodawanie kolumny 'nr_palety' do {tbl}")
        _add_column_if_missing(cursor, tbl, "is_depozyt", "TINYINT(1) NOT NULL DEFAULT 0", f"Dodawanie kolumny 'is_depozyt' do {tbl}")
    _add_column_if_missing(cursor, "magazyn_dostawy", "is_depozyt", "TINYINT(1) NOT NULL DEFAULT 0", "Dodawanie kolumny 'is_depozyt' do magazyn_dostawy")

    _add_column_if_missing(cursor, "osip_transfers", "email_sent_at", "DATETIME NULL", "Dodawanie kolumny 'email_sent_at' do osip_transfers")
    _add_column_if_missing(cursor, "osip_transfers", "email_sent_to", "VARCHAR(255) NULL", "Dodawanie kolumny 'email_sent_to' do osip_transfers")
    _add_column_if_missing(cursor, "plan_produkcji", "typ_zlecenia", "VARCHAR(50) DEFAULT ''", "Dodawanie kolumny 'typ_zlecenia' do plan_produkcji")
    _add_column_if_missing(cursor, "wiaderka_maluchy", "data_skompletowania", "DATETIME NULL", "Dodawanie kolumny 'data_skompletowania' do wiaderka_maluchy")
    _add_column_if_missing(cursor, "wiaderka_maluchy", "oczekiwana_ilosc_surowcow", "INT NULL", "Dodawanie kolumny 'oczekiwana_ilosc_surowcow' do wiaderka_maluchy")
    
    # Inwentaryzacja wpisy packaging type
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_wpisy", "typ_opakowania", "VARCHAR(50) DEFAULT 'brak'", "Dodawanie kolumny 'typ_opakowania' do wpisów inwentaryzacyjnych")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_wpisy", "jednostka", "VARCHAR(10) DEFAULT 'kg'", "Dodawanie kolumny 'jednostka' do wpisów inwentaryzacyjnych")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_sesje", "lokalizacja", "VARCHAR(100) DEFAULT 'Wszystko'", "Dodawanie kolumny 'lokalizacja' do sesji inwentaryzacyjnych")

    # Inwentaryzacja produkcji (AGRO) columns
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_sesje", "linia", "VARCHAR(10) DEFAULT 'AGRO'", "Dodawanie kolumny 'linia' do sesji inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_sesje", "lokalizacja", "VARCHAR(100) DEFAULT 'WSZYSTKO'", "Dodawanie kolumny 'lokalizacja' do sesji inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_sesje", "comment", "TEXT", "Dodawanie kolumny 'comment' do sesji inwentaryzacji produkcji")

    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "ruch_id", "INT NULL", "Dodawanie kolumny 'ruch_id' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "old_ruch_id", "INT NULL", "Dodawanie kolumny 'old_ruch_id' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "surowiec_nazwa", "VARCHAR(255) DEFAULT ''", "Dodawanie kolumny 'surowiec_nazwa' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "waga_systemowa", "DECIMAL(12,2) DEFAULT 0", "Dodawanie kolumny 'waga_systemowa' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "waga_faktyczna", "DECIMAL(12,2) DEFAULT 0", "Dodawanie kolumny 'waga_faktyczna' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "data_wpisu", "DATETIME DEFAULT CURRENT_TIMESTAMP", "Dodawanie kolumny 'data_wpisu' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "paleta_id", "INT NULL", "Dodawanie kolumny 'paleta_id' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "nr_palety", "VARCHAR(100) DEFAULT ''", "Dodawanie kolumny 'nr_palety' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "nr_partii", "VARCHAR(100) DEFAULT ''", "Dodawanie kolumny 'nr_partii' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "data_produkcji", "DATE NULL", "Dodawanie kolumny 'data_produkcji' do wpisów inwentaryzacji produkcji")
    _add_column_if_missing(cursor, "magazyn_inwentaryzacja_produkcji_wpisy", "data_przydatnosci", "DATE NULL", "Dodawanie kolumny 'data_przydatnosci' do wpisów inwentaryzacji produkcji")

    _ensure_unique_index(
        cursor,
        "magazyn_inwentaryzacja_produkcji_wpisy",
        "uq_mag_prod_inv_wpisy_zbiornik",
        ["sesja_id", "zbiornik"],
        "Unikalny indeks (sesja_id, zbiornik) dla inwentaryzacji produkcji",
    )

    # Własna data produkcji dla planów
    _add_column_if_missing(cursor, "plan_produkcji", "data_produkcji", "DATE DEFAULT NULL", "Dodawanie kolumny 'data_produkcji' (PSD)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "data_produkcji", "DATE DEFAULT NULL", "Dodawanie kolumny 'data_produkcji' (AGRO)")
    
    # Typ opakowania (worki/bigbag) dla workownia - określa czy pokazywać pola folii/etykiet
    _add_column_if_missing(cursor, "plan_produkcji", "typ_opakowania", "VARCHAR(20) DEFAULT 'worki'", "Dodawanie kolumny 'typ_opakowania' (PSD)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "typ_opakowania", "VARCHAR(20) DEFAULT 'worki'", "Dodawanie kolumny 'typ_opakowania' (AGRO)")
    
    _add_column_if_missing(cursor, "plan_produkcji_agro", "opakowanie_id", "INT NULL DEFAULT NULL", "Dodawanie kolumny 'opakowanie_id' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "etykieta_id", "INT NULL DEFAULT NULL", "Dodawanie kolumny 'etykieta_id' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "start_checklist_operator_login", "VARCHAR(100) NULL", "Dodawanie kolumny 'start_checklist_operator_login' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "start_checklist_operator_at", "DATETIME NULL", "Dodawanie kolumny 'start_checklist_operator_at' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "start_checklist_quality_login", "VARCHAR(100) NULL", "Dodawanie kolumny 'start_checklist_quality_login' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "start_checklist_quality_at", "DATETIME NULL", "Dodawanie kolumny 'start_checklist_quality_at' (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "nr_partii", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_partii' - numer partii produkcji (AGRO)")
    _add_column_if_missing(cursor, "plan_produkcji", "nr_partii", "VARCHAR(100) NULL", "Dodawanie kolumny 'nr_partii' - numer partii produkcji (PSD)")
    _add_column_if_missing(cursor, "plan_produkcji", "termin_przydatnosci", "VARCHAR(50) DEFAULT NULL", "Dodawanie kolumny 'termin_przydatnosci' (PSD)")
    _add_column_if_missing(cursor, "plan_produkcji_agro", "termin_przydatnosci", "VARCHAR(50) DEFAULT NULL", "Dodawanie kolumny 'termin_przydatnosci' (AGRO)")

    # Rejestr produktów - domyślny worek/folia i etykieta
    _add_column_if_missing(cursor, "produkty_receptury", "opakowanie_id", "INT NULL DEFAULT NULL", "Dodawanie kolumny 'opakowanie_id' do rejestru produktów")
    _add_column_if_missing(cursor, "produkty_receptury", "etykieta_id", "INT NULL DEFAULT NULL", "Dodawanie kolumny 'etykieta_id' do rejestru produktów")

    try:
        cursor.execute("SHOW INDEX FROM plan_produkcji_agro WHERE Key_name = 'idx_plan_agro_opakowanie'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji_agro ADD INDEX idx_plan_agro_opakowanie (opakowanie_id)")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_plan_agro_opakowanie: {e}")

    try:
        cursor.execute("SHOW INDEX FROM plan_produkcji_agro WHERE Key_name = 'idx_plan_agro_etykieta'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji_agro ADD INDEX idx_plan_agro_etykieta (etykieta_id)")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_plan_agro_etykieta: {e}")

    # Performance indexes for dashboard queries
    try:
        cursor.execute("SHOW INDEX FROM plan_produkcji WHERE Key_name = 'idx_plan_data_status_deleted'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji ADD INDEX idx_plan_data_status_deleted (data_planu, status, is_deleted)")
            print("[OK] Added composite index idx_plan_data_status_deleted to plan_produkcji")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_plan_data_status_deleted: {e}")

    try:
        cursor.execute("SHOW INDEX FROM plan_produkcji_agro WHERE Key_name = 'idx_plan_agro_data_status_deleted'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji_agro ADD INDEX idx_plan_agro_data_status_deleted (data_planu, status, is_deleted)")
            print("[OK] Added composite index idx_plan_agro_data_status_deleted to plan_produkcji_agro")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_plan_agro_data_status_deleted: {e}")

    try:
        cursor.execute("SHOW INDEX FROM plan_produkcji WHERE Key_name = 'idx_plan_sekcja_data'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji ADD INDEX idx_plan_sekcja_data (sekcja, data_planu, status)")
            print("[OK] Added composite index idx_plan_sekcja_data to plan_produkcji")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_plan_sekcja_data: {e}")

    try:
        cursor.execute("SHOW INDEX FROM plan_produkcji_agro WHERE Key_name = 'idx_plan_agro_sekcja_data'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji_agro ADD INDEX idx_plan_agro_sekcja_data (sekcja, data_planu, status)")
            print("[OK] Added composite index idx_plan_agro_sekcja_data to plan_produkcji_agro")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_plan_agro_sekcja_data: {e}")

    # Indexes for bufor queries
    try:
        cursor.execute("SHOW INDEX FROM bufor WHERE Key_name = 'idx_bufor_data_status'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE bufor ADD INDEX idx_bufor_data_status (data_planu, status, linia)")
            print("[OK] Added composite index idx_bufor_data_status to bufor")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_bufor_data_status: {e}")

    try:
        cursor.execute("SHOW INDEX FROM bufor_agro WHERE Key_name = 'idx_bufor_agro_data_status'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE bufor_agro ADD INDEX idx_bufor_agro_data_status (data_planu, status)")
            print("[OK] Added composite index idx_bufor_agro_data_status to bufor_agro")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_bufor_agro_data_status: {e}")

    # Additional performance indexes for AGRO workowanie page
    try:
        cursor.execute("SHOW INDEX FROM palety_agro WHERE Key_name = 'idx_palety_agro_plan_id'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE palety_agro ADD INDEX idx_palety_agro_plan_id (plan_id)")
            print("[OK] Added index idx_palety_agro_plan_id to palety_agro")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_palety_agro_plan_id: {e}")

    try:
        cursor.execute("SHOW INDEX FROM agro_workowanie_rozliczenie WHERE Key_name = 'idx_agro_work_rozl_plan'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE agro_workowanie_rozliczenie ADD INDEX idx_agro_work_rozl_plan (plan_id, created_at)")
            print("[OK] Added index idx_agro_work_rozl_plan to agro_workowanie_rozliczenie")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_agro_work_rozl_plan: {e}")

    try:
        cursor.execute("SHOW INDEX FROM magazyn_opakowania WHERE Key_name = 'idx_maga_opak_linia'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE magazyn_opakowania ADD INDEX idx_maga_opak_linia (linia)")
            print("[OK] Added index idx_maga_opak_linia to magazyn_opakowania")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_maga_opak_linia: {e}")

    try:
        cursor.execute("SHOW INDEX FROM dziennik_zmiany WHERE Key_name = 'idx_dziennik_data_linia'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE dziennik_zmiany ADD INDEX idx_dziennik_data_linia (data_wpisu, sekcja)")
            print("[OK] Added index idx_dziennik_data_linia to dziennik_zmiany")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_dziennik_data_linia: {e}")

    try:
        cursor.execute("SHOW INDEX FROM szarze_agro WHERE Key_name = 'idx_szarze_agro_plan'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE szarze_agro ADD INDEX idx_szarze_agro_plan (plan_id, data_dodania)")
            print("[OK] Added index idx_szarze_agro_plan to szarze_agro")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_szarze_agro_plan: {e}")

    try:
        cursor.execute("SHOW INDEX FROM dosypki_agro WHERE Key_name = 'idx_dosypki_agro_plan'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE dosypki_agro ADD INDEX idx_dosypki_agro_plan (plan_id, szarza_id)")
            print("[OK] Added index idx_dosypki_agro_plan to dosypki_agro")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_dosypki_agro_plan: {e}")

    try:
        cursor.execute("SHOW INDEX FROM agro_mix_rozliczenie WHERE Key_name = 'idx_agro_mix_zuzyte'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE agro_mix_rozliczenie ADD INDEX idx_agro_mix_zuzyte (zuzyte_w_id)")
            print("[OK] Added index idx_agro_mix_zuzyte to agro_mix_rozliczenie")
    except Exception as e:
        print(f"[WARN] Failed to add index idx_agro_mix_zuzyte: {e}")

    try:
        cursor.execute("SHOW COLUMNS FROM palety_agro LIKE 'nr_palety_lp'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE palety_agro ADD COLUMN nr_palety_lp INT NULL")
            print("[OK] Added column nr_palety_lp to palety_agro")
    except Exception as e:
        print(f"[WARN] Failed to add column nr_palety_lp to palety_agro: {e}")

    try:
        cursor.execute("SHOW COLUMNS FROM magazyn_palety_agro LIKE 'nr_palety_lp'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE magazyn_palety_agro ADD COLUMN nr_palety_lp INT NULL")
            print("[OK] Added column nr_palety_lp to magazyn_palety_agro")
    except Exception as e:
        print(f"[WARN] Failed to add column nr_palety_lp to magazyn_palety_agro: {e}")


    try:
        cursor.execute("SHOW COLUMNS FROM plan_produkcji LIKE 'created_at'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji ADD COLUMN created_at DATETIME DEFAULT CURRENT_TIMESTAMP")
            print("[OK] Added column created_at to plan_produkcji")
    except Exception as e:
        print(f"[WARN] Failed to add column created_at to plan_produkcji: {e}")

    try:
        cursor.execute("SHOW COLUMNS FROM plan_produkcji LIKE 'rodzaj_palety'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji ADD COLUMN rodzaj_palety VARCHAR(50) DEFAULT 'krajowa'")
            print("[OK] Added column rodzaj_palety to plan_produkcji")
    except Exception as e:
        print(f"[WARN] Failed to add column rodzaj_palety to plan_produkcji: {e}")

    try:
        cursor.execute("SHOW COLUMNS FROM plan_produkcji_agro LIKE 'rodzaj_palety'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE plan_produkcji_agro ADD COLUMN rodzaj_palety VARCHAR(50) DEFAULT 'krajowa'")
            print("[OK] Added column rodzaj_palety to plan_produkcji_agro")
    except Exception as e:
        print(f"[WARN] Failed to add column rodzaj_palety to plan_produkcji_agro: {e}")



    # Allow NULL for paleta_id in history and ensure nr_palety column exists
    try:
        cursor.execute("ALTER TABLE palety_historia MODIFY paleta_id INT NULL")
    except Exception:
        pass

    try:
        cursor.execute("SHOW COLUMNS FROM palety_historia LIKE 'nr_palety'")
        if not cursor.fetchone():
            cursor.execute("ALTER TABLE palety_historia ADD COLUMN nr_palety VARCHAR(100) NULL AFTER paleta_id")
            cursor.execute("ALTER TABLE palety_historia ADD INDEX idx_palety_historia_nr_palety (nr_palety)")
            print("[OK] Added column nr_palety and index to palety_historia")
    except Exception as e:
        print(f"[WARN] Failed to add column nr_palety to palety_historia: {e}")

    # Traceability v2: stable event identity, unambiguous entity type and quantities.
    _add_column_if_missing(cursor, "palety_historia", "event_id", "CHAR(36) NULL", "Dodawanie event_id do palety_historia")
    _add_column_if_missing(cursor, "palety_historia", "entity_type", "VARCHAR(50) NULL", "Dodawanie entity_type do palety_historia")
    _add_column_if_missing(cursor, "palety_historia", "operation_id", "VARCHAR(100) NULL", "Dodawanie operation_id do palety_historia")
    _add_column_if_missing(cursor, "palety_historia", "quantity_before", "DECIMAL(14,3) NULL", "Dodawanie quantity_before do palety_historia")
    _add_column_if_missing(cursor, "palety_historia", "quantity_after", "DECIMAL(14,3) NULL", "Dodawanie quantity_after do palety_historia")
    try:
        cursor.execute("UPDATE palety_historia SET event_id = UUID() WHERE event_id IS NULL OR event_id = ''")
        cursor.execute("UPDATE palety_historia SET entity_type = typ_palety WHERE entity_type IS NULL OR entity_type = ''")
        try:
            cursor.execute("ALTER TABLE palety_historia MODIFY event_id CHAR(36) NOT NULL DEFAULT (UUID())")
        except Exception as default_error:
            print(f"[WARN] Database UUID default not supported: {default_error}")
        cursor.execute("SHOW INDEX FROM palety_historia WHERE Key_name = 'uq_palety_historia_event_id'")
        if not cursor.fetchall():
            cursor.execute("ALTER TABLE palety_historia ADD UNIQUE INDEX uq_palety_historia_event_id (event_id)")
        cursor.execute("SHOW INDEX FROM palety_historia WHERE Key_name = 'idx_ph_sscc_time'")
        if not cursor.fetchall():
            cursor.execute("ALTER TABLE palety_historia ADD INDEX idx_ph_sscc_time (nr_palety, data_ruchu)")
        cursor.execute("SHOW INDEX FROM palety_historia WHERE Key_name = 'idx_ph_operation_id'")
        if not cursor.fetchall():
            cursor.execute("ALTER TABLE palety_historia ADD INDEX idx_ph_operation_id (operation_id)")
        cursor.execute("""
            SELECT TRIGGER_NAME FROM information_schema.TRIGGERS
            WHERE TRIGGER_SCHEMA = DATABASE()
              AND TRIGGER_NAME = 'bi_palety_historia_trace'
        """)
        if not cursor.fetchone():
            try:
                cursor.execute("""
                    CREATE TRIGGER bi_palety_historia_trace
                    BEFORE INSERT ON palety_historia
                    FOR EACH ROW
                    SET NEW.event_id = COALESCE(NULLIF(NEW.event_id, ''), UUID()),
                        NEW.entity_type = COALESCE(NULLIF(NEW.entity_type, ''), NEW.typ_palety)
                """)
            except Exception as trigger_error:
                print(f"[WARN] Traceability trigger not installed: {trigger_error}")
    except Exception as e:
        print(f"[WARN] Failed to add traceability indexes to palety_historia: {e}")

    # Clean up any past bug reports ("Robaczek") from downtime tables for PSD line
    try:
        cursor.execute("""
            DELETE FROM przestoje_produkcyjne 
            WHERE linia = 'PSD' AND (
                zdjecie_url LIKE '%/bugs/%' 
                OR kategoria LIKE '%Błąd systemu%'
                OR kategoria LIKE '%systemu / IT%'
                OR LOWER(kategoria) = 'it'
            )
        """)
        cursor.execute("""
            DELETE FROM przestoje_zasyp 
            WHERE linia = 'PSD' AND (
                zdjecie_url LIKE '%/bugs/%' 
                OR kategoria LIKE '%Błąd systemu%'
                OR kategoria LIKE '%systemu / IT%'
                OR LOWER(kategoria) = 'it'
            )
        """)
    except Exception as e:
        print(f"[WARN] Failed to purge bug reports from PSD downtimes: {e}")

def _seed_default_users(cursor):
    """Create default users if they don't exist."""
    # Migrate plaintext passwords to hashed
    cursor.execute("SELECT id, haslo FROM uzytkownicy")
    existing = cursor.fetchall()
    
    migrated = 0
    for row in existing:
        uid, pwd = row[0], row[1]
        if pwd:
            s = str(pwd)
            if not (s.startswith('pbkdf2:') or s.startswith('scrypt:') or s.startswith('sha1:')):
                new_h = generate_password_hash(s, method='pbkdf2:sha256')
                cursor.execute("UPDATE uzytkownicy SET haslo=%s WHERE id=%s", (new_h, uid))
                migrated += 1
    
    if migrated:
        print(f"[AUTH] Hashed {migrated} existing user passwords.")
    
    # Create default admin account if needed
    cursor.execute("SELECT id FROM uzytkownicy WHERE login='admin'")
    if not cursor.fetchone():
        init_pass = (os.environ.get('INITIAL_ADMIN_PASSWORD') or '').strip()
        if init_pass:
            from app.services.password_policy_service import password_policy_service
            is_valid, err_msg = password_policy_service.validate_password(init_pass)
            if not is_valid:
                print(f"[SECURITY ALERT] INITIAL_ADMIN_PASSWORD does not meet security policy: {err_msg}. Admin account creation aborted.")
            else:
                cursor.execute("INSERT INTO uzytkownicy (login, haslo, rola) VALUES (%s, %s, %s)", ('admin', generate_password_hash(init_pass, method='pbkdf2:sha256'), 'admin'))
                print("[SECURITY] Admin account initialized with verified secure password.")
        else:
            print("[SECURITY] No INITIAL_ADMIN_PASSWORD provided; skipping creation of default 'admin' account.")
    
    # Non-admin users (planista, magazynier, etc.) must be created securely
    # via CLI command `flask admin create-user` or through Admin Panel.
    # Automatic creation with default/hardcoded passwords has been disabled for security.

def _table_has_column(cursor, table_name, column_name):
    try:
        cursor.execute(
            "SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s",
            (table_name, column_name),
        )
        return bool(cursor.fetchone())
    except Exception:
        return False

def _standardize_warehouse_pallet_ids(cursor):
    """Normalize all warehouse nr_palety values to SSCC-like format: AAA + 18 digits."""
    from app.utils.pallet_id import generate_pallet_id, is_valid_pallet_id

    table_specs = [
        {'table': 'magazyn_surowce', 'type': 'surowiec', 'linia': 'PSD'},
        {'table': 'magazyn_opakowania', 'type': 'opakowanie', 'linia': 'PSD'},
        {'table': 'magazyn_dodatki', 'type': 'dodatek', 'linia': 'PSD'},
        {'table': 'magazyn_palety', 'type': 'wyrób gotowy', 'linia': 'PSD'},
        {'table': 'magazyn_palety_agro', 'type': 'wyrób gotowy', 'linia': 'AGRO'},
        {'table': 'palety_workowanie', 'type': 'wyrób gotowy', 'linia': 'PSD'},
        {'table': 'palety_agro', 'type': 'wyrób gotowy', 'linia': 'AGRO'},
    ]

    total_updated = 0
    for spec in table_specs:
        table_name = spec['table']

        if not _table_has_column(cursor, table_name, 'id'):
            continue
        if not _table_has_column(cursor, table_name, 'nr_palety'):
            continue

        try:
            cursor.execute(
                f"SELECT id, nr_palety FROM {table_name} "
                "WHERE nr_palety IS NULL OR TRIM(nr_palety) = '' OR nr_palety NOT REGEXP '^[A-Za-z]{3}[0-9]{18}$'"
            )
        except Exception:
            continue

        rows = cursor.fetchall() or []
        updated = 0
        for row_id, old_nr_palety in rows:
            if is_valid_pallet_id(old_nr_palety):
                continue

            new_nr_palety = generate_pallet_id(spec['linia'], type=spec['type'], record_id=row_id)
            cursor.execute(
                f"UPDATE {table_name} SET nr_palety = %s WHERE id = %s",
                (new_nr_palety, row_id),
            )
            updated += 1

        if updated:
            total_updated += updated
            print(f"[MIGRATE] Standaryzacja SSCC w {table_name}: {updated} rekordow")

    if total_updated:
        print(f"[OK] Zaktualizowano {total_updated} rekordow nr_palety do formatu AAA+18 cyfr")

def _seed_produkty(cursor):
    """Seed initial products/recipes into produkty_receptury table."""
    default_products = [
        ('MOM INSTANT', '', 'worki_zgrzewane_25'),
        ('MILK BAND BIAŁE', '', 'worki_zgrzewane_25'),
        ('HOLENDER', '', 'worki_zgrzewane_25'),
        ('testowe 45', '', 'worki_zgrzewane_25'),
    ]
    
    for nazwa, nr_receptury, typ in default_products:
        cursor.execute(
            "SELECT id FROM produkty_receptury WHERE nazwa_produktu=%s",
            (nazwa,)
        )
        existing = cursor.fetchall()
        if not existing:
            cursor.execute(
                "INSERT INTO produkty_receptury (nazwa_produktu, nr_receptury, typ_produkcji) VALUES (%s, %s, %s)",
                (nazwa, nr_receptury, typ)
            )
    
    print("[OK] Produkty zainicjalizowane w bazie danych")

def _seed_etykiety(cursor):
    """Seed initial labels into slownik_etykiety_agro table."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS slownik_etykiety_agro (
            id INT AUTO_INCREMENT PRIMARY KEY,
            nazwa VARCHAR(255) UNIQUE NOT NULL
        )
    """)
    
    default_labels = [
        "Biała",
        "Biała z paskiem brązowym",
        "Biała z paskiem czerwonym",
        "Biała z paskiem fioletowym",
        "Biała z paskiem żółtym"
    ]
    for label in default_labels:
        cursor.execute("SELECT id FROM slownik_etykiety_agro WHERE nazwa=%s", (label,))
        existing = cursor.fetchall()
        if not existing:
            cursor.execute("INSERT INTO slownik_etykiety_agro (nazwa) VALUES (%s)", (label,))
    
    print("[OK] Etykiety AGRO zainicjalizowane w bazie danych")

def _create_composite_indexes(cursor):
    """Create composite indexes for high-performance dashboard, MES, and WMS queries."""
    indexes_to_create = [
        ("plan_produkcji", "idx_pp_data_status_sekcja", "(data_planu, status, sekcja)"),
        ("plan_produkcji_agro", "idx_ppa_data_status", "(data_planu, status)"),
        ("palety_workowanie", "idx_pw_plan_status", "(plan_id, status)"),
        ("palety_agro", "idx_pa_plan_status", "(plan_id, status)"),
        ("szarze", "idx_sz_plan_status", "(plan_id, status)"),
        ("szarze_agro", "idx_sza_plan_status", "(plan_id, status)"),
        ("magazyn_surowce", "idx_ms_nazwa_stan", "(nazwa(50), stan_magazynowy)"),
        ("magazyn_opakowania", "idx_mo_nazwa_stan", "(nazwa(50), stan_magazynowy)"),
        ("magazyn_palety", "idx_mp_produkt_waga", "(produkt(50), waga_netto)"),
        ("magazyn_palety_agro", "idx_mpa_produkt_waga", "(produkt(50), waga_netto)"),
    ]
    for table, index_name, columns in indexes_to_create:
        try:
            cursor.execute(f"CREATE INDEX {index_name} ON {table} {columns}")
        except Exception:
            # Index already exists or table structure incompatible
            pass

def _migrate_single_database(db_name: str):
    """Run table creation and column migrations on specified database."""
    from app.config import DB_CONFIG
    cfg = dict(DB_CONFIG)
    cfg['database'] = db_name
    try:
        conn = mysql.connector.connect(**cfg, buffered=True)
        cursor = conn.cursor()
        _create_tables(cursor)
        _migrate_columns(cursor)
        _create_composite_indexes(cursor)
        conn.commit()
        cursor.close()
        conn.close()
        print(f"[OK] Schemat bazy '{db_name}' zaktualizowany.")
    except Exception as e:
        print(f"[WARN] Pominięto aktualizację bazy '{db_name}': {e}")

def setup_database():
    """Main setup function - orchestrates database initialization across both production and test DBs."""
    print("==========================================================================================")
    print("WARNING: Baza danych docelowo będzie wersjonowana przez Alembic (katalog 'alembic/').")
    print("Obecnie database_setup.py wciąż tworzy tabele dla kompatybilności wstecznej.")
    print("==========================================================================================")
    
    # Ensure both production and test databases are always synchronized
    for db_target in ('biblioteka', 'biblioteka_testowa'):
        _migrate_single_database(db_target)

    try:
        conn = get_db_connection()
        cursor = conn.cursor(buffered=True)
        
        # 1. Create all base tables
        _create_tables(cursor)
        
        # 2. Run migrations (add missing columns)
        _migrate_columns(cursor)

        # 2b. Normalize existing pallet IDs to SSCC-like format (AAA + 18 digits)
        _standardize_warehouse_pallet_ids(cursor)

        # 2c. Create composite indexes for high-speed indexing
        _create_composite_indexes(cursor)
        
        # 3. Seed initial products
        _seed_produkty(cursor)
        
        # Seed labels
        _seed_etykiety(cursor)
        
        # 4. Seed default users (including password migration)
        _seed_default_users(cursor)
        
        # 5. Auto-confirm all palety with data_dodania and set confirmation time to +2 min
        # NOTE: This migration could auto-confirm recently added palety on every app
        # startup. Only run it when explicitly requested via environment variable
        # `AUTO_CONFIRM_PALET=1` to avoid unexpected automatic acceptance.
        if os.environ.get('AUTO_CONFIRM_PALET') == '1':
            from app.repositories.production_repository import _auto_confirm_existing_palety
            _auto_confirm_existing_palety(cursor)
        else:
            print("[INFO] Skipping auto-confirm palet on startup (AUTO_CONFIRM_PALET not set)")
        
        conn.commit()
        cursor.close()
        conn.close()
        print("[OK] Baza danych jest gotowa!")
        
        # 6. Odświeź bufor dla obu linii
        from app.repositories.production_repository import refresh_bufor_queue
        refresh_bufor_queue(linia='PSD')
        refresh_bufor_queue(linia='AGRO')
        
    except Exception as e:
        print(f"[ERROR] Blad podczas inicjalizacji bazy danych: {e}")
        raise

