-- ============================================================================
-- MYSQL 8.0 INDEXING & SPATIAL R-TREE STRATEGY
--   1. Composite B-Tree indexes on the two fact tables (proposal specification)
--   2. Low-cardinality flag / severity indexes for MySQL index_merge
--      (MySQL InnoDB executes bitmap-style AND/OR unions via index_merge_intersection
--       and index_merge_union across low-cardinality flag indexes)
--   3. MySQL InnoDB SPATIAL INDEX (R-Tree with quadratic splitting) on
--      dim_airport(geom_point) for coordinate lookups & hotspot mapping
-- ============================================================================

USE airline_dwh;

-- 1. Composite B-Tree indexes (proposal specification)
CREATE INDEX idx_fact_ops_date_origin_dest
    ON fact_flight_operations (date_sk, origin_airport_sk, dest_airport_sk);

CREATE INDEX idx_fact_ops_airline_date
    ON fact_flight_operations (airline_sk, date_sk);

CREATE INDEX idx_fact_rebooking_disrupted_rank
    ON fact_rebooking_routes (disrupted_flight_sk, recommended_rank);

CREATE INDEX idx_fact_rebooking_origin_dest
    ON fact_rebooking_routes (origin_airport_sk, dest_airport_sk, recommended_rank);

-- 2. Low-cardinality cancellation / disruption / weather-severity indexes
--    (supports InnoDB index_merge intersection & fast star-join filtering)
CREATE INDEX idx_fact_ops_cancelled_flag
    ON fact_flight_operations (cancelled, date_sk);

CREATE INDEX idx_fact_ops_disrupted_flag
    ON fact_flight_operations (is_disrupted, is_weather_disrupted, origin_weather_condition_sk);

CREATE INDEX idx_dim_wx_severity
    ON dim_weather_condition (severity_category, extreme_weather_flag);

-- 3. MySQL 8.0 InnoDB R-Tree SPATIAL INDEX on dim_airport(geom_point)
CREATE SPATIAL INDEX idx_dim_airport_geom_rtree
    ON dim_airport (geom_point);

ANALYZE TABLE
    dim_date,
    dim_airline,
    dim_location,
    dim_weather_zone,
    dim_airport,
    dim_weather_condition,
    fact_flight_operations,
    fact_delay_predictions,
    fact_rebooking_routes,
    rebooking_route_legs;
