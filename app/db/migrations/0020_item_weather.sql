-- Historical weather per recorded tour (Open-Meteo, hourly values over the tour's time at the
-- middle of its bounding box). ``place_key`` says what it was fetched for: when the tour's
-- times or place change, it is fetched again. A row without ``cat`` means "no data".
CREATE TABLE item_weather (
    item_id    INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    place_key  TEXT    NOT NULL,
    cat        TEXT,            -- clear | cloudy | fog | rain | snow | storm
    temp_avg   REAL,            -- °C
    temp_min   REAL,
    temp_max   REAL,
    precip     REAL,            -- mm over the tour
    snow       REAL,            -- cm over the tour
    wind_max   REAL,            -- km/h
    gust_max   REAL,
    fetched_at REAL    NOT NULL
) STRICT;
