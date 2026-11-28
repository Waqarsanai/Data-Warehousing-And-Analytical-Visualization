"""
Clone `powerbi/Power BI visuals.pbix` into `powerbi/Airline_Delay_Rebooking_Dashboard.pbix`
and build a complete 4-page executive Power BI Desktop dashboard styled to match
the project's dark obsidian & violet Web UI (`web/static/index.html` & `styles.css`).

Preserves the exact DataModel, SecurityBindings, DiagramLayout, Metadata, Settings,
and BaseTheme from the source PBIX while replacing the PBIR `Report/definition/`
with a polished, schema-valid 4-page dashboard + custom dark UI theme.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC_PBIX = ROOT / "Power BI visuals.pbix"
DST_PBIX = ROOT / "Airline_Delay_Rebooking_Dashboard.pbix"

SCHEMA_REPORT = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.3.0/schema.json"
SCHEMA_PAGES = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.1.0/schema.json"
SCHEMA_PAGE = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.1.0/schema.json"
SCHEMA_VISUAL = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.14.0/schema.json"

# Exact MySQL-imported entity names in Power BI visuals.pbix DataModel
T_OPS = "airline_dwh fact_flight_operations"
T_REBOOK = "airline_dwh fact_rebooking_routes"
T_PRED = "airline_dwh fact_delay_predictions"
T_AIRLINE = "airline_dwh dim_airline"
T_AIRPORT = "airline_dwh dim_airport"
T_DATE = "airline_dwh dim_date"
T_LOC = "airline_dwh dim_location"
T_WX = "airline_dwh dim_weather_condition"
T_ZONE = "airline_dwh dim_weather_zone"


def uid(seed: str) -> str:
    """Deterministic 20-char hex ID matching Power BI PBIR visual/page naming."""
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:20]


def lit(val: str) -> dict:
    return {"expr": {"Literal": {"Value": val}}}


def solid_color(hex_color: str) -> dict:
    return {"solid": {"color": lit(f"'{hex_color}'")}}


def col_field(entity: str, prop: str) -> dict:
    return {"Column": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def meas_field(entity: str, prop: str) -> dict:
    return {"Measure": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def agg_field(entity: str, prop: str, func: int) -> dict:
    """
    Power BI Aggregation Function codes:
      0 = Sum, 1 = Average, 2 = CountNotNull, 3 = Min, 4 = Max, 5 = CountDistinct
    """
    return {
        "Aggregation": {
            "Expression": col_field(entity, prop),
            "Function": func,
        }
    }


def proj_col(entity: str, prop: str, display: str | None = None, active: bool = False) -> dict:
    p = {
        "field": col_field(entity, prop),
        "queryRef": f"{entity}.{prop}",
        "nativeQueryRef": display or prop,
    }
    if display:
        p["displayName"] = display
    if active:
        p["active"] = True
    return p


def proj_meas(entity: str, prop: str, display: str | None = None) -> dict:
    p = {
        "field": meas_field(entity, prop),
        "queryRef": f"{entity}.{prop}",
        "nativeQueryRef": display or prop,
    }
    if display:
        p["displayName"] = display
    return p


def proj_agg(entity: str, prop: str, func: int, display: str) -> dict:
    fn_name = {0: "Sum", 1: "Avg", 2: "Count", 3: "Min", 4: "Max", 5: "Count"}[func]
    return {
        "field": agg_field(entity, prop, func),
        "queryRef": f"{fn_name}({entity}.{prop})",
        "nativeQueryRef": display,
        "displayName": display,
    }


def container_chrome(
    title: str | None = None,
    subtitle: str | None = None,
    bg: str | None = None,
    border_color: str | None = None,
    show_title: bool = True,
) -> dict:
    vco: dict = {}
    if title is not None:
        vco["title"] = [
            {
                "properties": {
                    "show": lit("true" if show_title else "false"),
                    "text": lit(f"'{title}'"),
                    "fontColor": solid_color("#FFFFFF"),
                    "fontSize": lit("12D"),
                    "fontFamily": lit("'Segoe UI Semibold'"),
                }
            }
        ]
    else:
        vco["title"] = [{"properties": {"show": lit("false")}}]

    if subtitle:
        vco["subTitle"] = [
            {
                "properties": {
                    "show": lit("true"),
                    "text": lit(f"'{subtitle}'"),
                    "fontColor": solid_color("#A69BBF"),
                    "fontSize": lit("9D"),
                    "fontFamily": lit("'Segoe UI'"),
                }
            }
        ]
    if bg:
        vco["background"] = [
            {
                "properties": {
                    "show": lit("true"),
                    "color": solid_color(bg),
                    "transparency": lit("0D"),
                }
            }
        ]
    if border_color:
        vco["border"] = [
            {
                "properties": {
                    "show": lit("true"),
                    "color": solid_color(border_color),
                    "radius": lit("10D"),
                }
            }
        ]
    return vco


def make_visual(
    vid: str,
    visual_type: str,
    x: float,
    y: float,
    w: float,
    h: float,
    z: int,
    query_state: dict | None = None,
    objects: dict | None = None,
    vco: dict | None = None,
    sort_def: dict | None = None,
    filter_cfg: dict | None = None,
) -> dict:
    vis: dict = {"visualType": visual_type}
    if query_state is not None:
        vis["query"] = {"queryState": query_state}
        if sort_def:
            vis["query"]["sortDefinition"] = sort_def
    if objects:
        vis["objects"] = objects
    if vco:
        vis["visualContainerObjects"] = vco
    if visual_type != "textbox":
        vis["drillFilterOtherVisuals"] = True

    doc: dict = {
        "$schema": SCHEMA_VISUAL,
        "name": vid,
        "position": {"x": x, "y": y, "z": z, "height": h, "width": w, "tabOrder": z},
        "visual": vis,
    }
    if filter_cfg:
        doc["filterConfig"] = filter_cfg
    return doc


def make_header_banner(page_key: str, title: str, subtitle: str, badge: str) -> dict:
    """Header banner using a PBIR-native shape visual with container title & subtitle."""
    vco = {
        "title": [
            {
                "properties": {
                    "show": lit("true"),
                    "text": lit(f"'{badge}  |  {title}'"),
                    "fontColor": solid_color("#FFFFFF"),
                    "fontSize": lit("16D"),
                    "fontFamily": lit("'Segoe UI Semibold'"),
                }
            }
        ],
        "subTitle": [
            {
                "properties": {
                    "show": lit("true"),
                    "text": lit(f"'{subtitle}'"),
                    "fontColor": solid_color("#C4B5FD"),
                    "fontSize": lit("10D"),
                    "fontFamily": lit("'Segoe UI'"),
                }
            }
        ],
        "background": [
            {
                "properties": {
                    "show": lit("true"),
                    "color": solid_color("#130926"),
                    "transparency": lit("0D"),
                }
            }
        ],
        "border": [
            {
                "properties": {
                    "show": lit("true"),
                    "color": solid_color("#6D28D9"),
                    "radius": lit("10D"),
                }
            }
        ],
    }
    return make_visual(
        vid=uid(f"{page_key}_header"),
        visual_type="shape",
        x=20,
        y=16,
        w=1880,
        h=74,
        z=0,
        objects={
            "shape": [{"properties": {"tileShape": lit("'rectangle'")}}],
            "fill": [{"properties": {"show": lit("false")}}],
            "outline": [{"properties": {"show": lit("false")}}],
        },
        vco=vco,
    )


def make_slicer(
    page_key: str,
    idx: int,
    entity: str,
    prop: str,
    label: str,
    x: float,
    y: float,
    w: float,
    h: float,
    z: int,
) -> dict:
    vid = uid(f"{page_key}_slicer_{idx}_{prop}")
    return make_visual(
        vid=vid,
        visual_type="slicer",
        x=x,
        y=y,
        w=w,
        h=h,
        z=z,
        query_state={"Values": {"projections": [proj_col(entity, prop, active=True)]}},
        objects={
            "data": [{"properties": {"mode": lit("'Dropdown'")}}],
            "header": [
                {
                    "properties": {
                        "show": lit("true"),
                        "text": lit(f"'{label}'"),
                        "fontColor": solid_color("#C4B5FD"),
                        "textSize": lit("10D"),
                    }
                }
            ],
            "items": [
                {
                    "properties": {
                        "fontColor": solid_color("#FFFFFF"),
                        "background": solid_color("#160C2B"),
                        "textSize": lit("11D"),
                    }
                }
            ],
            "general": [{"properties": {}}],
        },
        vco=container_chrome(bg="#0E081B", border_color="#2C1E4A", show_title=False),
        filter_cfg={
            "filters": [
                {
                    "name": uid(f"{vid}_flt"),
                    "field": col_field(entity, prop),
                    "type": "Categorical",
                }
            ]
        },
    )


def make_kpi_card(
    page_key: str,
    idx: int,
    projection: dict,
    label: str,
    accent: str,
    x: float,
    y: float,
    w: float,
    h: float,
    z: int,
) -> dict:
    return make_visual(
        vid=uid(f"{page_key}_kpi_{idx}_{label}"),
        visual_type="card",
        x=x,
        y=y,
        w=w,
        h=h,
        z=z,
        query_state={"Values": {"projections": [projection]}},
        objects={
            "labels": [
                {
                    "properties": {
                        "color": solid_color("#FFFFFF"),
                        "fontSize": lit("26D"),
                        "fontFamily": lit("'Segoe UI Semibold'"),
                    }
                }
            ],
            "categoryLabels": [
                {
                    "properties": {
                        "show": lit("true"),
                        "color": solid_color(accent),
                        "fontSize": lit("10D"),
                        "fontFamily": lit("'Segoe UI Semibold'"),
                    }
                }
            ],
        },
        vco=container_chrome(bg="#120924", border_color="#3B216E", show_title=False),
    )


def build_dark_ui_theme() -> dict:
    """Custom Power BI Theme matching the Web UI's dark obsidian & violet design system."""
    return {
        "name": "AirlineDarkUI",
        "dataColors": [
            "#A855F7",  # Carrier / Primary Violet
            "#F97316",  # Weather / Orange
            "#38BDF8",  # NAS / Sky Blue
            "#10B981",  # Security / Emerald
            "#EC4899",  # Late Aircraft / Magenta
            "#F59E0B",  # Amber
            "#6366F1",  # Indigo
            "#14B8A6",  # Teal
            "#C084FC",  # Soft Purple
            "#FB7185",  # Coral
            "#34D399",  # Mint
            "#60A5FA",  # Azure
        ],
        "background": "#0E081B",
        "foreground": "#F8F7FC",
        "foregroundNeutralSecondary": "#B8AFCC",
        "backgroundLight": "#160C2B",
        "backgroundNeutral": "#1E1138",
        "tableAccent": "#9855FF",
        "good": "#34D399",
        "neutral": "#F59E0B",
        "bad": "#F87171",
        "maximum": "#EC4899",
        "center": "#9855FF",
        "minimum": "#1E1138",
        "null": "#4B3B6B",
        "hyperlink": "#C084FC",
        "visitedHyperlink": "#A855F7",
        "textClasses": {
            "callout": {"fontFace": "Segoe UI Semibold", "color": "#FFFFFF", "fontSize": 26},
            "title": {"fontFace": "Segoe UI Semibold", "color": "#FFFFFF", "fontSize": 12},
            "header": {"fontFace": "Segoe UI Semibold", "color": "#E9D5FF", "fontSize": 10},
            "label": {"fontFace": "Segoe UI", "color": "#C4B5FD", "fontSize": 10},
        },
        "visualStyles": {
            "*": {
                "*": {
                    "background": [{"show": True, "color": {"solid": {"color": "#0E081B"}}, "transparency": 0}],
                    "border": [{"show": True, "color": {"solid": {"color": "#2C1E4A"}}, "radius": 10}],
                    "dropShadow": [{"show": False}],
                    "title": [
                        {
                            "show": True,
                            "fontColor": {"solid": {"color": "#FFFFFF"}},
                            "fontFamily": "Segoe UI Semibold",
                            "fontSize": 12,
                        }
                    ],
                    "visualHeader": [
                        {
                            "background": {"solid": {"color": "#160C2B"}},
                            "border": {"solid": {"color": "#2C1E4A"}},
                            "foreground": {"solid": {"color": "#C4B5FD"}},
                        }
                    ],
                    "legend": [
                        {
                            "labelColor": {"solid": {"color": "#D6CEE8"}},
                            "fontSize": 9,
                        }
                    ],
                    "categoryAxis": [
                        {
                            "labelColor": {"solid": {"color": "#C4B5FD"}},
                            "titleColor": {"solid": {"color": "#A69BBF"}},
                            "gridlineColor": {"solid": {"color": "#24173D"}},
                        }
                    ],
                    "valueAxis": [
                        {
                            "labelColor": {"solid": {"color": "#C4B5FD"}},
                            "titleColor": {"solid": {"color": "#A69BBF"}},
                            "gridlineColor": {"solid": {"color": "#24173D"}},
                        }
                    ],
                    "outspacePane": [
                        {
                            "backgroundColor": {"solid": {"color": "#08040F"}},
                            "foregroundColor": {"solid": {"color": "#E9D5FF"}},
                        }
                    ],
                    "filterCard": [
                        {
                            "$id": "Applied",
                            "backgroundColor": {"solid": {"color": "#1E1138"}},
                            "foregroundColor": {"solid": {"color": "#FFFFFF"}},
                        },
                        {
                            "$id": "Available",
                            "backgroundColor": {"solid": {"color": "#0E081B"}},
                            "foregroundColor": {"solid": {"color": "#C4B5FD"}},
                        },
                    ],
                }
            },
            "page": {
                "*": {
                    "background": [{"color": {"solid": {"color": "#05020A"}}, "transparency": 0}],
                    "outspace": [{"color": {"solid": {"color": "#020103"}}, "transparency": 0}],
                }
            },
            "slicer": {
                "*": {
                    "items": [
                        {
                            "fontColor": {"solid": {"color": "#FFFFFF"}},
                            "background": {"solid": {"color": "#160C2B"}},
                        }
                    ],
                    "header": [{"fontColor": {"solid": {"color": "#C4B5FD"}}}],
                }
            },
            "tableEx": {
                "*": {
                    "grid": [
                        {
                            "gridVertical": False,
                            "gridHorizontal": True,
                            "gridHorizontalColor": {"solid": {"color": "#24173D"}},
                            "outlineColor": {"solid": {"color": "#6D28D9"}},
                            "textSize": 9,
                        }
                    ],
                    "columnHeaders": [
                        {
                            "fontColor": {"solid": {"color": "#E9D5FF"}},
                            "backColor": {"solid": {"color": "#1C1035"}},
                            "bold": True,
                        }
                    ],
                    "values": [
                        {
                            "fontColorPrimary": {"solid": {"color": "#F3F0FA"}},
                            "backColorPrimary": {"solid": {"color": "#0E081B"}},
                            "fontColorSecondary": {"solid": {"color": "#E2DCF0"}},
                            "backColorSecondary": {"solid": {"color": "#140B26"}},
                        }
                    ],
                    "total": [
                        {
                            "fontColor": {"solid": {"color": "#FFFFFF"}},
                            "backColor": {"solid": {"color": "#1C1035"}},
                            "bold": True,
                        }
                    ],
                }
            },
            "pivotTable": {
                "*": {
                    "grid": [
                        {
                            "gridVertical": True,
                            "gridHorizontal": True,
                            "gridVerticalColor": {"solid": {"color": "#24173D"}},
                            "gridHorizontalColor": {"solid": {"color": "#24173D"}},
                            "outlineColor": {"solid": {"color": "#6D28D9"}},
                            "textSize": 9,
                        }
                    ],
                    "columnHeaders": [
                        {
                            "fontColor": {"solid": {"color": "#E9D5FF"}},
                            "backColor": {"solid": {"color": "#1C1035"}},
                            "bold": True,
                        }
                    ],
                    "rowHeaders": [
                        {
                            "fontColor": {"solid": {"color": "#F3F0FA"}},
                            "backColor": {"solid": {"color": "#140B26"}},
                            "bold": True,
                        }
                    ],
                    "values": [
                        {
                            "fontColorPrimary": {"solid": {"color": "#FFFFFF"}},
                            "backColorPrimary": {"solid": {"color": "#0E081B"}},
                            "fontColorSecondary": {"solid": {"color": "#E2DCF0"}},
                            "backColorSecondary": {"solid": {"color": "#140B26"}},
                        }
                    ],
                    "subTotals": [
                        {
                            "fontColor": {"solid": {"color": "#FFFFFF"}},
                            "backColor": {"solid": {"color": "#1C1035"}},
                        }
                    ],
                }
            },
        },
    }


