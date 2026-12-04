-- V43: identify injured players by Hockey-Reference id, not name
-- (two players named Elias Pettersson broke the name-based unique index)

ALTER TABLE player_injuries
ADD COLUMN IF NOT EXISTS player_ref VARCHAR(20);  -- nullable, holds e.g. 'petteel01'

DROP INDEX IF EXISTS idx_injuries_unique_active;

CREATE UNIQUE INDEX idx_injuries_unique_ref
    ON player_injuries(player_ref)
    WHERE is_current = TRUE;

-- Reset: existing current rows have no id, so retire them; the next scrape rebuilds
-- returned_at is deliberately left NULL, since the reset rows weren't returned
UPDATE player_injuries SET is_current = FALSE
WHERE is_current = TRUE AND player_ref IS NULL;

COMMENT ON COLUMN player_injuries.player_ref IS 'Hockey-Reference player id, e.g. petteel01';
