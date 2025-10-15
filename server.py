import logging
import os
from typing import Any, Dict, List, Optional

from fastmcp import FastMCP
import atexit
import db_access


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_FILENAME = "realestate_125.db"
REQUIRED_TABLES = {"properties", "agents"}

server_instructions = """
This MCP server provides a list of my favorite bands.
"""

def _resolve_database_path() -> str:
    """Determine which SQLite database path to use."""
    database_url = os.environ.get("DATABASE_URL") or os.environ.get("DB_PATH")
    if database_url:
        database_url = database_url.strip()
    if not database_url:
        database_url = os.path.join(BASE_DIR, DEFAULT_DB_FILENAME)
    elif not os.path.isabs(database_url):
        database_url = os.path.abspath(os.path.join(BASE_DIR, database_url))
    return database_url


def _ensure_schema() -> None:
    """Verify required tables exist in the database."""
    rows = db_access.read_helper(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    )
    existing_tables = {row["name"] for row in rows}
    missing = REQUIRED_TABLES - existing_tables
    if missing:
        raise RuntimeError(
            f"Database missing required tables: {', '.join(sorted(missing))}"
        )
    logger.info("Verified SQLite schema tables: %s", sorted(REQUIRED_TABLES))


def _get_properties_columns() -> set[str]:
    """Return the column names defined on the properties table."""
    try:
        rows = db_access.read_helper("PRAGMA table_info(properties)")
        return {row["name"] for row in rows}
    except Exception:
        logger.exception("Failed to read properties table schema")
        return set()


def _format_price(value: int) -> str:
    return f"${value:,.0f}"