def build_page_1() -> tuple[dict, list[dict]]:
    """Page 1: Site Overview & Hotspots (mirrors Web UI Canvas 1)."""
    pk = "page1_overview"
    page_id = uid(pk)
    page_json = {
        "$schema": SCHEMA_PAGE,
        "name": page_id,
        "displayName": "Site Overview & Hotspots",
        "displayOption": "FitToPage",
        "height": 1080,
        "width": 1920,
    }
    visuals = []
    z = 0
    visuals.append(
        make_header_banner(
            pk,
            "Airline Delay Prediction & A* Rebooking Warehouse",
            "Canvas 01 · Site Overview & Spatial Delay Hotspots  |  MySQL 8.0 Snowflake Mart (119,976 Flights · 31 US Hubs · 9 Carriers)",
            "OVERVIEW",
        )
    )
    z += 1

    # 4 Global Slicers (y=102, h=74, 4 x 458px, gap 16px)
    slicers = [
        (T_DATE, "month_name", "Month (Dim_Date)"),
        (T_AIRLINE, "airline_name", "Airline (Dim_Airline)"),
        (T_AIRPORT, "iata_code", "Origin Hub (Dim_Airport)"),
        (T_WX, "severity_category", "NOAA Weather (Dim_Weather)"),
    ]
    for i, (ent, prop, lbl) in enumerate(slicers):
        visuals.append(make_slicer(pk, i, ent, prop, lbl, 20 + i * 474, 102, 458, 74, z))
        z += 1

    # 6 Headline KPI Cards (y=190, h=114, 6 x 300px, gap 16px)
    kpis = [
        (proj_meas(T_OPS, "Total Flights", "Total Flights"), "Total Flights", "#C084FC"),
        (proj_agg(T_OPS, "is_on_time", 1, "On-Time Rate"), "On-Time Rate (Ratio)", "#34D399"),
        (proj_meas(T_OPS, "Avg Delay (mins)", "Avg Arrival Delay (m)"), "Avg Arrival Delay (m)", "#38BDF8"),
        (proj_meas(T_OPS, "Cancellation Rate (%)", "Cancellation Rate"), "Cancellation Rate", "#F87171"),
        (proj_meas(T_OPS, "Weather Delay Share (%)", "Weather Delay Share"), "Weather Delay Share", "#F97316"),
        (proj_meas(T_REBOOK, "Mean Time Saved via A* Rebooking (mins)", "Mean A* Saved (m)"), "Mean A* Time Saved (m)", "#34D399"),
    ]
    for i, (proj, lbl, acc) in enumerate(kpis):
        visuals.append(make_kpi_card(pk, i, proj, lbl, acc, 20 + i * 316, 190, 300, 114, z))
        z += 1

    # Row 1 Left: Spatial Delay Hotspot Map (x=20, y=318, w=932, h=370)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_hotspot_map"),
            visual_type="map",
            x=20,
            y=318,
            w=932,
            h=370,
            z=z,
            query_state={
                "Y": {"projections": [proj_col(T_AIRPORT, "latitude")]},
                "X": {"projections": [proj_col(T_AIRPORT, "longitude")]},
                "Size": {"projections": [proj_meas(T_OPS, "Total Flights")]},
                "Series": {"projections": [proj_col(T_ZONE, "climate_region", "Climate Region")]},
                "Tooltips": {
                    "projections": [
                        proj_col(T_AIRPORT, "iata_code", "IATA"),
                        proj_col(T_AIRPORT, "airport_name", "Airport"),
                        proj_col(T_LOC, "city", "City"),
                        proj_meas(T_OPS, "Avg Delay (mins)", "Avg Delay (m)"),
                        proj_meas(T_OPS, "Cancellation Rate (%)", "Cancel Rate"),
                    ]
                },
            },
            objects={
                "mapStyles": [{"properties": {"mapTheme": lit("'dark'")}}],
                "legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}],
            },
            vco=container_chrome(
                title="Spatial Delay Hotspot Map (Dim_Airport -> Dim_Weather_Zone)",
                subtitle="Bubble size = Total Flights · Color = NOAA Climate Region · Hover for Hub Delay & Cancel Rate",
            ),
        )
    )
    z += 1

    # Row 1 Right: Top Delay Causes by Operating Carrier (x=968, y=318, w=932, h=370)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_delay_causes"),
            visual_type="stackedBarChart",
            x=968,
            y=318,
            w=932,
            h=370,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_AIRLINE, "airline_name", "Carrier", active=True)]},
                "Y": {
                    "projections": [
                        proj_meas(T_OPS, "Carrier Delay (mins)", "Carrier"),
                        proj_meas(T_OPS, "Weather Delay (mins)", "Weather"),
                        proj_meas(T_OPS, "NAS Delay (mins)", "NAS"),
                        proj_meas(T_OPS, "Security Delay (mins)", "Security"),
                        proj_meas(T_OPS, "Late Aircraft Delay (mins)", "Late Aircraft"),
                    ]
                },
            },
            sort_def={
                "sort": [{"field": meas_field(T_OPS, "Late Aircraft Delay (mins)"), "direction": "Descending"}],
                "isDefaultSort": True,
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="Top Delay Causes by Operating Carrier (Total Mins)",
                subtitle="Split across the 5 US DOT delay causes: Carrier, Weather, NAS, Security & Late Aircraft",
            ),
        )
    )
    z += 1

    # Row 2 Left: Airline x Month Arrival Delay Matrix (x=20, y=702, w=932, h=360)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_heatmap_matrix"),
            visual_type="pivotTable",
            x=20,
            y=702,
            w=932,
            h=360,
            z=z,
            query_state={
                "Rows": {"projections": [proj_col(T_AIRLINE, "airline_name", "Carrier", active=True)]},
                "Columns": {"projections": [proj_col(T_DATE, "month_name", "Month", active=True)]},
                "Values": {"projections": [proj_meas(T_OPS, "Avg Delay (mins)", "Avg Delay (m)")]},
            },
            vco=container_chrome(
                title="Airline x Month Arrival Delay Matrix (mins)",
                subtitle="Seasonal bottleneck matrix across all 12 calendar months and operating carriers",
            ),
        )
    )
    z += 1

    # Row 2 Right: Origin Hub Spatial Delay Hotspot Table (x=968, y=702, w=932, h=360)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_hotspot_table"),
            visual_type="tableEx",
            x=968,
            y=702,
            w=932,
            h=360,
            z=z,
            query_state={
                "Values": {
                    "projections": [
                        proj_col(T_AIRPORT, "iata_code", "IATA"),
                        proj_col(T_AIRPORT, "airport_name", "Airport Name"),
                        proj_col(T_LOC, "city", "City"),
                        proj_col(T_LOC, "state", "State"),
                        proj_col(T_ZONE, "climate_region", "Climate Region"),
                        proj_meas(T_OPS, "Total Flights", "Departures"),
                        proj_agg(T_OPS, "dep_delay_min", 1, "Avg Dep Delay"),
                        proj_meas(T_OPS, "Avg Delay (mins)", "Avg Arr Delay"),
                        proj_meas(T_OPS, "Cancellation Rate (%)", "Cancel Rate"),
                    ]
                }
            },
            sort_def={
                "sort": [{"field": meas_field(T_OPS, "Avg Delay (mins)"), "direction": "Descending"}],
                "isDefaultSort": True,
            },
            vco=container_chrome(
                title="Origin Hub & Spatial Delay Hotspot Records",
                subtitle="Snowflake roll-up across fact_flight_operations -> dim_airport -> dim_location & dim_weather_zone",
            ),
        )
    )
    return page_json, visuals


