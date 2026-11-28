
CREATE DATABASE IF NOT EXISTS airline_dwh
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE airline_dwh;

SET FOREIGN_KEY_CHECKS = 0;

DROP TABLE IF EXISTS rebooking_route_legs;
DROP TABLE IF EXISTS fact_rebooking_routes;
DROP TABLE IF EXISTS fact_delay_predictions;
DROP TABLE IF EXISTS fact_flight_operations;
DROP TABLE IF EXISTS dim_weather_condition;
DROP TABLE IF EXISTS dim_airport;
DROP TABLE IF EXISTS dim_weather_zone;
DROP TABLE IF EXISTS dim_location;
DROP TABLE IF EXISTS dim_airline;
DROP TABLE IF EXISTS dim_date;
DROP TABLE IF EXISTS stg_flights;
DROP TABLE IF EXISTS stg_weather;
DROP TABLE IF EXISTS stg_airports;

SET FOREIGN_KEY_CHECKS = 1;

CREATE TABLE stg_airports (
    iata_code       CHAR(3)          NOT NULL PRIMARY KEY,
    airport_name    VARCHAR(160)     NOT NULL,
    city            VARCHAR(100)     NULL,
    state           VARCHAR(32)      NULL,
    country         CHAR(2)          NOT NULL,
    latitude        DOUBLE           NOT NULL,
    longitude       DOUBLE           NOT NULL,
    iana_timezone   VARCHAR(64)      NOT NULL,
    elevation_ft    DOUBLE           NULL,
    airport_type    VARCHAR(32)      NULL,
    CONSTRAINT chk_stg_airport_lat CHECK (latitude  BETWEEN -90  AND 90),
    CONSTRAINT chk_stg_airport_lon CHECK (longitude BETWEEN -180 AND 180)
) ENGINE=InnoDB;

CREATE TABLE stg_weather (
    iata_code            CHAR(3)     NOT NULL,
    obs_hour_utc         DATETIME    NOT NULL,
    temp_c               FLOAT       NULL,
    dew_point_c          FLOAT       NULL,
    humidity_pct         FLOAT       NULL,
    wind_speed_kt        FLOAT       NULL,
    visibility_mi        FLOAT       NULL,
    precip_mm            FLOAT       NULL,
    pressure_hpa         FLOAT       NULL,
    weather_type         VARCHAR(32) NULL,
    extreme_weather_flag TINYINT(1)  NOT NULL DEFAULT 0,
    is_imputed           TINYINT(1)  NOT NULL DEFAULT 0,
    PRIMARY KEY (iata_code, obs_hour_utc),
    CONSTRAINT fk_stg_wx_airport FOREIGN KEY (iata_code) REFERENCES stg_airports(iata_code)
) ENGINE=InnoDB;

CREATE TABLE stg_flights (
    stg_flight_id        BIGINT       NOT NULL AUTO_INCREMENT PRIMARY KEY,
    flight_date          DATE         NOT NULL,
    airline_code         VARCHAR(4)   NOT NULL,
    tail_number          VARCHAR(12)  NULL,
    flight_number        INT          NULL,
    origin               CHAR(3)      NOT NULL,
    dest                 CHAR(3)      NOT NULL,
    crs_dep_time         SMALLINT     NULL,
    dep_time             SMALLINT     NULL,
    dep_delay            FLOAT        NULL,
    crs_arr_time         SMALLINT     NULL,
    arr_time             SMALLINT     NULL,
    arr_delay            FLOAT        NULL,
    cancelled            TINYINT(1)   NOT NULL,
    cancellation_code    CHAR(1)      NULL,
    diverted             TINYINT(1)   NOT NULL,
    crs_elapsed_time     FLOAT        NULL,
    actual_elapsed_time  FLOAT        NULL,
    air_time             FLOAT        NULL,
    distance             FLOAT        NULL,
    carrier_delay        FLOAT        NULL,
    weather_delay        FLOAT        NULL,
    nas_delay            FLOAT        NULL,
    security_delay       FLOAT        NULL,
    late_aircraft_delay  FLOAT        NULL,
    origin_tz            VARCHAR(64)  NOT NULL,
    dest_tz              VARCHAR(64)  NOT NULL,
    sched_dep_local      DATETIME     NOT NULL,
    sched_dep_utc        DATETIME     NOT NULL,
    sched_arr_utc        DATETIME     NOT NULL,
    actual_dep_utc       DATETIME     NULL,
    actual_arr_utc       DATETIME     NULL,
    CONSTRAINT fk_stg_fl_origin FOREIGN KEY (origin) REFERENCES stg_airports(iata_code),
    CONSTRAINT fk_stg_fl_dest   FOREIGN KEY (dest)   REFERENCES stg_airports(iata_code)
) ENGINE=InnoDB;