def _coerce_optional_int(value: Optional[Any], field: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    try:
        numeric = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be an integer") from exc
    if numeric < 0:
        raise ValueError(f"{field} cannot be negative")
    return numeric


def _coerce_property_id(value: Any) -> int:
    if isinstance(value, str):
        value = value.strip()
    try:
        numeric = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("id must be a valid integer") from exc
    if numeric <= 0:
        raise ValueError("id must be a positive integer")
    return numeric


DATABASE_PATH = _resolve_database_path()
logger.info("Using SQLite database at %s", DATABASE_PATH)
db_access.init(DATABASE_PATH)
_ensure_schema()
atexit.register(db_access.close)





# ---- MCP server -------------------------------------------------------------
mcp = FastMCP(
    name="Sample MCP Server",
    instructions=server_instructions,
)

# ---- Tools ------------------------------------------------------------------
PROPERTIES_COLUMNS = _get_properties_columns()
HAS_SQFT = "sqft" in PROPERTIES_COLUMNS


@mcp.tool()
def search(
    city: Optional[str] = None,
    min_price: Optional[int] = None,
    max_price: Optional[int] = None,
    min_beds: Optional[int] = None,
    min_baths: Optional[int] = None,
    limit: Optional[int] = 20,
    offset: Optional[int] = 0,
    sort_by: Optional[str] = "price",
    order: Optional[str] = "asc",
) -> Dict[str, List[Dict[str, Any]]]:
    """Search properties with optional filters, pagination, and sorting.

    - Pagination: limit (1..50, default 20), offset (>=0)
    - Sorting: sort_by in {price,beds,baths,city[,sqft]}, order in {asc,desc}
    """
    city_filter = city.strip() if isinstance(city, str) else None
    if city_filter == "":
        city_filter = None
    filters: List[str] = []
    params: List[Any] = []

    try:
        min_price_val = _coerce_optional_int(min_price, "min_price")
        max_price_val = _coerce_optional_int(max_price, "max_price")
        min_beds_val = _coerce_optional_int(min_beds, "min_beds")
        min_baths_val = _coerce_optional_int(min_baths, "min_baths")
    except ValueError as exc:
        logger.warning("Invalid search filters received: %s", exc)
        raise

    if city_filter:
        filters.append("city = ?")
        params.append(city_filter)
    if min_price_val is not None:
        filters.append("price >= ?")
        params.append(min_price_val)
    if max_price_val is not None:
        filters.append("price <= ?")
        params.append(max_price_val)
    if min_beds_val is not None:
        filters.append("beds >= ?")
        params.append(min_beds_val)
    if min_baths_val is not None:
        filters.append("baths >= ?")
        params.append(min_baths_val)

    # Build SELECT list; include sqft if available
    select_cols = ["property_id", "title", "city", "price", "beds", "baths"]
    if HAS_SQFT:
        select_cols.append("sqft")
    query = f"SELECT {', '.join(select_cols)} FROM properties"
    if filters:
        query += " WHERE " + " AND ".join(filters)
    # Sorting (allowlist)
    allowed_sort = {"price", "beds", "baths", "city"}
    if HAS_SQFT:
        allowed_sort.add("sqft")
    sort_col = (sort_by or "price").lower()
    if sort_col not in allowed_sort:
        sort_col = "price"
    sort_dir = (order or "asc").lower()
    sort_dir = "ASC" if sort_dir == "asc" else "DESC"

    # Pagination (validated)
    try:
        limit_val = _coerce_optional_int(limit, "limit")
        offset_val = _coerce_optional_int(offset, "offset")
    except ValueError as exc:
        logger.warning("Invalid pagination received: %s", exc)
        raise
    limit_final = 20 if limit_val is None else max(1, min(50, limit_val))
    offset_final = 0 if offset_val is None else max(0, offset_val)

    query += f" ORDER BY {sort_col} {sort_dir} LIMIT ? OFFSET ?"
    params.extend([limit_final, offset_final])

    rows = db_access.read_helper(query, params)
    results = []
    for row in rows:
        details = f"{row['city']} | {row['beds']} bd / {row['baths']} ba"
        if HAS_SQFT and 'sqft' in row.keys() and row['sqft'] is not None:
            details += f" | {row['sqft']} sqft"
        details += f" | {_format_price(row['price'])}"
        results.append(
            {
                "id": str(row["property_id"]),
                "title": row["title"],
                "text": details,
                "url": f"app://property/{row['property_id']}",
            }
        )

    filter_summary = {
        "city": city_filter,
        "min_price": min_price_val,
        "max_price": max_price_val,
        "min_beds": min_beds_val,
        "min_baths": min_baths_val,
        "limit": limit_final,
        "offset": offset_final,
        "sort_by": sort_col,
        "order": sort_dir,
    }
    logger.info(
        "Search filters=%s returned %d results",
        {k: v for k, v in filter_summary.items() if v is not None},
        len(results),
    )
    return {"results": results}


@mcp.tool()
def fetch(id: str) -> Dict[str, Any]:
    """Fetch details for a single property."""
    property_id = _coerce_property_id(id)
    logger.info("Fetch requested for property_id=%s", property_id)
    select_parts = [
        "p.property_id",
        "p.title",
        "p.city",
        "p.price",
        "p.beds",
        "p.baths",
        "p.description",
        "a.name AS agent_name",
        "a.email AS agent_email",
        "a.phone AS agent_phone",
    ]
    if HAS_SQFT:
        select_parts.insert(6, "p.sqft AS sqft")
    fetch_query = (
        "SELECT " + ", ".join(select_parts) +
        " FROM properties p JOIN agents a ON a.agent_id = p.agent_id WHERE p.property_id = ? LIMIT 1"
    )
    rows = db_access.read_helper(fetch_query, (property_id,))

    if not rows:
        logger.info("Property %s not found", property_id)
        return {
            "id": str(property_id),
            "title": "Property not found",
            "text": f"No property found for id {property_id}.",
            "url": f"app://property/{property_id}",
            "metadata": None,
        }

    row = rows[0]
    agent_text_parts = [row["agent_name"], row["agent_email"]]
    if row["agent_phone"]:
        agent_text_parts.append(row["agent_phone"])
    agent_text = ", ".join(part for part in agent_text_parts if part)
    text_parts = [
        f"{row['city']}",
        _format_price(row['price']),
        f"{row['beds']} bd / {row['baths']} ba",
    ]
    if HAS_SQFT and 'sqft' in row.keys() and row['sqft'] is not None:
        text_parts.append(f"{row['sqft']} sqft")
    text_parts.append(f"Agent: {agent_text}")
    text = " | ".join(text_parts)

    result = {
        "id": str(row["property_id"]),
        "title": row["title"],
        "text": text,
        "url": f"app://property/{row['property_id']}",
        "metadata": {
            "city": row["city"],
            "price": row["price"],
            "beds": row["beds"],
            "baths": row["baths"],
            "description": row["description"],
            **({"sqft": row["sqft"]} if (HAS_SQFT and 'sqft' in row.keys()) else {}),
            "agent": {
                "name": row["agent_name"],
                "email": row["agent_email"],
                "phone": row["agent_phone"],
            },
        },
    }
    logger.info("Property %s fetched successfully", property_id)
    return result