def build_page_2() -> tuple[dict, list[dict]]:
    """Page 2: Weather & Delay ML (mirrors Web UI Canvas 1 Row 3 + Canvas 3)."""
    pk = "page2_weather_ml"
    page_id = uid(pk)
    page_json = {
        "$schema": SCHEMA_PAGE,
        "name": page_id,
        "displayName": "Weather & Delay ML",
        "displayOption": "FitToPage",
        "height": 1080,
        "width": 1920,
    }
    visuals = []
    z = 0
    visuals.append(
        make_header_banner(
            pk,
            "NOAA Weather Severity Impact & Pre-Departure Delay ML",
            "Canvas 02 · Silver Lakehouse UTC Weather Join & HistGradientBoosting Pre-Departure Risk Classifier (30,157 Scored Flights)",
            "WEATHER & ML",
        )
    )
    z += 1

    # 4 Slicers
    slicers = [
        (T_DATE, "month_name", "Month (Dim_Date)"),
        (T_AIRLINE, "airline_name", "Operating Carrier"),
        (T_WX, "severity_category", "NOAA Severity Band"),
        (T_PRED, "risk_band", "ML Delay Risk Band"),
    ]
    for i, (ent, prop, lbl) in enumerate(slicers):
        visuals.append(make_slicer(pk, i, ent, prop, lbl, 20 + i * 474, 102, 458, 74, z))
        z += 1

    # 5 KPI Cards (w=363, gap=16 -> 5*363 + 4*16 = 1879)
    kpis = [
        (proj_meas(T_OPS, "Weather Delay (mins)", "Weather Delay (m)"), "Total Weather Delay (m)", "#F97316"),
        (proj_meas(T_OPS, "Weather Delay Share (%)", "Weather Share"), "Weather Delay Share", "#F59E0B"),
        (proj_agg(T_OPS, "is_disrupted", 0, "Disrupted Flights"), "Disrupted Flights (>=60m / Cxl)", "#F87171"),
        (proj_agg(T_OPS, "origin_wind_kt", 1, "Avg Origin Wind (kt)"), "Avg Origin Wind (kt)", "#38BDF8"),
        (proj_agg(T_PRED, "predicted_delay_prob", 1, "Avg ML Delay Risk"), "Avg ML Delay Probability", "#A855F7"),
    ]
    for i, (proj, lbl, acc) in enumerate(kpis):
        visuals.append(make_kpi_card(pk, i, proj, lbl, acc, 20 + i * 379, 190, 363, 114, z))
        z += 1

    # Row 1 Left: NOAA Weather Severity Impact (x=20, y=318, w=660, h=366)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_wx_severity_col"),
            visual_type="clusteredColumnChart",
            x=20,
            y=318,
            w=660,
            h=366,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_WX, "severity_category", "Weather Severity", active=True)]},
                "Y": {
                    "projections": [
                        proj_meas(T_OPS, "Avg Delay (mins)", "Avg Arr Delay (m)"),
                        proj_agg(T_OPS, "dep_delay_min", 1, "Avg Dep Delay (m)"),
                    ]
                },
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="NOAA Weather Severity Impact on Delays",
                subtitle="Avg Arrival vs. Departure Delay across Clear, Moderate, Severe & Extreme bands",
            ),
        )
    )
    z += 1

    # Row 1 Right: Weather Wind vs. Delay Scatter Plot (x=696, y=318, w=1204, h=366)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_wx_scatter"),
            visual_type="scatterChart",
            x=696,
            y=318,
            w=1204,
            h=366,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_AIRPORT, "iata_code", "Hub IATA")]},
                "X": {"projections": [proj_agg(T_OPS, "origin_wind_kt", 1, "Avg Origin Wind (kt)")]},
                "Y": {"projections": [proj_meas(T_OPS, "Avg Delay (mins)", "Avg Arrival Delay (m)")]},
                "Series": {"projections": [proj_col(T_WX, "severity_category", "Severity")]},
                "Size": {"projections": [proj_meas(T_OPS, "Total Flights", "Flights")]},
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="Origin Wind Speed vs. Arrival Delay by Hub & Weather Severity",
                subtitle="Bubble size = Total Flights · X = Avg Wind (kt) · Y = Avg Arrival Delay (mins)",
            ),
        )
    )
    z += 1

    # Row 2 Left: ML Risk Band Donut (x=20, y=698, w=480, h=364)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_ml_risk_donut"),
            visual_type="donutChart",
            x=20,
            y=698,
            w=480,
            h=364,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_PRED, "risk_band", "Risk Band", active=True)]},
                "Y": {"projections": [proj_agg(T_PRED, "flight_sk", 2, "Scored Flights")]},
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Bottom'")}}]},
            vco=container_chrome(
                title="ML Pre-Departure Risk Band Split",
                subtitle="HistGradientBoosting Q4 test-set predictions",
            ),
        )
    )
    z += 1

    # Row 2 Center: 100% Delay Cause Mix by Carrier (x=516, y=698, w=684, h=364)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_cause_mix_100"),
            visual_type="hundredPercentStackedBarChart",
            x=516,
            y=698,
            w=684,
            h=364,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_AIRLINE, "airline_name", "Carrier", active=True)]},
                "Y": {
                    "projections": [
                        proj_meas(T_OPS, "Carrier Delay (mins)", "Carrier"),
                        proj_meas(T_OPS, "Weather Delay (mins)", "Weather"),
                        proj_meas(T_OPS, "NAS Delay (mins)", "NAS"),
                        proj_meas(T_OPS, "Security Delay (mins)", "Security"),
                        proj_meas(T_OPS, "Late Aircraft Delay (mins)", "Late Aircraft"),
                    ]
                },
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="Delay Cause Share (%) by Operating Carrier",
                subtitle="100% normalized proportion of US DOT delay minutes",
            ),
        )
    )
    z += 1

    # Row 2 Right: Monthly Volume vs Avg Delay Combo (x=1216, y=698, w=684, h=364)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_monthly_combo"),
            visual_type="lineClusteredColumnComboChart",
            x=1216,
            y=698,
            w=684,
            h=364,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_DATE, "month_name", "Month", active=True)]},
                "Y": {"projections": [proj_meas(T_OPS, "Total Flights", "Total Flights")]},
                "Y2": {"projections": [proj_meas(T_OPS, "Avg Delay (mins)", "Avg Delay (m)")]},
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="Monthly Flight Volume vs. Avg Arrival Delay",
                subtitle="Bars = Total Flights · Line = Avg Arrival Delay (mins)",
            ),
        )
    )
    return page_json, visuals


