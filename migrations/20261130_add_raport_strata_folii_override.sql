-- MasterAdmin manual override table for foil loss shown in pallet production reports
CREATE TABLE IF NOT EXISTS raport_palet_strata_folii_korekty (
    id INT AUTO_INCREMENT PRIMARY KEY,
    linia VARCHAR(16) NOT NULL,
    plan_id INT NOT NULL,
    strata_szt INT NOT NULL,
    updated_by VARCHAR(100) NOT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uq_raport_strata_linia_plan (linia, plan_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
