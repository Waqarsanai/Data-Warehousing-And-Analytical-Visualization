# Power BI Desktop — Step-by-Step Import, Table-by-Table DAX Measures & Visual Setup

This guide tells you **exactly which tables to import**, **how to connect them in Model View**, **which specific table to right-click when creating each DAX measure**, and **which fields/measures go into each visual**.

---

## 1. Exactly What to Import into Power BI

You can import from **either** your live **MySQL 8.0 database (`airline_dwh`)** **or** the CSV folder `data/marts/csv/`.

### Option A — Import from MySQL 8.0 (`localhost:3306`, Database: `airline_dwh`)
1. In Power BI Desktop, click **Home → Get Data → More… → Database → MySQL database → Connect**.
2. Set **Server**: `localhost:3306` and **Database**: `airline_dwh`.
3. In the Navigator window, **check ONLY the 10 Data Warehouse (Snowflake Mart) tables below** and **DO NOT check the 3 staging tables** (`stg_airports`, `stg_flights`, `stg_weather`):

| Import? | Table Name (MySQL / CSV) | Schema Role | Row Count | Why Import It? |
| :---: | :--- | :--- | ---: | :--- |
| ✅ **YES** | `dim_date` | Conformed Dimension | 365 | Date, Month, Season, Weekend/Holiday slicers |
| ✅ **YES** | `dim_airline` | Conformed Dimension | 9 | Airline name & carrier code slicers and charts |
| ✅ **YES** | `dim_airport` | Snowflake Dimension | 36 | IATA code, airport name, latitude & longitude for map |
| ✅ **YES** | `dim_location` | Snowflake Outrigger | 34 | City, State, Country, IANA Timezone of each airport |
| ✅ **YES** | `dim_weather_zone` | Snowflake Outrigger | 15 | NOAA Climate Region & Coastal Flag of each airport |
| ✅ **YES** | `dim_weather_condition` | Conformed Dimension | 60 | Weather Severity (`Clear`, `Moderate`, `Severe`, `Extreme`) & bands |
| ✅ **YES** | `fact_flight_operations` | **Operations Mart Fact** | 119,976 | Core flight delays, cancellations, causes & weather scores |
| ✅ **YES** | `fact_delay_predictions` | Operations Mart Fact Ext. | 30,157 | ML predicted delay probabilities & risk bands |
| ✅ **YES** | `fact_rebooking_routes` | **Rebooking Mart Fact** | 9,000 | Ranked A* alternate itineraries & time saved write-back |
| ✅ **YES** | `rebooking_route_legs` | Rebooking Mart Bridge | 15,596 | Leg-by-leg breakdown of each A* rebooking option |
| ❌ **NO** | `stg_airports` | Raw Staging | — | Skip in Power BI (already cleaned in `dim_airport`) |
| ❌ **NO** | `stg_weather` | Raw Staging | — | Skip in Power BI (already joined in `fact_flight_operations`) |
| ❌ **NO** | `stg_flights` | Raw Staging | — | Skip in Power BI (already loaded in `fact_flight_operations`) |

> **Important if importing from MySQL**: MySQL stores boolean flags (`cancelled`, `diverted`, `is_on_time`, `is_disrupted`, `is_weather_disrupted`, `is_beneficial`, `coastal_flag`, `is_weekend`, `is_us_holiday`, `extreme_weather_flag`) as `TINYINT(1)` (`0` or `1`), and `dim_airport.geom_point` is a binary spatial column.
> Before clicking **Load**, click **Transform Data** (Power Query):
> * In `dim_airport`, right-click the `geom_point` column → **Remove** (Power BI maps use `latitude` and `longitude`).
> * *(Optional)* You do **not** need to convert `0/1` to `True/False` — every DAX measure in **Section 4** below is written to work automatically with **both** MySQL (`0/1`) and CSV (`TRUE/FALSE`)!