CREATE TABLE dim_date (
    date_sk        INT         NOT NULL PRIMARY KEY,   -- YYYYMMDD
    full_date      DATE        NOT NULL UNIQUE,
    year           SMALLINT    NOT NULL,
    quarter        TINYINT     NOT NULL,
    month          TINYINT     NOT NULL,
    month_name     VARCHAR(12) NOT NULL,
    day_of_month   TINYINT     NOT NULL,
    day_of_week    TINYINT     NOT NULL,
    day_name       VARCHAR(12) NOT NULL,
    week_of_year   TINYINT     NOT NULL,
    is_weekend     TINYINT(1)  NOT NULL,
    is_us_holiday  TINYINT(1)  NOT NULL,
    season         VARCHAR(10) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE dim_airline (
    airline_sk     SMALLINT     NOT NULL PRIMARY KEY,
    airline_code   VARCHAR(4)   NOT NULL UNIQUE,
    airline_name   VARCHAR(100) NOT NULL
) ENGINE=InnoDB;

-- Snowflake outrigger 1 of dim_airport
CREATE TABLE dim_location (
    location_sk    INT          NOT NULL PRIMARY KEY,
    city           VARCHAR(100) NOT NULL,
    state          VARCHAR(32)  NOT NULL,
    country        CHAR(2)      NOT NULL,
    iana_timezone  VARCHAR(64)  NOT NULL,
    UNIQUE KEY uq_location (city, state, country, iana_timezone)
) ENGINE=InnoDB;

-- Snowflake outrigger 2 of dim_airport
CREATE TABLE dim_weather_zone (
    weather_zone_sk SMALLINT    NOT NULL PRIMARY KEY,
    climate_region  VARCHAR(64) NOT NULL,
    coastal_flag    TINYINT(1)  NOT NULL,
    UNIQUE KEY uq_weather_zone (climate_region, coastal_flag)
) ENGINE=InnoDB;

-- Normalized airport dimension with MySQL 8.0 geographic POINT (SRID 4326) for R-Tree SPATIAL INDEX
CREATE TABLE dim_airport (
    airport_sk      INT              NOT NULL PRIMARY KEY,
    iata_code       CHAR(3)          NOT NULL UNIQUE,
    airport_name    VARCHAR(160)     NOT NULL,
    latitude        DOUBLE           NOT NULL,
    longitude       DOUBLE           NOT NULL,
    elevation_ft    DOUBLE           NULL,
    airport_type    VARCHAR(32)      NULL,
    location_sk     INT              NOT NULL,
    weather_zone_sk SMALLINT         NOT NULL,
    geom_point      POINT SRID 4326  NOT NULL,
    CONSTRAINT fk_airport_location     FOREIGN KEY (location_sk)     REFERENCES dim_location(location_sk),
    CONSTRAINT fk_airport_weather_zone FOREIGN KEY (weather_zone_sk) REFERENCES dim_weather_zone(weather_zone_sk)
) ENGINE=InnoDB;

CREATE TABLE dim_weather_condition (
    weather_condition_sk SMALLINT    NOT NULL PRIMARY KEY,
    severity_category    VARCHAR(12) NOT NULL,  -- Clear | Moderate | Severe | Extreme | Unknown
    visibility_band      VARCHAR(16) NOT NULL,
    wind_band            VARCHAR(20) NOT NULL,
    precip_band          VARCHAR(16) NOT NULL,
    extreme_weather_flag TINYINT(1)  NOT NULL,
    UNIQUE KEY uq_wx_cond (severity_category, visibility_band, wind_band, precip_band, extreme_weather_flag)
) ENGINE=InnoDB;

-- ---------------------------------------------------------------------------
-- 3. OPERATIONS MART
-- ---------------------------------------------------------------------------
CREATE TABLE fact_flight_operations (
    flight_sk                   BIGINT      NOT NULL PRIMARY KEY,
    date_sk                     INT         NOT NULL,
    airline_sk                  SMALLINT    NOT NULL,
    origin_airport_sk           INT         NOT NULL,
    dest_airport_sk             INT         NOT NULL,
    origin_weather_condition_sk SMALLINT    NOT NULL,
    dest_weather_condition_sk   SMALLINT    NOT NULL,
    flight_number               INT         NULL,
    tail_number                 VARCHAR(12) NULL,
    sched_dep_utc               DATETIME    NOT NULL,
    sched_arr_utc               DATETIME    NOT NULL,
    actual_dep_utc              DATETIME    NULL,
    actual_arr_utc              DATETIME    NULL,
    dep_delay_min               FLOAT       NULL,
    arr_delay_min               FLOAT       NULL,
    cancelled                   TINYINT(1)  NOT NULL,
    cancellation_code           CHAR(1)     NULL,
    diverted                    TINYINT(1)  NOT NULL,
    is_on_time                  TINYINT(1)  NOT NULL,
    is_disrupted                TINYINT(1)  NOT NULL,
    is_weather_disrupted        TINYINT(1)  NOT NULL,
    crs_elapsed_min             FLOAT       NULL,
    actual_elapsed_min          FLOAT       NULL,
    air_time_min                FLOAT       NULL,
    distance_mi                 FLOAT       NULL,
    carrier_delay_min           FLOAT       NULL,
    weather_delay_min           FLOAT       NULL,
    nas_delay_min               FLOAT       NULL,
    security_delay_min          FLOAT       NULL,
    late_aircraft_delay_min     FLOAT       NULL,
    origin_severity_score       FLOAT       NULL,
    dest_severity_score         FLOAT       NULL,
    origin_temp_c               FLOAT       NULL,
    origin_wind_kt              FLOAT       NULL,
    origin_visibility_mi        FLOAT       NULL,
    origin_precip_mm            FLOAT       NULL,
    CONSTRAINT fk_fops_date      FOREIGN KEY (date_sk)                     REFERENCES dim_date(date_sk),
    CONSTRAINT fk_fops_airline   FOREIGN KEY (airline_sk)                  REFERENCES dim_airline(airline_sk),
    CONSTRAINT fk_fops_origin    FOREIGN KEY (origin_airport_sk)           REFERENCES dim_airport(airport_sk),
    CONSTRAINT fk_fops_dest      FOREIGN KEY (dest_airport_sk)             REFERENCES dim_airport(airport_sk),
    CONSTRAINT fk_fops_origin_wx FOREIGN KEY (origin_weather_condition_sk) REFERENCES dim_weather_condition(weather_condition_sk),
    CONSTRAINT fk_fops_dest_wx   FOREIGN KEY (dest_weather_condition_sk)   REFERENCES dim_weather_condition(weather_condition_sk)
) ENGINE=InnoDB;

CREATE TABLE fact_delay_predictions (
    flight_sk             BIGINT      NOT NULL PRIMARY KEY,
    predicted_delay_prob  FLOAT       NOT NULL,
    predicted_delayed     TINYINT(1)  NOT NULL,
    risk_band             VARCHAR(12) NOT NULL,
    actual_delayed        TINYINT(1)  NOT NULL,
    model_version         VARCHAR(20) NOT NULL,
    CONSTRAINT fk_fpred_flight FOREIGN KEY (flight_sk) REFERENCES fact_flight_operations(flight_sk)
) ENGINE=InnoDB;

CREATE TABLE fact_rebooking_routes (
    rebooking_sk           BIGINT      NOT NULL PRIMARY KEY,
    disrupted_flight_sk    BIGINT      NOT NULL,
    recommended_rank       TINYINT     NOT NULL,
    date_sk                INT         NOT NULL,
    origin_airport_sk      INT         NOT NULL,
    dest_airport_sk        INT         NOT NULL,
    disrupted_airline_sk   SMALLINT    NOT NULL,
    disruption_type        VARCHAR(12) NOT NULL,
    route_path             VARCHAR(64) NOT NULL,    
    airline_path           VARCHAR(32) NOT NULL,    
    num_legs               TINYINT     NOT NULL,
    total_distance_mi      FLOAT       NOT NULL,
    est_travel_min         FLOAT       NOT NULL,
    est_delay_penalty_min  FLOAT       NOT NULL,
    astar_cost             FLOAT       NOT NULL,    
    heuristic_min          FLOAT       NOT NULL,    
    original_delay_min     FLOAT       NOT NULL,
    alt_arrival_delay_min  FLOAT       NOT NULL,
    time_saved_min         FLOAT       NOT NULL,
    is_beneficial          TINYINT(1)  NOT NULL,
    nodes_expanded         INT         NOT NULL,
    generated_at_utc       DATETIME    NOT NULL,
    UNIQUE KEY uq_disrupted_rank (disrupted_flight_sk, recommended_rank),
    CONSTRAINT fk_freb_flight  FOREIGN KEY (disrupted_flight_sk)  REFERENCES fact_flight_operations(flight_sk),
    CONSTRAINT fk_freb_date    FOREIGN KEY (date_sk)              REFERENCES dim_date(date_sk),
    CONSTRAINT fk_freb_origin  FOREIGN KEY (origin_airport_sk)    REFERENCES dim_airport(airport_sk),
    CONSTRAINT fk_freb_dest    FOREIGN KEY (dest_airport_sk)      REFERENCES dim_airport(airport_sk),
    CONSTRAINT fk_freb_airline FOREIGN KEY (disrupted_airline_sk) REFERENCES dim_airline(airline_sk)
) ENGINE=InnoDB;

CREATE TABLE rebooking_route_legs (
    rebooking_sk      BIGINT   NOT NULL,
    leg_no            TINYINT  NOT NULL,
    origin_airport_sk INT      NOT NULL,
    dest_airport_sk   INT      NOT NULL,
    airline_sk        SMALLINT NOT NULL,
    est_duration_min  FLOAT    NOT NULL,
    delay_penalty_min FLOAT    NOT NULL,
    distance_mi       FLOAT    NOT NULL,
    PRIMARY KEY (rebooking_sk, leg_no),
    CONSTRAINT fk_leg_rebooking FOREIGN KEY (rebooking_sk)      REFERENCES fact_rebooking_routes(rebooking_sk) ON DELETE CASCADE,
    CONSTRAINT fk_leg_origin    FOREIGN KEY (origin_airport_sk) REFERENCES dim_airport(airport_sk),
    CONSTRAINT fk_leg_dest      FOREIGN KEY (dest_airport_sk)   REFERENCES dim_airport(airport_sk),
    CONSTRAINT fk_leg_airline   FOREIGN KEY (airline_sk)        REFERENCES dim_airline(airline_sk)
) ENGINE=InnoDB;