def build_page_3() -> tuple[dict, list[dict]]:
    """Page 3: A* Rebooking Engine (mirrors Web UI Canvas 2)."""
    pk = "page3_astar"
    page_id = uid(pk)
    page_json = {
        "$schema": SCHEMA_PAGE,
        "name": page_id,
        "displayName": "A* Rebooking Engine",
        "displayOption": "FitToPage",
        "height": 1080,
        "width": 1920,
    }
    visuals = []
    z = 0
    visuals.append(
        make_header_banner(
            pk,
            "Closed-Loop K-Best A* Passenger Rebooking Mart",
            "Canvas 03 · f(n) = g(n) + h(n) Admissible Haversine Route Optimization  |  fact_rebooking_routes (9,000 Ranked Itineraries)",
            "A* AI ENGINE",
        )
    )
    z += 1

    # 4 Slicers
    slicers = [
        (T_REBOOK, "disruption_type", "Disruption Type"),
        (T_REBOOK, "recommended_rank", "Recommended Rank (1-3)"),
        (T_REBOOK, "num_legs", "Number of Flight Legs"),
        (T_AIRLINE, "airline_name", "Disrupted Carrier"),
    ]
    for i, (ent, prop, lbl) in enumerate(slicers):
        visuals.append(make_slicer(pk, i, ent, prop, lbl, 20 + i * 474, 102, 458, 74, z))
        z += 1

    # 5 KPI Cards
    kpis = [
        (proj_meas(T_REBOOK, "Mean Time Saved via A* Rebooking (mins)", "Mean A* Saved (m)"), "Mean Time Saved (Rank #1)", "#34D399"),
        (proj_agg(T_REBOOK, "rebooking_sk", 2, "Total Itineraries"), "A* Rebooking Options", "#A855F7"),
        (proj_agg(T_REBOOK, "astar_cost", 1, "Avg A* Cost f(n)"), "Avg A* Path Cost f(n)", "#38BDF8"),
        (proj_agg(T_REBOOK, "est_travel_min", 1, "Avg Est. Travel (m)"), "Avg Est. Travel Time (m)", "#F59E0B"),
        (proj_agg(T_REBOOK, "original_delay_min", 1, "Avg Orig Delay (m)"), "Avg Original Delay (m)", "#F87171"),
    ]
    for i, (proj, lbl, acc) in enumerate(kpis):
        visuals.append(make_kpi_card(pk, i, proj, lbl, acc, 20 + i * 379, 190, 363, 114, z))
        z += 1

    # Row 1 Left: Avg Time Saved by Disruption Type & Rank (x=20, y=318, w=630, h=330)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_saved_by_rank"),
            visual_type="clusteredColumnChart",
            x=20,
            y=318,
            w=630,
            h=330,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_REBOOK, "disruption_type", "Disruption Type", active=True)]},
                "Series": {"projections": [proj_col(T_REBOOK, "recommended_rank", "Rank")]},
                "Y": {"projections": [proj_agg(T_REBOOK, "time_saved_min", 1, "Avg Time Saved (m)")]},
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="Avg Time Saved (mins) by Disruption Type & Rank",
                subtitle="Compares Rank #1, #2, and #3 A* alternate itineraries",
            ),
        )
    )
    z += 1

    # Row 1 Center: Itineraries by Number of Legs (x=666, y=318, w=530, h=330)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_legs_donut"),
            visual_type="donutChart",
            x=666,
            y=318,
            w=530,
            h=330,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_REBOOK, "num_legs", "Legs", active=True)]},
                "Y": {"projections": [proj_agg(T_REBOOK, "rebooking_sk", 2, "Itineraries")]},
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Bottom'")}}]},
            vco=container_chrome(
                title="A* Itineraries by Number of Flight Legs",
                subtitle="1-Leg Direct Alternate vs. 2-Leg & 3-Leg Multi-Hop",
            ),
        )
    )
    z += 1

    # Row 1 Right: A* Cost vs Est Travel vs Original Delay (x=1212, y=318, w=688, h=330)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_cost_compare"),
            visual_type="clusteredBarChart",
            x=1212,
            y=318,
            w=688,
            h=330,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_REBOOK, "disruption_type", "Disruption Type", active=True)]},
                "Y": {
                    "projections": [
                        proj_agg(T_REBOOK, "astar_cost", 1, "Avg A* Cost f(n)"),
                        proj_agg(T_REBOOK, "est_travel_min", 1, "Avg Est. Travel (m)"),
                        proj_agg(T_REBOOK, "original_delay_min", 1, "Avg Original Delay (m)"),
                    ]
                },
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="A* Cost f(n) vs. Travel Time & Original Delay",
                subtitle="Highlights net passenger recovery advantage for Delayed vs. Cancelled flights",
            ),
        )
    )
    z += 1

    # Row 2 Full Width: Customer Service A* Rebooking Mart Ledger (x=20, y=662, w=1880, h=400)
    beneficial_filter = {
        "filters": [
            {
                "name": uid(f"{pk}_flt_beneficial"),
                "field": col_field(T_REBOOK, "time_saved_min"),
                "type": "Advanced",
                "filter": {
                    "Version": 2,
                    "From": [{"Name": "f", "Entity": T_REBOOK, "Type": 0}],
                    "Where": [
                        {
                            "Condition": {
                                "Comparison": {
                                    "ComparisonKind": 1,
                                    "Left": {
                                        "Column": {
                                            "Expression": {"SourceRef": {"Source": "f"}},
                                            "Property": "time_saved_min",
                                        }
                                    },
                                    "Right": {"Literal": {"Value": "0D"}},
                                }
                            }
                        }
                    ],
                },
            }
        ]
    }
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_rebooking_ledger"),
            visual_type="tableEx",
            x=20,
            y=662,
            w=1880,
            h=400,
            z=z,
            query_state={
                "Values": {
                    "projections": [
                        proj_col(T_REBOOK, "disrupted_flight_sk", "Disrupted Flight SK"),
                        proj_col(T_REBOOK, "disruption_type", "Type"),
                        proj_col(T_REBOOK, "recommended_rank", "Rank"),
                        proj_col(T_REBOOK, "route_path", "A* Route Path"),
                        proj_col(T_REBOOK, "airline_path", "Airline Path"),
                        proj_col(T_REBOOK, "num_legs", "Legs"),
                        proj_col(T_REBOOK, "est_travel_min", "Est. Travel (m)"),
                        proj_col(T_REBOOK, "astar_cost", "A* Cost f(n)"),
                        proj_col(T_REBOOK, "original_delay_min", "Orig. Delay (m)"),
                        proj_col(T_REBOOK, "time_saved_min", "Time Saved (m)"),
                    ]
                }
            },
            sort_def={
                "sort": [{"field": col_field(T_REBOOK, "time_saved_min"), "direction": "Descending"}],
                "isDefaultSort": True,
            },
            filter_cfg=beneficial_filter,
            vco=container_chrome(
                title="Customer Service A* Rebooking Mart Ledger (Beneficial Routes · Time Saved > 0)",
                subtitle="Live fact_rebooking_routes itineraries sorted descending by Time Saved (mins)",
            ),
        )
    )
    return page_json, visuals


