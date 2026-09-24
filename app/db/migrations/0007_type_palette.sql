-- Phase 6: activity type colours as a validated categorical palette (colour-blind safe on
-- adjacent pairs: hiking and walking were nearly identical before), plus a fixed chart
-- order in which adjacent types stay distinguishable (stacked bars, legends).
ALTER TABLE activity_types ADD COLUMN chart_order INTEGER NOT NULL DEFAULT 99;

UPDATE activity_types SET color = '#2A78D6', chart_order = 1 WHERE key = 'cycling';
UPDATE activity_types SET color = '#EB6834', chart_order = 2 WHERE key = 'hiking';
UPDATE activity_types SET color = '#1BAF7A', chart_order = 3 WHERE key = 'ski';
UPDATE activity_types SET color = '#EDA100', chart_order = 4 WHERE key = 'walking';
UPDATE activity_types SET color = '#E87BA4', chart_order = 5 WHERE key = 'trail_running';
UPDATE activity_types SET color = '#008300', chart_order = 6 WHERE key = 'mtb';
UPDATE activity_types SET color = '#1F5F99', chart_order = 7 WHERE key = 'water';
UPDATE activity_types SET color = '#E34948', chart_order = 8 WHERE key = 'running';
UPDATE activity_types SET color = '#6B7280', chart_order = 9 WHERE key = 'other';

-- colours are part of the overview payload: make every client reload it
UPDATE revision SET value = value + 1 WHERE id = 1;
