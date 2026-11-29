-- Automatic 1:1 label settlement ledger for AGRO Workowanie orders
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
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