def build_page_4() -> tuple[dict, list[dict]]:
    """Page 4: Spatial & Climate Zones (mirrors Web UI Canvas 4 Snowflake Hierarchy)."""
    pk = "page4_spatial"
    page_id = uid(pk)
    page_json = {
        "$schema": SCHEMA_PAGE,
        "name": page_id,
        "displayName": "Spatial & Climate Zones",
        "displayOption": "FitToPage",
        "height": 1080,
        "width": 1920,
    }
    visuals = []
    z = 0
    visuals.append(
        make_header_banner(
            pk,
            "Snowflake Spatial Hierarchy & NOAA Climate Zones",
            "Canvas 04 · Dim_Airport -> Dim_Location (34 Cities/TZ) & Dim_Weather_Zone (15 Climate Regions) · Seasonal Bottleneck Audit",
            "SPATIAL HIERARCHY",
        )
    )
    z += 1

    # 4 Slicers
    slicers = [
        (T_ZONE, "climate_region", "NOAA Climate Region"),
        (T_LOC, "state", "State (Dim_Location)"),
        (T_DATE, "season", "Season (Dim_Date)"),
        (T_AIRLINE, "airline_name", "Operating Carrier"),
    ]
    for i, (ent, prop, lbl) in enumerate(slicers):
        visuals.append(make_slicer(pk, i, ent, prop, lbl, 20 + i * 474, 102, 458, 74, z))
        z += 1

    # 4 KPI Cards (w=458, gap=16)
    kpis = [
        (proj_agg(T_AIRPORT, "iata_code", 5, "Active US Hubs"), "Active US Airport Hubs", "#A855F7"),
        (proj_meas(T_OPS, "Total Flights", "Total Flights"), "Total Flights", "#38BDF8"),
        (proj_meas(T_OPS, "Avg Delay (mins)", "Avg Arrival Delay (m)"), "Avg Arrival Delay (m)", "#F97316"),
        (proj_agg(T_OPS, "distance_mi", 1, "Avg Route Distance (mi)"), "Avg Flight Distance (mi)", "#34D399"),
    ]
    for i, (proj, lbl, acc) in enumerate(kpis):
        visuals.append(make_kpi_card(pk, i, proj, lbl, acc, 20 + i * 474, 190, 458, 114, z))
        z += 1

    # Row 1 Left: Avg Delay by NOAA Climate Region (x=20, y=318, w=932, h=350)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_climate_bar"),
            visual_type="clusteredBarChart",
            x=20,
            y=318,
            w=932,
            h=350,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_ZONE, "climate_region", "Climate Region", active=True)]},
                "Y": {
                    "projections": [
                        proj_meas(T_OPS, "Avg Delay (mins)", "Avg Arr Delay (m)"),
                        proj_agg(T_OPS, "dep_delay_min", 1, "Avg Dep Delay (m)"),
                    ]
                },
            },
            sort_def={
                "sort": [{"field": meas_field(T_OPS, "Avg Delay (mins)"), "direction": "Descending"}],
                "isDefaultSort": True,
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="Avg Delay (mins) by NOAA Climate Region",
                subtitle="Snowflake outrigger roll-up via dim_airport -> dim_weather_zone",
            ),
        )
    )
    z += 1

    # Row 1 Right: Seasonal Operations Combo (x=968, y=318, w=932, h=350)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_season_combo"),
            visual_type="lineClusteredColumnComboChart",
            x=968,
            y=318,
            w=932,
            h=350,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_DATE, "season", "Season", active=True)]},
                "Y": {"projections": [proj_meas(T_OPS, "Total Flights", "Total Flights")]},
                "Y2": {"projections": [proj_meas(T_OPS, "Avg Delay (mins)", "Avg Delay (m)")]},
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Top'")}}]},
            vco=container_chrome(
                title="Seasonal Flight Volume & Delay Performance",
                subtitle="Compares Winter, Spring, Summer & Fall traffic and arrival delays",
            ),
        )
    )
    z += 1

    # Row 2 Left: Coastal vs Inland Hub Flights Donut (x=20, y=682, w=480, h=380)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_coastal_donut"),
            visual_type="donutChart",
            x=20,
            y=682,
            w=480,
            h=380,
            z=z,
            query_state={
                "Category": {"projections": [proj_col(T_ZONE, "coastal_flag", "Coastal Flag", active=True)]},
                "Y": {"projections": [proj_meas(T_OPS, "Total Flights", "Total Flights")]},
            },
            objects={"legend": [{"properties": {"show": lit("true"), "position": lit("'Bottom'")}}]},
            vco=container_chrome(
                title="Coastal vs. Inland Hub Volume",
                subtitle="1 = Coastal Hub · 0 = Inland Hub",
            ),
        )
    )
    z += 1

    # Row 2 Right: Complete Snowflake Airport Directory (x=516, y=682, w=1384, h=380)
    visuals.append(
        make_visual(
            vid=uid(f"{pk}_airport_dir"),
            visual_type="tableEx",
            x=516,
            y=682,
            w=1384,
            h=380,
            z=z,
            query_state={
                "Values": {
                    "projections": [
                        proj_col(T_AIRPORT, "iata_code", "IATA"),
                        proj_col(T_AIRPORT, "airport_name", "Airport Name"),
                        proj_col(T_LOC, "city", "City"),
                        proj_col(T_LOC, "state", "State"),
                        proj_col(T_LOC, "iana_timezone", "Timezone"),
                        proj_col(T_ZONE, "climate_region", "Climate Region"),
                        proj_meas(T_OPS, "Total Flights", "Flights"),
                        proj_meas(T_OPS, "Avg Delay (mins)", "Avg Delay (m)"),
                        proj_meas(T_OPS, "Cancellation Rate (%)", "Cancel Rate"),
                    ]
                }
            },
            sort_def={
                "sort": [{"field": meas_field(T_OPS, "Total Flights"), "direction": "Descending"}],
                "isDefaultSort": True,
            },
            vco=container_chrome(
                title="Snowflake Airport, Location & Climate Zone Directory",
                subtitle="Full attribute join across dim_airport, dim_location & dim_weather_zone",
            ),
        )
    )
    return page_json, visuals


