
USE airline_dwh;

SELECT
    COUNT(*)                                                                AS total_flights,
    ROUND(100.0 * AVG(CASE WHEN cancelled = 0 AND diverted = 0
                           THEN is_on_time END), 2)                         AS on_time_rate_pct,
    ROUND(AVG(CASE WHEN cancelled = 0 AND diverted = 0
                   THEN arr_delay_min END), 2)                              AS avg_arr_delay_min,
    ROUND(100.0 * AVG(cancelled), 2)                                        AS cancellation_rate_pct,
    ROUND(100.0 * SUM(weather_delay_min) /
          NULLIF(SUM(carrier_delay_min + weather_delay_min + nas_delay_min +
                     security_delay_min + late_aircraft_delay_min), 0), 2)  AS weather_delay_share_pct,
    (SELECT ROUND(AVG(time_saved_min), 1)
       FROM fact_rebooking_routes
      WHERE recommended_rank = 1 AND is_beneficial = 1)                     AS mean_time_saved_astar_min
FROM fact_flight_operations;

SELECT
    wz.climate_region,
    wz.coastal_flag,
    ap.iata_code,
    ap.airport_name,
    loc.city,
    loc.state,
    COUNT(*)                                       AS departures,
    ROUND(AVG(f.dep_delay_min), 2)                 AS avg_dep_delay_min,
    ROUND(100.0 * AVG(f.cancelled), 2)             AS cancel_rate_pct,
    ROUND(100.0 * AVG(f.is_weather_disrupted), 2)  AS severe_wx_flight_pct
FROM fact_flight_operations f
JOIN dim_airport      ap  ON ap.airport_sk      = f.origin_airport_sk
JOIN dim_location     loc ON loc.location_sk    = ap.location_sk
JOIN dim_weather_zone wz  ON wz.weather_zone_sk = ap.weather_zone_sk
GROUP BY wz.climate_region, wz.coastal_flag, ap.iata_code, ap.airport_name, loc.city, loc.state
ORDER BY avg_dep_delay_min DESC
LIMIT 15;

SELECT
    wx.severity_category,
    wx.wind_band,
    wx.visibility_band,
    COUNT(*)                       AS flights,
    ROUND(AVG(f.arr_delay_min), 2) AS avg_arr_delay_min,
    ROUND(100.0 * AVG(f.cancelled), 2) AS cancel_rate_pct
FROM fact_flight_operations f
JOIN dim_weather_condition wx ON wx.weather_condition_sk = f.origin_weather_condition_sk
GROUP BY wx.severity_category, wx.wind_band, wx.visibility_band
ORDER BY avg_arr_delay_min DESC;

-- 4. MySQL 8.0 Spatial R-Tree & Great-Circle Distance Query:
--    Find nearby alternate airports within 350 km of a disrupted hub (e.g. EWR)
SELECT
    hub.iata_code  AS disrupted_hub,
    alt.iata_code  AS nearby_alternate,
    alt.airport_name,
    ROUND(ST_Distance_Sphere(hub.geom_point, alt.geom_point) / 1000.0, 1) AS distance_km
FROM dim_airport hub
JOIN dim_airport alt
  ON alt.airport_sk <> hub.airport_sk
WHERE hub.iata_code = 'EWR'
  AND ST_Distance_Sphere(hub.geom_point, alt.geom_point) <= 350000
ORDER BY distance_km ASC;

-- 5. Customer Service A* Rebooking Table (Top Ranked Beneficial Itineraries)
SELECT
    f.flight_sk,
    d.full_date,
    al.airline_code       AS original_carrier,
    f.flight_number,
    ao.iata_code          AS origin,
    ad.iata_code          AS dest,
    r.disruption_type,
    r.recommended_rank,
    r.route_path,
    r.airline_path,
    r.num_legs,
    r.est_travel_min,
    r.astar_cost,
    r.original_delay_min,
    r.time_saved_min
FROM fact_rebooking_routes r
JOIN fact_flight_operations f ON f.flight_sk  = r.disrupted_flight_sk
JOIN dim_date               d ON d.date_sk    = r.date_sk
JOIN dim_airline           al ON al.airline_sk = r.disrupted_airline_sk
JOIN dim_airport           ao ON ao.airport_sk = r.origin_airport_sk
JOIN dim_airport           ad ON ad.airport_sk = r.dest_airport_sk
WHERE r.is_beneficial = 1
ORDER BY r.time_saved_min DESC, r.disrupted_flight_sk, r.recommended_rank
LIMIT 30;