### Option B — Import from CSV Files (`data/marts/csv/`)
Click **Home → Get Data → Text/CSV** and import the 10 `.csv` files inside `Airline_Delay_Rebooking_DWH/data/marts/csv/`:
1. `dim_date.csv`
2. `dim_airline.csv`
3. `dim_location.csv`
4. `dim_weather_zone.csv`
5. `dim_airport.csv`
6. `dim_weather_condition.csv`
7. `fact_flight_operations.csv`
8. `fact_delay_predictions.csv`
9. `fact_rebooking_routes.csv`
10. `rebooking_route_legs.csv`

---

## 2. Model View — Exact Relationships to Create

Go to **Model View** (left sidebar) and verify/drag these **10 relationships** (uncheck *"Autodetect new relationships"* first if Power BI created extra links):

| # | From Table (Many `*` / Detail) | From Column | To Table (One `1` / Lookup) | To Column | Cardinality | Cross-Filter | Active? |
| :-: | :--- | :--- | :--- | :--- | :---: | :---: | :---: |
| 1 | `dim_airport` | `location_sk` | `dim_location` | `location_sk` | Many-to-One (`*:1`) | Single | ✅ **Active** |
| 2 | `dim_airport` | `weather_zone_sk` | `dim_weather_zone` | `weather_zone_sk` | Many-to-One (`*:1`) | Single | ✅ **Active** |
| 3 | `fact_flight_operations` | `date_sk` | `dim_date` | `date_sk` | Many-to-One (`*:1`) | Single | ✅ **Active** |
| 4 | `fact_flight_operations` | `airline_sk` | `dim_airline` | `airline_sk` | Many-to-One (`*:1`) | Single | ✅ **Active** |
| 5 | `fact_flight_operations` | `origin_airport_sk` | `dim_airport` | `airport_sk` | Many-to-One (`*:1`) | Single | ✅ **Active** |
| 6 | `fact_flight_operations` | `dest_airport_sk` | `dim_airport` | `airport_sk` | Many-to-One (`*:1`) | Single | ⚪ **Inactive** |
| 7 | `fact_flight_operations` | `origin_weather_condition_sk` | `dim_weather_condition` | `weather_condition_sk` | Many-to-One (`*:1`) | Single | ✅ **Active** |
| 8 | `fact_delay_predictions` | `flight_sk` | `fact_flight_operations` | `flight_sk` | One-to-One (`1:1`) | Both | ✅ **Active** |
| 9 | `fact_rebooking_routes` | `disrupted_flight_sk` | `fact_flight_operations` | `flight_sk` | Many-to-One (`*:1`) | Single | ✅ **Active** |
| 10 | `rebooking_route_legs` | `rebooking_sk` | `fact_rebooking_routes` | `rebooking_sk` | Many-to-One (`*:1`) | Single | ✅ **Active** |

---

## 3. Quick Column Formatting (Before Writing Measures)