def build_pbix() -> None:
    if not SRC_PBIX.exists():
        raise FileNotFoundError(f"Source PBIX not found: {SRC_PBIX}")

    # Step 1: Clone source PBIX
    shutil.copy2(SRC_PBIX, DST_PBIX)
    print(f"Cloned {SRC_PBIX.name} -> {DST_PBIX.name}")

    # Step 2: Prepare new PBIR pages + dark UI theme
    pages_spec = [build_page_1(), build_page_2(), build_page_3(), build_page_4()]
    page_order = [p["name"] for p, _ in pages_spec]
    theme_json = build_dark_ui_theme()

    new_report_json = {
        "$schema": SCHEMA_REPORT,
        "themeCollection": {
            "baseTheme": {
                "name": "Fluent2-CY26SU10",
                "reportVersionAtImport": {"visual": "2.14.0", "report": "3.4.0", "page": "2.3.1"},
                "type": "SharedResources",
            },
            "customTheme": {
                "name": "AirlineDarkUI.json",
                "reportVersionAtImport": {"visual": "2.14.0", "report": "3.4.0", "page": "2.3.1"},
                "type": "RegisteredResources",
            },
        },
        "objects": {
            "section": [{"properties": {"verticalAlignment": lit("'Top'")}}],
            "outspacePane": [{"properties": {"expanded": lit("false")}}],
        },
        "resourcePackages": [
            {
                "name": "SharedResources",
                "type": "SharedResources",
                "items": [
                    {
                        "name": "Fluent2-CY26SU10",
                        "path": "BaseThemes/Fluent2-CY26SU10.json",
                        "type": "BaseTheme",
                    }
                ],
            },
            {
                "name": "RegisteredResources",
                "type": "RegisteredResources",
                "items": [
                    {
                        "name": "AirlineDarkUI.json",
                        "path": "AirlineDarkUI.json",
                        "type": "CustomTheme",
                    }
                ],
            },
        ],
        "settings": {
            "useStylableVisualContainerHeader": True,
            "exportDataMode": "AllowSummarized",
            "defaultDrillFilterOtherVisuals": True,
            "allowChangeFilterTypes": True,
            "useEnhancedTooltips": True,
            "useDefaultAggregateDisplayName": True,
            "customMemoryLimit": "1048576",
            "customTimeoutLimit": "225",
        },
    }

    pages_meta_json = {
        "$schema": SCHEMA_PAGES,
        "pageOrder": page_order,
        "activePageName": page_order[0],
    }

    # Step 3: Repack cloned PBIX (removing SecurityBindings so Power BI Desktop accepts modified Report/)
    tmp_pbix = ROOT / "_tmp_dashboard.pbix"
    with zipfile.ZipFile(SRC_PBIX, "r") as zin, zipfile.ZipFile(tmp_pbix, "w") as zout:
        for item in zin.infolist():
            name = item.filename
            # Skip SecurityBindings (hash invalidates on any edit; Desktop regenerates it on save),
            # old report pages, old report.json, and old Frontier BuiltInTheme
            if (
                name == "SecurityBindings"
                or name.startswith("Report/definition/pages/")
                or name == "Report/definition/report.json"
                or name.startswith("Report/StaticResources/SharedResources/BuiltInThemes/")
            ):
                continue
            data = zin.read(name)
            if name == "[Content_Types].xml":
                xml_txt = data.decode("utf-8-sig")
                xml_txt = xml_txt.replace('<Override PartName="/SecurityBindings" ContentType="" />', "")
                data = xml_txt.encode("utf-8")
            zi = zipfile.ZipInfo(name, date_time=item.date_time)
            zi.compress_type = item.compress_type
            zout.writestr(zi, data)

        def write_json(arcname: str, obj: dict) -> None:
            payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            zout.writestr(arcname, payload, compress_type=zipfile.ZIP_DEFLATED)

        write_json("Report/StaticResources/RegisteredResources/AirlineDarkUI.json", theme_json)
        write_json("Report/definition/report.json", new_report_json)
        write_json("Report/definition/pages/pages.json", pages_meta_json)

        total_visuals = 0
        for page_json, visuals in pages_spec:
            pid = page_json["name"]
            write_json(f"Report/definition/pages/{pid}/page.json", page_json)
            for v in visuals:
                vid = v["name"]
                write_json(f"Report/definition/pages/{pid}/visuals/{vid}/visual.json", v)
                total_visuals += 1

    tmp_pbix.replace(DST_PBIX)
    print(f"Built {DST_PBIX} ({DST_PBIX.stat().st_size:,} bytes) with {len(pages_spec)} pages and {total_visuals} visuals.")


if __name__ == "__main__":
    build_pbix()
