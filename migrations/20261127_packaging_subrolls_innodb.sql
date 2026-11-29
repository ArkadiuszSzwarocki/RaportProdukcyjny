-- Preserve existing roll identities and quantities; enable atomic stock operations.
-- Execute against the explicitly selected application database.
ALTER TABLE magazyn_opakowania_rolki ENGINE=InnoDB;
