# Exploratory Data Analysis Summary

## Headline Warehouse & Power BI KPIs

| KPI | Value |
|---|---|
| Total Staged Flights | 119,976 |
| On-Time Arrival Rate (<15 min) | 80.42% |
| Average Arrival Delay (operated) | 4.19 min |
| Cancellation Rate | 0.85% |
| Weather Delay Share (direct NOAA/BTS) | 8.32% |
| Mean Time Saved via A* Rebooking (beneficial rank-1) | 212.2 min |

## Delays by Airline

| airline_code | airline_name | flights | on_time_rate | cancel_rate | arr_delay | weather_delay |
|---|---|---|---|---|---|---|
| NK | Spirit Airlines | 8647 | 0.77 | 0.01 | 5.71 | 0.75 |
| F9 | Frontier Airlines | 8308 | 0.77 | 0.01 | 5.46 | 0.80 |
| B6 | JetBlue Airways | 8872 | 0.77 | 0.01 | 5.22 | 0.73 |
| AA | American Airlines | 20086 | 0.80 | 0.01 | 4.39 | 0.78 |
| UA | United Airlines | 15189 | 0.80 | 0.01 | 4.22 | 0.75 |
| WN | Southwest Airlines | 23255 | 0.80 | 0.01 | 3.85 | 0.69 |
| DL | Delta Air Lines | 26873 | 0.81 | 0.01 | 3.46 | 0.78 |
| AS | Alaska Airlines | 7909 | 0.81 | 0.01 | 3.20 | 0.73 |
| HA | Hawaiian Airlines | 837 | 0.83 | 0.01 | 2.72 | 0.71 |

## Top 10 Delay Hotspot Airports

| origin | airport_name | city | state | departures | avg_dep_delay | cancel_rate | wx_disrupted |
|---|---|---|---|---|---|---|---|
| ANC | Ted Stevens Anchorage International Airport | Anchorage | AK | 292 | 9.93 | 0.01 | 0.03 |
| LGA | LaGuardia Airport | New York | NY | 966 | 9.46 | 0.01 | 0.03 |
| SAN | San Diego International Airport | San Diego | CA | 1559 | 8.82 | 0.01 | 0.03 |
| IAH | George Bush Intercontinental Airport | Houston | TX | 4074 | 8.77 | 0.01 | 0.03 |
| SFO | San Francisco International Airport | San Francisco | CA | 4575 | 8.75 | 0.01 | 0.03 |
| DFW | Dallas/Fort Worth International Airport | Dallas-Fort Worth | TX | 5403 | 8.71 | 0.01 | 0.03 |
| MIA | Miami International Airport | Miami | FL | 3899 | 8.70 | 0.01 | 0.03 |
| PHL | Philadelphia International Airport | Philadelphia | PA | 3247 | 8.70 | 0.01 | 0.02 |
| TPA | Tampa International Airport | Tampa | FL | 1255 | 8.57 | 0.01 | 0.03 |
| DEN | Denver International Airport | Denver | CO | 6444 | 8.48 | 0.01 | 0.03 |

## Monthly Seasonality

| month | flights | cancel_rate | on_time_rate | avg_arr_delay | wx_delay |
|---|---|---|---|---|---|
| 1 | 10230 | 0.01 | 0.79 | 4.85 | 0.71 |
| 2 | 9225 | 0.01 | 0.79 | 4.28 | 0.80 |
| 3 | 10146 | 0.01 | 0.82 | 2.80 | 0.55 |
| 4 | 9769 | 0.01 | 0.82 | 3.09 | 0.59 |
| 5 | 10251 | 0.01 | 0.81 | 3.48 | 0.79 |
| 6 | 9769 | 0.01 | 0.77 | 5.79 | 0.86 |
| 7 | 10176 | 0.01 | 0.77 | 5.46 | 0.98 |
| 8 | 10235 | 0.01 | 0.77 | 5.50 | 0.90 |
| 9 | 10018 | 0.01 | 0.81 | 3.46 | 0.79 |
| 10 | 10160 | 0.01 | 0.82 | 2.76 | 0.49 |
| 11 | 9814 | 0.01 | 0.82 | 3.33 | 0.75 |
| 12 | 10183 | 0.01 | 0.77 | 5.52 | 0.82 |

## Weather Severity vs Flight Performance

| origin_wx_severity_category | flights | cancel_rate | on_time_rate | avg_dep_delay | avg_arr_delay | avg_wx_delay |
|---|---|---|---|---|---|---|
| Clear | 115287 | 0.01 | 0.80 | 7.38 | 3.36 | 0.39 |
| Moderate | 2915 | 0.01 | 0.67 | 20.84 | 16.46 | 5.30 |
| Severe | 968 | 0.03 | 0.57 | 33.26 | 28.88 | 11.34 |
| Extreme | 806 | 0.16 | 0.42 | 63.20 | 58.89 | 28.44 |