1. **Chronological Months**: In **Table View**, select `dim_date[month_name]` → **Column tools → Sort by column → `month`**.
2. **Chronological Days**: Select `dim_date[day_name]` → **Column tools → Sort by column → `day_of_week`**.
3. **Map Coordinates**:
   * Select `dim_airport[latitude]` → **Column tools → Data category → Latitude** (Summarization: *Don't summarize*).
   * Select `dim_airport[longitude]` → **Column tools → Data category → Longitude** (Summarization: *Don't summarize*).

---

## 4. Which Measures to Create and On Which Table

To create a measure: in the **Data pane** (right side), **right-click the exact table listed below → click `New measure`**, paste the DAX formula, and press **Enter**.

> All formulas use `INT ( ... ) = 1` / `INT ( ... ) = 0` so they work identically whether you imported from **MySQL (`0`/`1`)** or **CSV (`TRUE`/`FALSE`)**.

---

### A. Measures to Create on Table: `fact_flight_operations`
*(Right-click `fact_flight_operations` → **New measure** for each of these 12 measures)*

#### 1. `Total Flights` *(Format: Whole Number, `,` separator)*
```dax
Total Flights = COUNTROWS ( fact_flight_operations )
```

#### 2. `Operated Flights` *(Format: Whole Number, `,` separator)*
```dax
Operated Flights =
CALCULATE (
    COUNTROWS ( fact_flight_operations ),
    INT ( fact_flight_operations[cancelled] ) = 0,
    INT ( fact_flight_operations[diverted] ) = 0
)
```

#### 3. `On-Time Rate (%)` *(Proposal KPI #1 — Format: Percentage `0.00%`)*
```dax
On-Time Rate (%) =
DIVIDE (
    CALCULATE (
        [Operated Flights],
        INT ( fact_flight_operations[is_on_time] ) = 1
    ),
    [Operated Flights]
)
```

#### 4. `Avg Delay (mins)` *(Proposal KPI #2 — Format: Decimal `0.00`)*
```dax
Avg Delay (mins) =
CALCULATE (
    AVERAGE ( fact_flight_operations[arr_delay_min] ),
    INT ( fact_flight_operations[cancelled] ) = 0,
    INT ( fact_flight_operations[diverted] ) = 0
)
```

#### 5. `Avg Departure Delay (mins)` *(Format: Decimal `0.00`)*
```dax
Avg Departure Delay (mins) =
CALCULATE (
    AVERAGE ( fact_flight_operations[dep_delay_min] ),
    INT ( fact_flight_operations[cancelled] ) = 0
)
```

#### 6. `Cancellation Rate (%)` *(Proposal KPI #3 — Format: Percentage `0.00%`)*
```dax
Cancellation Rate (%) =
DIVIDE (
    CALCULATE (
        [Total Flights],
        INT ( fact_flight_operations[cancelled] ) = 1
    ),
    [Total Flights]
)
```

#### 7. `Carrier Delay (mins)` *(Format: Decimal `0.0`)*
```dax
Carrier Delay (mins) = SUM ( fact_flight_operations[carrier_delay_min] )
```

#### 8. `Weather Delay (mins)` *(Format: Decimal `0.0`)*
```dax
Weather Delay (mins) = SUM ( fact_flight_operations[weather_delay_min] )
```

#### 9. `NAS Delay (mins)` *(Format: Decimal `0.0`)*
```dax
NAS Delay (mins) = SUM ( fact_flight_operations[nas_delay_min] )
```

#### 10. `Security Delay (mins)` *(Format: Decimal `0.0`)*
```dax
Security Delay (mins) = SUM ( fact_flight_operations[security_delay_min] )
```

#### 11. `Late Aircraft Delay (mins)` *(Format: Decimal `0.0`)*
```dax
Late Aircraft Delay (mins) = SUM ( fact_flight_operations[late_aircraft_delay_min] )
```

#### 12. `Total Cause Delay Mins` *(Helper measure — Format: Whole Number)*
```dax
Total Cause Delay Mins =
[Carrier Delay (mins)]
    + [Weather Delay (mins)]
    + [NAS Delay (mins)]
    + [Security Delay (mins)]
    + [Late Aircraft Delay (mins)]
```

#### 13. `Weather Delay Share (%)` *(Proposal KPI #4 — Format: Percentage `0.00%`)*
```dax
Weather Delay Share (%) =
DIVIDE ( [Weather Delay (mins)], [Total Cause Delay Mins] )
```

#### 14. `Disrupted Flights` *(Format: Whole Number, `,` separator)*
```dax
Disrupted Flights =
CALCULATE (
    [Total Flights],
    INT ( fact_flight_operations[is_disrupted] ) = 1
)
```

---

### B. Measures to Create on Table: `fact_rebooking_routes`
*(Right-click `fact_rebooking_routes` → **New measure** for each of these 4 measures)*

#### 1. `Mean Time Saved via A* Rebooking (mins)` *(Proposal KPI #5 — Format: Decimal `0.0`)*
```dax
Mean Time Saved via A* Rebooking (mins) =
CALCULATE (
    AVERAGE ( fact_rebooking_routes[time_saved_min] ),
    fact_rebooking_routes[recommended_rank] = 1,
    INT ( fact_rebooking_routes[is_beneficial] ) = 1
)
```

#### 2. `Beneficial A* Rebookings` *(Format: Whole Number, `,` separator)*
```dax
Beneficial A* Rebookings =
CALCULATE (
    COUNTROWS ( fact_rebooking_routes ),
    fact_rebooking_routes[recommended_rank] = 1,
    INT ( fact_rebooking_routes[is_beneficial] ) = 1
)
```

#### 3. `A* Beneficial Share (%)` *(Format: Percentage `0.0%`)*
```dax
A* Beneficial Share (%) =
DIVIDE (
    [Beneficial A* Rebookings],
    CALCULATE (
        COUNTROWS ( fact_rebooking_routes ),
        fact_rebooking_routes[recommended_rank] = 1
    )
)
```

#### 4. `Avg A* Path Cost (mins)` *(Format: Decimal `0.0`)*
```dax
Avg A* Path Cost (mins) =
CALCULATE (
    AVERAGE ( fact_rebooking_routes[astar_cost] ),
    fact_rebooking_routes[recommended_rank] = 1
)
```

---

### C. Measure to Create on Table: `fact_delay_predictions`
*(Right-click `fact_delay_predictions` → **New measure**)*

#### 1. `Avg Predicted Delay Risk (%)` *(Format: Percentage `0.0%`)*
```dax
Avg Predicted Delay Risk (%) =
AVERAGE ( fact_delay_predictions[predicted_delay_prob] )
```

---

## 5. Summary Table — Every Measure & Its Home Table

| Measure Name | Create On Table | Expected Value (Full Dataset) | Used In |
| :--- | :--- | :---: | :--- |
| `Total Flights` | `fact_flight_operations` | `119,976` | Map bubble size, Scatter size, Tooltips |
| `Operated Flights` | `fact_flight_operations` | `118,734` | Helper for `On-Time Rate (%)` |
| `On-Time Rate (%)` | `fact_flight_operations` | `80.42%` | **Top KPI Card #1**, Tooltips |
| `Avg Delay (mins)` | `fact_flight_operations` | `4.19` | **Top KPI Card #2**, Heatmap, Scatter Y-axis |
| `Avg Departure Delay (mins)` | `fact_flight_operations` | `7.93` | Map color saturation, Hotspot ranking |
| `Cancellation Rate (%)` | `fact_flight_operations` | `0.85%` | **Top KPI Card #3**, Map tooltips |
| `Carrier Delay (mins)` | `fact_flight_operations` | `144,234` | Delay Cause Stacked Bar Chart |
| `Weather Delay (mins)` | `fact_flight_operations` | `45,519` | Delay Cause Stacked Bar Chart |
| `NAS Delay (mins)` | `fact_flight_operations` | `140,803` | Delay Cause Stacked Bar Chart |
| `Security Delay (mins)` | `fact_flight_operations` | `1,847` | Delay Cause Stacked Bar Chart |
| `Late Aircraft Delay (mins)` | `fact_flight_operations` | `214,689` | Delay Cause Stacked Bar Chart |
| `Total Cause Delay Mins` | `fact_flight_operations` | `547,092` | Helper for `Weather Delay Share (%)` |
| `Weather Delay Share (%)` | `fact_flight_operations` | `8.32%` | **Top KPI Card #4** |
| `Disrupted Flights` | `fact_flight_operations` | `6,362` | Operations Control summary |
| `Mean Time Saved via A* Rebooking (mins)` | `fact_rebooking_routes` | `212.2` | **Top KPI Card #5** |
| `Beneficial A* Rebookings` | `fact_rebooking_routes` | `1,537` | Customer Service Rebooking summary |
| `A* Beneficial Share (%)` | `fact_rebooking_routes` | `51.2%` | Customer Service Rebooking summary |
| `Avg A* Path Cost (mins)` | `fact_rebooking_routes` | `223.8` | Customer Service Rebooking table |
| `Avg Predicted Delay Risk (%)` | `fact_delay_predictions` | `19.7%` | Delay Risk analysis |

---

## 6. How to Build Each Dashboard Visual (Exact Fields)

### Top Row — 4 Global Slicers + 5 KPI Cards
* **4 Slicers** (Visual type: *Slicer*, Style: *Dropdown*):
  1. `dim_date[month_name]`
  2. `dim_airline[airline_name]`
  3. `dim_airport[iata_code]`
  4. `dim_weather_condition[severity_category]`
* **5 KPI Cards** (Visual type: *Card*):
  1. `fact_flight_operations[On-Time Rate (%)]`
  2. `fact_flight_operations[Avg Delay (mins)]`
  3. `fact_flight_operations[Cancellation Rate (%)]`
  4. `fact_flight_operations[Weather Delay Share (%)]`
  5. `fact_rebooking_routes[Mean Time Saved via A* Rebooking (mins)]`

### Visual 1 — Spatial Delay Hotspot Map *(Visual type: Map or Azure Map)*
* **Latitude**: `dim_airport[latitude]` *(Average / Don't summarize)*
* **Longitude**: `dim_airport[longitude]` *(Average / Don't summarize)*
* **Bubble size**: `fact_flight_operations[Total Flights]`
* **Color saturation** *(Format → Bubbles → Colors → Conditional `fx`)*: `fact_flight_operations[Avg Departure Delay (mins)]` (Gradient: Yellow → Orange → Red)
* **Tooltips**: `dim_airport[iata_code]`, `dim_airport[airport_name]`, `dim_location[city]`, `dim_weather_zone[climate_region]`, `fact_flight_operations[Cancellation Rate (%)]`

### Visual 2 — Delay Cause Stacked Bar Chart *(Visual type: Stacked bar chart)*
* **Y-axis**: `dim_airline[airline_name]`
* **X-axis** *(add all 5 measures from `fact_flight_operations`)*:
  1. `[Carrier Delay (mins)]`
  2. `[Weather Delay (mins)]`
  3. `[NAS Delay (mins)]`
  4. `[Security Delay (mins)]`
  5. `[Late Aircraft Delay (mins)]`

### Visual 3 — Monthly / Airline Heatmap *(Visual type: Matrix)*
* **Rows**: `dim_airline[airline_name]`
* **Columns**: `dim_date[month_name]`
* **Values**: `fact_flight_operations[Avg Delay (mins)]`
* **Formatting**: Right-click `[Avg Delay (mins)]` in the Values well → **Conditional formatting → Background color** (Low = Light Yellow, High = Dark Red).

### Visual 4 — Weather vs. Delay Scatter Plot *(Visual type: Scatter chart)*
* **Values (Details)**: `dim_airport[iata_code]`
* **X-axis**: `fact_flight_operations[origin_wind_kt]` *(set aggregation to **Average**)*
* **Y-axis**: `fact_flight_operations[Avg Delay (mins)]`
* **Legend**: `dim_weather_condition[severity_category]`
* **Size**: `fact_flight_operations[Total Flights]`

### Visual 5 — Customer Service A\* Rebooking Table *(Visual type: Table)*
* **Columns** (drag in this order from `fact_rebooking_routes`):
  1. `fact_rebooking_routes[disrupted_flight_sk]`
  2. `fact_rebooking_routes[disruption_type]`
  3. `fact_rebooking_routes[recommended_rank]`
  4. `fact_rebooking_routes[route_path]`
  5. `fact_rebooking_routes[airline_path]`
  6. `fact_rebooking_routes[num_legs]`
  7. `fact_rebooking_routes[est_travel_min]`
  8. `fact_rebooking_routes[astar_cost]`
  9. `fact_rebooking_routes[original_delay_min]`
  10. `fact_rebooking_routes[time_saved_min]`
* **Visual-level Filter** (Filters pane):
  * Drag `fact_rebooking_routes[is_beneficial]` into **Filters on this visual** → set to `1` (if imported from MySQL) or `True` (if imported from CSV).
  * Sort table descending by `time_saved_min`.
