CREATE TABLE IF NOT EXISTS hits (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  ts      TEXT NOT NULL,      -- ISO 8601, UTC
  device  TEXT NOT NULL,      -- codice casuale del dispositivo (creato dal sito, salvato nel browser)
  path    TEXT NOT NULL,      -- pagina aperta
  ip      TEXT,
  country TEXT,
  region  TEXT,
  city    TEXT,
  ua      TEXT                -- User-Agent: browser e sistema operativo
);
CREATE INDEX IF NOT EXISTS hits_ts ON hits (ts);
CREATE INDEX IF NOT EXISTS hits_device ON hits (device);
CREATE TABLE IF NOT EXISTS labels (
  device TEXT PRIMARY KEY,
  name   TEXT NOT NULL        -- nome dato dal proprietario nella pagina degli accessi
);
