import json
import math
import os
import threading
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import JSON, Column, DateTime, Float, Index, MetaData, String, Table, bindparam, create_engine, delete, insert, inspect, select, text, update
from sqlalchemy.engine import Engine, Connection
from bot.provider_eligibility import provider_can_take_orders

_BOUND_CONNECTION: ContextVar[Connection | None] = ContextVar("runtime_sql_connection", default=None)


class _TransactionEngine:
    """Reuse an OTP unit of work for existing repository read/write helpers."""
    def __init__(self, connection):
        self.connection = connection

    def __getattr__(self, name):
        return getattr(self.connection.engine, name)

    def begin(self):
        return nullcontext(self.connection)

    def connect(self):
        return nullcontext(self.connection)


_STORE_LOCK = threading.RLock()
_ENGINE: Engine | None = None
_ENGINE_URL: str | None = None
_METADATA = MetaData()


class SqlDispatchConflict(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)

customers = Table(
    "customers",
    _METADATA,
    Column("id", String(120), primary_key=True),
    Column("name", String(512)),
    Column("phone", String(512)),
    Column("phone_lookup", String(64)),
    Column("email", String(512)),
    Column("telegram", String(180)),
    Column("city", String(512)),
    Column("verification_status", String(40)),
    Column("created_at", String(40)),
    Column("updated_at", String(40)),
    Column("payload", JSON, nullable=False),
)

providers = Table(
    "providers",
    _METADATA,
    Column("id", String(120), primary_key=True),
    Column("name", String(180)),
    Column("phone", String(80)),
    Column("phone_lookup", String(64)),
    Column("telegram", String(180)),
    Column("vehicle", String(180)),
    Column("plate", String(80)),
    Column("provider_kind", String(40)),
    Column("capabilities", String(320)),
    Column("rating", Float),
    Column("verification_status", String(40)),
    Column("service_radius_km", Float),
    Column("registered_at", String(40)),
    Column("updated_at", String(40)),
    Column("payload", JSON, nullable=False),
)

provider_presence = Table(
    "provider_presence",
    _METADATA,
    Column("provider_id", String(120), primary_key=True),
    Column("status", String(40), nullable=False),
    Column("lat", Float),
    Column("lng", Float),
    Column("eta_minutes", Float),
    Column("assigned_order_id", String(120)),
    Column("last_seen_at", String(40)),
    Column("last_location_at", String(40)),
    Column("updated_at", String(40)),
    Column("payload", JSON, nullable=False),
)

orders = Table(
    "orders",
    _METADATA,
    Column("id", String(120), primary_key=True),
    Column("status", String(40), nullable=False),
    Column("service", String(60)),
    Column("source", String(80)),
    Column("customer_id", String(120)),
    Column("chat_id", String(120)),
    Column("assigned_provider_id", String(120)),
    Column("customer_lat", Float),
    Column("customer_lng", Float),
    Column("destination_lat", Float),
    Column("destination_lng", Float),
    Column("created_at", String(40)),
    Column("updated_at", String(40)),
    Column("payload", JSON, nullable=False),
)

dispatch_offers = Table(
    "dispatch_offers",
    _METADATA,
    Column("id", String(120), primary_key=True),
    Column("order_id", String(120), nullable=False),
    Column("provider_id", String(120), nullable=False),
    Column("status", String(40), nullable=False),
    Column("distance_km", Float),
    Column("created_at", String(40)),
    Column("expires_at", String(40)),
    Column("responded_at", String(40)),
    Column("payload", JSON, nullable=False),
)

sessions = Table(
    "sessions",
    _METADATA,
    Column("chat_id", String(120), primary_key=True),
    Column("updated_at", String(40)),
    Column("payload", JSON, nullable=False),
)

order_events = Table(
    "order_events",
    _METADATA,
    Column("id", String(240), primary_key=True),
    Column("order_id", String(120), nullable=False),
    Column("event_type", String(80)),
    Column("event_at", String(40)),
    Column("provider_id", String(120)),
    Column("offer_id", String(120)),
    Column("payload", JSON, nullable=False),
)

schema_migrations = Table(
    "pomich_schema_migrations",
    _METADATA,
    Column("version", String(80), primary_key=True),
    Column("name", String(180), nullable=False),
    Column("applied_at", DateTime, nullable=False),
)

# Legacy fallback from the first SQL storage pass. New writes go to the normalized tables above.
runtime_collections = Table(
    "pomich_runtime_collections",
    _METADATA,
    Column("name", String(80), primary_key=True),
    Column("payload", JSON, nullable=False),
    Column("updated_at", DateTime, nullable=False),
)

Index("idx_orders_status", orders.c.status)
Index("idx_orders_service", orders.c.service)
Index("idx_orders_assigned_provider", orders.c.assigned_provider_id)
Index("idx_orders_customer_id", orders.c.customer_id)
Index("idx_orders_customer_location", orders.c.customer_lat, orders.c.customer_lng)
Index("idx_provider_presence_status", provider_presence.c.status)
Index("idx_provider_presence_location", provider_presence.c.lat, provider_presence.c.lng)
Index("idx_providers_capabilities", providers.c.capabilities)
Index("idx_providers_kind", providers.c.provider_kind)
Index("idx_providers_phone_lookup", providers.c.phone_lookup)
Index("idx_customers_phone_lookup", customers.c.phone_lookup)
Index("idx_dispatch_offers_order", dispatch_offers.c.order_id)
Index("idx_dispatch_offers_provider", dispatch_offers.c.provider_id)
Index("idx_dispatch_offers_status", dispatch_offers.c.status)
Index("idx_order_events_order", order_events.c.order_id)


def _database_url() -> str:
    url = (os.getenv("DATABASE_URL") or "").strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url.removeprefix("postgres://")
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url.removeprefix("postgresql://")
    return url


def sql_storage_enabled() -> bool:
    """True when runtime should use PostgreSQL/PostGIS (or sqlite in tests).

    Selection rules:
    - POMICH_STORAGE_BACKEND=json|file → always JSON files (local/dev only)
    - POMICH_STORAGE_BACKEND=sql|postgres → SQL when DATABASE_URL is set
    - unset backend → SQL whenever DATABASE_URL is set (production default)

    Production compose sets DATABASE_URL + POMICH_STORAGE_BACKEND=sql.
    """
    backend = (os.getenv("POMICH_STORAGE_BACKEND") or "").strip().lower()
    if backend in {"json", "file", "files"}:
        return False
    if backend in {"sql", "database", "postgres", "postgresql"}:
        return bool(_database_url())
    return bool(_database_url())


def get_engine() -> Engine:
    connection = _BOUND_CONNECTION.get()
    if connection is not None:
        return _TransactionEngine(connection)
    from bot import delivery_store, order_idempotency, support_store, dispatch_jobs, otp_repository, rate_limits  # register transactional tables
    global _ENGINE, _ENGINE_URL
    url = _database_url()
    if not url:
        raise RuntimeError("DATABASE_URL is required for SQL runtime storage")

    with _STORE_LOCK:
        if _ENGINE is None or _ENGINE_URL != url:
            connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
            _ENGINE = create_engine(url, future=True, pool_pre_ping=True, connect_args=connect_args)
            _ENGINE_URL = url
            runtime = (os.getenv("POMICH_RUNTIME") or os.getenv("VITE_APP_ENV") or "dev").lower()
            auto_migrate = os.getenv("POMICH_AUTO_MIGRATE", "0" if runtime in {"prod", "production"} else "1")
            if auto_migrate == "1":
                _install_schema(_ENGINE)
        return _ENGINE


def reset_runtime_store_for_tests() -> None:
    global _ENGINE, _ENGINE_URL
    with _STORE_LOCK:
        if _ENGINE is not None:
            _ENGINE.dispose()
        _ENGINE = None
        _ENGINE_URL = None


def _install_schema(engine: Engine) -> None:
    from bot import delivery_store, order_idempotency, support_store, dispatch_jobs, otp_repository, rate_limits
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.execute(text("SELECT pg_advisory_xact_lock(1347374408)"))
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
            _METADATA.create_all(connection)
            _run_schema_migrations(connection)
        return
    _METADATA.create_all(engine)
    _run_schema_migrations(engine)


def _run_schema_migrations(engine: Engine) -> None:
    migrations = (
        ("2026081101", "runtime schema baseline", _migration_runtime_schema_baseline),
        ("2026081102", "provider capabilities backfill", _migration_provider_capabilities),
        ("2026081103", "dispatch core indexes", _migration_dispatch_core_indexes),
        ("2026081104", "postgis dispatch geo indexes", _migration_postgis_dispatch_geo_indexes),
        ("2026081201", "widen customer encrypted columns", _migration_customer_encrypted_columns),
        ("2026082001", "phone lookup indexes for OTP/login", _migration_phone_lookup_indexes),
        ("2026092701", "provider kind and public map indexes", _migration_provider_map_indexes),
        ("2026092702", "active dispatch offer uniqueness", _migration_active_offer_uniqueness),
    )

    with (nullcontext(engine) if isinstance(engine, Connection) else engine.begin()) as connection:
        applied = {
            str(row.version)
            for row in connection.execute(select(schema_migrations.c.version))
        }
        for version, name, migrate in migrations:
            if version in applied:
                continue
            migrate(connection, engine)
            connection.execute(
                insert(schema_migrations).values(
                    version=version,
                    name=name,
                    applied_at=datetime.now(timezone.utc).replace(tzinfo=None),
                )
            )


def _migration_runtime_schema_baseline(connection, engine: Engine) -> None:
    existing_tables = set(inspect(connection).get_table_names())
    required_tables = {
        "customers",
        "providers",
        "provider_presence",
        "orders",
        "dispatch_offers",
        "sessions",
        "order_events",
        "pomich_schema_migrations",
        "pomich_runtime_collections",
    }
    missing_tables = sorted(required_tables - existing_tables)
    if missing_tables:
        raise RuntimeError(f"SQL runtime schema is missing required tables: {', '.join(missing_tables)}")


def _migration_provider_capabilities(connection, engine: Engine) -> None:
    existing_columns = {column["name"] for column in inspect(connection).get_columns("providers")}
    if "capabilities" not in existing_columns:
        connection.execute(text("ALTER TABLE providers ADD COLUMN capabilities VARCHAR(320)"))

    connection.execute(text("CREATE INDEX IF NOT EXISTS idx_providers_capabilities ON providers (capabilities)"))

    rows = connection.execute(
        select(providers.c.id, providers.c.payload)
        .where((providers.c.capabilities.is_(None)) | (providers.c.capabilities == ""))
    ).mappings().all()
    for row in rows:
        payload = _json_object(row["payload"])
        connection.execute(
            update(providers)
            .where(providers.c.id == str(row["id"]))
            .values(capabilities=_capability_index(payload.get("specialties")))
        )


def _migration_dispatch_core_indexes(connection, engine: Engine) -> None:
    index_statements = [
        "CREATE INDEX IF NOT EXISTS idx_orders_status ON orders (status)",
        "CREATE INDEX IF NOT EXISTS idx_orders_service ON orders (service)",
        "CREATE INDEX IF NOT EXISTS idx_orders_assigned_provider ON orders (assigned_provider_id)",
        "CREATE INDEX IF NOT EXISTS idx_orders_customer_location ON orders (customer_lat, customer_lng)",
        "CREATE INDEX IF NOT EXISTS idx_provider_presence_status ON provider_presence (status)",
        "CREATE INDEX IF NOT EXISTS idx_provider_presence_location ON provider_presence (lat, lng)",
        "CREATE INDEX IF NOT EXISTS idx_dispatch_offers_order ON dispatch_offers (order_id)",
        "CREATE INDEX IF NOT EXISTS idx_dispatch_offers_provider ON dispatch_offers (provider_id)",
        "CREATE INDEX IF NOT EXISTS idx_dispatch_offers_status ON dispatch_offers (status)",
        "CREATE INDEX IF NOT EXISTS idx_order_events_order ON order_events (order_id)",
    ]
    for statement in index_statements:
        connection.execute(text(statement))


def _migration_postgis_dispatch_geo_indexes(connection, engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        return

    connection.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_provider_presence_location_gist
        ON provider_presence
        USING GIST ((ST_SetSRID(ST_MakePoint(lng, lat), 4326)::geography))
        WHERE lat IS NOT NULL AND lng IS NOT NULL
    """))
    connection.execute(text("""
        CREATE INDEX IF NOT EXISTS idx_orders_customer_location_gist
        ON orders
        USING GIST ((ST_SetSRID(ST_MakePoint(customer_lng, customer_lat), 4326)::geography))
        WHERE customer_lat IS NOT NULL AND customer_lng IS NOT NULL
    """))


def _migration_customer_encrypted_columns(connection, engine: Engine) -> None:
    if engine.dialect.name != "postgresql":
        return
    alters = (
        "ALTER TABLE customers ALTER COLUMN name TYPE VARCHAR(512)",
        "ALTER TABLE customers ALTER COLUMN phone TYPE VARCHAR(512)",
        "ALTER TABLE customers ALTER COLUMN email TYPE VARCHAR(512)",
        "ALTER TABLE customers ALTER COLUMN city TYPE VARCHAR(512)",
    )
    for statement in alters:
        connection.execute(text(statement))


def _migration_phone_lookup_indexes(connection, engine: Engine) -> None:
    from bot.phone_lookup import phone_lookup_key_from_payload

    customer_columns = {column["name"] for column in inspect(connection).get_columns("customers")}
    provider_columns = {column["name"] for column in inspect(connection).get_columns("providers")}
    if "phone_lookup" not in customer_columns:
        connection.execute(text("ALTER TABLE customers ADD COLUMN phone_lookup VARCHAR(64)"))
    if "phone_lookup" not in provider_columns:
        connection.execute(text("ALTER TABLE providers ADD COLUMN phone_lookup VARCHAR(64)"))

    connection.execute(text("CREATE INDEX IF NOT EXISTS idx_customers_phone_lookup ON customers (phone_lookup)"))
    connection.execute(text("CREATE INDEX IF NOT EXISTS idx_providers_phone_lookup ON providers (phone_lookup)"))
    connection.execute(text("CREATE INDEX IF NOT EXISTS idx_orders_customer_id ON orders (customer_id)"))

    for row in connection.execute(select(customers.c.id, customers.c.payload)).mappings().all():
        lookup = phone_lookup_key_from_payload(_json_object(row["payload"]))
        connection.execute(
            update(customers).where(customers.c.id == str(row["id"])).values(phone_lookup=lookup)
        )

    for row in connection.execute(select(providers.c.id, providers.c.payload)).mappings().all():
        lookup = phone_lookup_key_from_payload(_json_object(row["payload"]))
        connection.execute(
            update(providers).where(providers.c.id == str(row["id"])).values(phone_lookup=lookup)
        )


def _migration_provider_map_indexes(connection, engine: Engine) -> None:
    existing_columns = {column["name"] for column in inspect(connection).get_columns("providers")}
    if "provider_kind" not in existing_columns:
        connection.execute(text("ALTER TABLE providers ADD COLUMN provider_kind VARCHAR(40)"))

    for row in connection.execute(select(providers.c.id, providers.c.payload)).mappings().all():
        payload = _json_object(row["payload"])
        provider_kind = str(payload.get("providerKind") or "dispatch").strip().lower() or "dispatch"
        connection.execute(
            update(providers).where(providers.c.id == str(row["id"])).values(provider_kind=provider_kind)
        )

    connection.execute(text("CREATE INDEX IF NOT EXISTS idx_providers_kind ON providers (provider_kind)"))
    if "verification_status" in existing_columns:
        connection.execute(
            text("CREATE INDEX IF NOT EXISTS idx_providers_kind_verification ON providers (provider_kind, verification_status)")
        )
    if engine.dialect.name == "postgresql":
        connection.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_provider_presence_location_geometry_gist
            ON provider_presence
            USING GIST (ST_SetSRID(ST_MakePoint(lng, lat), 4326))
            WHERE lat IS NOT NULL AND lng IS NOT NULL
        """))


def _migration_active_offer_uniqueness(connection, engine: Engine) -> None:
    # Preserve the newest non-expired offer if legacy/concurrent workers created duplicates.
    rows = connection.execute(
        select(
            dispatch_offers.c.id,
            dispatch_offers.c.order_id,
            dispatch_offers.c.provider_id,
            dispatch_offers.c.status,
            dispatch_offers.c.created_at,
            dispatch_offers.c.payload,
        )
        .where(dispatch_offers.c.status != "expired")
        .order_by(dispatch_offers.c.created_at.desc(), dispatch_offers.c.id.desc())
    ).mappings().all()
    seen: set[tuple[str, str]] = set()
    now_iso = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
    for row in rows:
        key = (str(row["order_id"]), str(row["provider_id"]))
        if key not in seen:
            seen.add(key)
            continue
        payload = _json_object(row["payload"])
        payload["status"] = "expired"
        payload["respondedAt"] = payload.get("respondedAt") or now_iso
        connection.execute(
            update(dispatch_offers)
            .where(dispatch_offers.c.id == str(row["id"]))
            .values(status="expired", responded_at=payload["respondedAt"], payload=payload)
        )

    connection.execute(text("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_dispatch_offers_order_provider_active
        ON dispatch_offers (order_id, provider_id)
        WHERE status <> 'expired'
    """))


def applied_schema_migrations() -> list[dict[str, Any]]:
    engine = get_engine()
    with engine.begin() as connection:
        rows = connection.execute(
            select(schema_migrations.c.version, schema_migrations.c.name, schema_migrations.c.applied_at)
            .order_by(schema_migrations.c.version)
        ).mappings().all()
    return [
        {"version": str(row["version"]), "name": str(row["name"]), "appliedAt": row["applied_at"].isoformat()}
        for row in rows
    ]


def _json_safe_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def _point(value: Any) -> tuple[float | None, float | None]:
    if not isinstance(value, dict):
        return None, None
    try:
        return float(value.get("lat")), float(value.get("lng"))
    except (TypeError, ValueError):
        return None, None


def _capability_index(value: Any) -> str:
    if not isinstance(value, list):
        return "|"
    cleaned = [str(item).strip().lower() for item in value if str(item).strip()]
    return "|" + "|".join(dict.fromkeys(cleaned)) + "|" if cleaned else "|"


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _haversine_distance_km(left: dict[str, float], right: dict[str, float]) -> float:
    earth_radius_km = 6371.0
    lat1 = math.radians(left["lat"])
    lat2 = math.radians(right["lat"])
    delta_lat = math.radians(right["lat"] - left["lat"])
    delta_lng = math.radians(right["lng"] - left["lng"])
    value = math.sin(delta_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lng / 2) ** 2
    return 2 * earth_radius_km * math.atan2(math.sqrt(value), math.sqrt(1 - value))


def _merge_provider_payload(provider_payload: Any, presence_payload: Any, distance_km: float | None = None) -> dict[str, Any]:
    provider = _json_safe_copy(provider_payload if isinstance(provider_payload, dict) else {})
    presence = presence_payload if isinstance(presence_payload, dict) else {}
    for field in ["status", "etaMinutes", "assignedOrderId", "lastSeenAt", "lastLocationAt", "updatedAt"]:
        if presence.get(field) is not None:
            provider[field] = presence.get(field)
    if isinstance(presence.get("location"), dict):
        provider["location"] = presence["location"]
    if distance_km is not None:
        provider["distanceKm"] = round(distance_km, 2)
    return provider


def _offer_error_for_status(status: str) -> SqlDispatchConflict:
    if status == "expired":
        return SqlDispatchConflict("OFFER_EXPIRED", "Offer has expired.")
    if status == "declined":
        return SqlDispatchConflict("OFFER_DECLINED", "Offer has already been declined.")
    return SqlDispatchConflict("ORDER_ALREADY_ACCEPTED", "Order has already been accepted by another provider.")


def _load_payload_list(table: Table, order_by: Any) -> tuple[bool, list[dict[str, Any]]]:
    engine = get_engine()
    with engine.begin() as connection:
        rows = connection.execute(select(table.c.payload).order_by(order_by)).all()
    return bool(rows), [_json_safe_copy(row[0]) for row in rows]


def _load_providers_with_presence() -> tuple[bool, list[dict[str, Any]]]:
    engine = get_engine()
    with engine.begin() as connection:
        rows = connection.execute(
            select(
                providers.c.payload.label("provider_payload"),
                provider_presence.c.payload.label("presence_payload"),
            )
            .select_from(providers.outerjoin(provider_presence, providers.c.id == provider_presence.c.provider_id))
            .order_by(providers.c.id)
        ).mappings().all()
    if not rows:
        return False, []
    return True, [
        _merge_provider_payload(row["provider_payload"], row["presence_payload"])
        for row in rows
    ]


def sql_get_provider(provider_id: str) -> dict[str, Any] | None:
    """Load a single provider by id without scanning the full directory."""
    wanted = str(provider_id or "").strip()
    if not wanted:
        return None
    engine = get_engine()
    with engine.begin() as connection:
        row = connection.execute(
            select(
                providers.c.payload.label("provider_payload"),
                provider_presence.c.payload.label("presence_payload"),
            )
            .select_from(providers.outerjoin(provider_presence, providers.c.id == provider_presence.c.provider_id))
            .where(providers.c.id == wanted)
        ).mappings().first()
    if row is None:
        return None
    return _merge_provider_payload(row["provider_payload"], row["presence_payload"])


def sql_get_customer(customer_id: str) -> dict[str, Any] | None:
    wanted = str(customer_id or "").strip()
    if not wanted:
        return None
    engine = get_engine()
    with engine.begin() as connection:
        row = connection.execute(
            select(customers.c.payload).where(customers.c.id == wanted)
        ).first()
    if row is None:
        return None
    return _json_safe_copy(row[0])


def sql_upsert_customer(customer: dict[str, Any]) -> dict[str, Any]:
    """Insert or update one customer row without rewriting the whole table."""
    payload = _json_safe_copy(customer)
    customer_id = str(payload.get("id") or "").strip()
    if not customer_id:
        raise ValueError("customer id is required")
    now_iso = str(payload.get("updatedAt") or datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z")
    payload["updatedAt"] = now_iso
    from bot.phone_lookup import phone_lookup_key_from_payload
    values = {
        "id": customer_id,
        "name": _customer_column_value(payload.get("name"), 180),
        "phone": _customer_column_value(payload.get("phone"), 80),
        "phone_lookup": phone_lookup_key_from_payload(payload),
        "email": _customer_column_value(payload.get("email"), 180),
        "telegram": _customer_column_value(payload.get("telegram"), 180),
        "city": _customer_column_value(payload.get("city"), 120),
        "verification_status": str(payload.get("verificationStatus") or "unverified"),
        "created_at": str(payload.get("createdAt") or ""),
        "updated_at": now_iso,
        "payload": payload,
    }
    with get_engine().begin() as connection:
        existing = connection.execute(select(customers.c.id).where(customers.c.id == customer_id)).first()
        if existing:
            connection.execute(
                update(customers)
                .where(customers.c.id == customer_id)
                .values(**{key: value for key, value in values.items() if key != "id"})
            )
        else:
            connection.execute(insert(customers).values(**values))
    return payload


def sql_get_order(order_id: str) -> dict[str, Any] | None:
    wanted = str(order_id or "").strip()
    if not wanted:
        return None
    engine = get_engine()
    with engine.begin() as connection:
        row = connection.execute(
            select(orders.c.payload).where(orders.c.id == wanted)
        ).first()
    if row is None:
        return None
    return _json_safe_copy(row[0])


def sql_upsert_order(order: dict[str, Any], *, insert_only: bool = False, idempotency_key: str | None = None, request_hash: str = "", require_profile: bool = False, creation_state: dict | None = None) -> dict[str, Any]:
    """Insert or update one order row without rewriting the whole orders table."""
    payload = _json_safe_copy(order)
    order_id = str(payload.get("id") or "").strip()
    if not order_id:
        raise ValueError("order id is required")

    customer_lat, customer_lng = _point(payload.get("customerCoordinates"))
    destination_lat, destination_lng = _point(payload.get("destinationCoordinates"))
    values = {
        "id": order_id,
        "status": str(payload.get("status") or "searching"),
        "service": str(payload.get("service") or "") or None,
        "source": str(payload.get("source") or "") or None,
        "customer_id": str(payload.get("customerId") or payload.get("customer_id") or "") or None,
        "chat_id": str(payload.get("chatId") or "") or None,
        "assigned_provider_id": str(payload.get("assignedProviderId") or payload.get("partnerId") or "") or None,
        "customer_lat": customer_lat,
        "customer_lng": customer_lng,
        "destination_lat": destination_lat,
        "destination_lng": destination_lng,
        "created_at": str(payload.get("createdAt") or ""),
        "updated_at": str(payload.get("updatedAt") or ""),
        "payload": payload,
    }

    with _locked_transaction() as connection:
        if insert_only and require_profile:
            query = select(customers.c.payload).where(customers.c.id == str(payload.get("customerId") or ""))
            if connection.dialect.name == "postgresql":
                query = query.with_for_update()
            profile = connection.execute(query).scalar()
            if not profile or profile.get("accountStatus") == "disabled":
                from bot.order_idempotency import IdempotencyConflict
                raise IdempotencyConflict("customer_profile_unavailable")
        duplicate = None
        if insert_only and require_profile:
            from bot.order_store import ACTIVE_ORDER_STATUSES
            from bot.order_idempotency import same_order_intent
            candidates = connection.execute(select(orders.c.payload).where(
                orders.c.customer_id == str(payload.get("customerId") or ""),
                orders.c.status.in_(ACTIVE_ORDER_STATUSES),
            )).all()
            duplicate = next((_json_object(row[0]) for row in candidates if same_order_intent(payload, _json_object(row[0]))), None)
        if insert_only and idempotency_key:
            from bot.order_idempotency import claim
            replay = claim(connection, str(payload.get("customerId") or ""), idempotency_key, request_hash,
                           str(duplicate["id"]) if duplicate else order_id)
            if replay is not None:
                if creation_state is not None:
                    creation_state["created"] = False
                return replay
        if duplicate is not None:
            if creation_state is not None:
                creation_state["created"] = False
            return duplicate
        existing = connection.execute(select(orders.c.id).where(orders.c.id == order_id)).first()
        if existing and insert_only:
            raise ValueError("order_id_already_exists")
        if existing:
            connection.execute(
                update(orders)
                .where(orders.c.id == order_id)
                .values(**{key: value for key, value in values.items() if key != "id"})
            )
        else:
            connection.execute(insert(orders).values(**values))

        connection.execute(delete(order_events).where(order_events.c.order_id == order_id))
        for index, event in enumerate(payload.get("dispatchEvents") if isinstance(payload.get("dispatchEvents"), list) else []):
            if not isinstance(event, dict):
                continue
            event_id = f"{order_id}:{index}:{event.get('type')}:{event.get('at')}"
            connection.execute(
                insert(order_events).values(
                    id=event_id[:240],
                    order_id=order_id,
                    event_type=str(event.get("type") or "") or None,
                    event_at=str(event.get("at") or "") or None,
                    provider_id=str(event.get("providerId") or "") or None,
                    offer_id=str(event.get("offerId") or "") or None,
                    payload=event,
                )
            )

        from bot.delivery_store import schedule_order_notifications
        from bot.dispatch_jobs import schedule_order_jobs
        schedule_order_notifications(connection, payload)
        schedule_order_jobs(connection, payload)
        from bot.realtime_broker import notify_order_commit
        notify_order_commit(connection, payload)

    return payload


def sql_offers_for_order(order_id: str) -> list[dict[str, Any]]:
    wanted = str(order_id or "").strip()
    if not wanted:
        return []
    engine = get_engine()
    with engine.begin() as connection:
        rows = connection.execute(
            select(dispatch_offers.c.payload)
            .where(dispatch_offers.c.order_id == wanted)
            .order_by(dispatch_offers.c.created_at)
        ).all()
    return [_json_safe_copy(row[0]) for row in rows]


def sql_commit_order_snapshot(original: dict[str, Any], proposed: dict[str, Any],
                              original_offers: list[dict[str, Any]] | None = None,
                              proposed_offers: list[dict[str, Any]] | None = None) -> bool:
    """Commit changed dispatch rows only if their locked snapshots are still current."""
    engine = get_engine()
    order_id = str(original["id"])
    with _locked_transaction() as connection:
        row = connection.execute(_for_update(
            select(orders.c.payload).where(orders.c.id == order_id), engine,
        )).first()
        if row is None or _json_object(row[0]) != original:
            return False
        if original_offers is not None:
            rows = connection.execute(_for_update(
                select(dispatch_offers.c.payload)
                .where(dispatch_offers.c.order_id == order_id)
                .order_by(dispatch_offers.c.id), engine,
            )).all()
            current = {str(item[0]["id"]): _json_object(item[0]) for item in rows}
            expected = {str(item["id"]): item for item in original_offers}
            if current != expected:
                return False
            for offer in proposed_offers or []:
                if offer != expected.get(str(offer["id"])):
                    connection.execute(update(dispatch_offers)
                        .where(dispatch_offers.c.id == str(offer["id"]))
                        .values(status=offer["status"], responded_at=offer.get("respondedAt"), payload=offer))
        if proposed != original:
            connection.execute(update(orders).where(orders.c.id == order_id).values(
                status=proposed["status"], updated_at=proposed.get("updatedAt"), payload=proposed,
            ))
            _insert_order_events(connection, proposed)
            _apply_terminal_transition(connection, original, proposed)
    return True


@contextmanager
def _locked_transaction():
    """Row locks on PostgreSQL; reserve the writer before reading on SQLite."""
    bound = _BOUND_CONNECTION.get()
    if bound is not None:
        yield bound
        return
    engine = get_engine()
    with engine.connect() as connection:
        if engine.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            connection.begin()
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


def _locked_provider(connection, provider_id: str) -> dict[str, Any] | None:
    # Always lock profile before presence, including heartbeat and acceptance.
    row = connection.execute(_for_update(
        select(providers.c.payload).where(providers.c.id == provider_id), connection.engine,
    )).first()
    if row is None:
        return None
    presence = connection.execute(_for_update(
        select(provider_presence.c.payload).where(provider_presence.c.provider_id == provider_id), connection.engine,
    )).first()
    return _merge_provider_payload(row[0], presence[0] if presence else {})


def _write_provider_presence(connection, provider: dict[str, Any]) -> None:
    provider_id = str(provider["id"])
    now = str(provider["updatedAt"])
    presence = {key: provider.get(key) for key in (
        "status", "location", "etaMinutes", "assignedOrderId", "lastSeenAt", "lastLocationAt", "updatedAt",
    )}
    lat, lng = _point(provider.get("location"))
    values = dict(status=provider.get("status") or "offline", lat=lat, lng=lng,
                  eta_minutes=provider.get("etaMinutes"), assigned_order_id=provider.get("assignedOrderId"),
                  last_seen_at=provider.get("lastSeenAt") or "", last_location_at=provider.get("lastLocationAt") or "",
                  updated_at=now, payload=presence)
    connection.execute(update(providers).where(providers.c.id == provider_id).values(updated_at=now, payload=provider))
    exists = connection.execute(select(provider_presence.c.provider_id).where(provider_presence.c.provider_id == provider_id)).first()
    if exists:
        connection.execute(update(provider_presence).where(provider_presence.c.provider_id == provider_id).values(**values))
    else:
        connection.execute(insert(provider_presence).values(provider_id=provider_id, **values))


def sql_update_provider_presence(provider_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    from bot.order_store import is_provider_profile_complete

    with _locked_transaction() as connection:
        provider = _locked_provider(connection, str(provider_id))
        if provider is None:
            raise ValueError("provider profile must be registered before going online")
        status = str(patch.get("status") or provider.get("status") or "offline")
        if status not in {"online", "offline", "busy"}:
            raise ValueError("provider status must be online, busy or offline")
        if status in {"online", "busy"}:
            if not provider.get("registeredAt"):
                raise ValueError("provider profile must be registered before going online")
            if not is_provider_profile_complete(provider):
                raise ValueError("provider profile must be complete before going online")
            if not provider_can_take_orders(provider):
                raise ValueError("provider verification must be approved before going online")
        if provider.get("assignedOrderId") and status == "online":
            status = "busy"
        now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
        provider.update(status=status, updatedAt=now, lastSeenAt=now)
        if patch.get("etaMinutes") is not None:
            provider["etaMinutes"] = patch["etaMinutes"]
        if isinstance(patch.get("location"), dict):
            provider.update(location=patch["location"], lastLocationAt=now)
        _write_provider_presence(connection, provider)
        return provider


def _apply_terminal_transition(connection, original: dict[str, Any], proposed: dict[str, Any]) -> None:
    """Commit terminal status, release, offers and completion counters together."""
    status = proposed.get("status")
    if status not in {"completed", "cancelled"} or original.get("status") == status:
        return
    order_id, now = str(proposed["id"]), str(proposed.get("updatedAt") or "")
    provider_id = str(proposed.get("assignedProviderId") or proposed.get("partnerId") or "")
    provider = _locked_provider(connection, provider_id) if provider_id else None
    if provider is not None:
        if str(provider.get("assignedOrderId") or "") == order_id:
            provider.pop("assignedOrderId", None)
            # Releasing an order is not a heartbeat; preserve offline status and timestamps.
            if provider.get("status") == "busy":
                provider["status"] = "online" if provider_can_take_orders(provider) else "offline"
        provider["updatedAt"] = now
        if status == "completed":
            provider["ordersCompleted"] = int(provider.get("ordersCompleted") or 0) + 1
        _write_provider_presence(connection, provider)
    if status == "completed" and proposed.get("customerId"):
        customer_id = str(proposed["customerId"])
        row = connection.execute(_for_update(select(customers.c.payload).where(customers.c.id == customer_id), connection.engine)).first()
        if row:
            customer = _json_object(row[0])
            customer["ordersCompleted"] = int(customer.get("ordersCompleted") or 0) + 1
            customer["updatedAt"] = now
            connection.execute(update(customers).where(customers.c.id == customer_id).values(payload=customer, updated_at=now))
    rows = connection.execute(select(dispatch_offers.c.id, dispatch_offers.c.payload)
        .where(dispatch_offers.c.order_id == order_id, dispatch_offers.c.status == "pending")).mappings().all()
    for row in rows:
        offer = _json_object(row["payload"])
        offer.update(status="cancelled" if status == "cancelled" else "lost", respondedAt=now)
        connection.execute(update(dispatch_offers).where(dispatch_offers.c.id == row["id"])
            .values(status=offer["status"], responded_at=now, payload=offer))


def sql_orders_by_status(statuses: set[str], *, limit: int | None = 1000) -> list[dict[str, Any]]:
    wanted = {str(status).strip().lower() for status in statuses if str(status).strip()}
    if not wanted:
        return []
    capped = max(1, min(int(limit or 1000), 5000)) if limit is not None else None
    with get_engine().begin() as connection:
        query = select(orders.c.payload).where(orders.c.status.in_(sorted(wanted)))
        if capped is not None:
            rows = connection.execute(query.order_by(orders.c.updated_at).limit(capped)).all()
        else:
            rows = []
            last_id = ""
            while True:
                page = connection.execute(select(orders.c.id, orders.c.payload)
                    .where(orders.c.status.in_(sorted(wanted)), orders.c.id > last_id)
                    .order_by(orders.c.id).limit(1000)).all()
                if not page:
                    break
                rows.extend((row.payload,) for row in page)
                last_id = page[-1].id
    return [_json_safe_copy(row[0]) for row in rows]


def sql_searching_orders_near_provider(
    *,
    lat: float,
    lng: float,
    services: set[str],
    radius_km: float,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Candidate searching orders for one provider, filtered before leaving SQL."""
    normalized_services = {str(service).strip().lower() for service in services if str(service).strip()}
    if not normalized_services:
        return []
    capped = max(1, min(int(limit or 200), 500))
    radius = max(1.0, min(float(radius_km or 15.0), 100.0))
    lat_delta = radius / 110.574
    lng_divisor = max(0.2, math.cos(math.radians(float(lat))))
    lng_delta = radius / (111.320 * lng_divisor)
    engine = get_engine()
    with engine.begin() as connection:
        query = (
            select(orders.c.payload)
            .where(orders.c.status == "searching")
            .where((orders.c.assigned_provider_id.is_(None)) | (orders.c.assigned_provider_id == ""))
            .where(orders.c.service.in_(sorted(normalized_services)))
            .where(orders.c.customer_lat.is_not(None), orders.c.customer_lng.is_not(None))
        )
        if engine.dialect.name == "postgresql":
            query = query.where(text("""
                ST_DWithin(
                    ST_SetSRID(ST_MakePoint(orders.customer_lng, orders.customer_lat), 4326)::geography,
                    ST_SetSRID(ST_MakePoint(:provider_lng, :provider_lat), 4326)::geography,
                    :provider_radius_m
                )
            """)).params(
                provider_lng=float(lng),
                provider_lat=float(lat),
                provider_radius_m=radius * 1000,
            )
        else:
            query = query.where(
                orders.c.customer_lat.between(float(lat) - lat_delta, float(lat) + lat_delta),
                orders.c.customer_lng.between(float(lng) - lng_delta, float(lng) + lng_delta),
            )
        rows = connection.execute(query.order_by(orders.c.updated_at).limit(capped)).all()
    return [_json_safe_copy(row[0]) for row in rows]


def sql_offers_for_orders(order_ids: set[str]) -> list[dict[str, Any]]:
    wanted = {str(order_id).strip() for order_id in order_ids if str(order_id).strip()}
    if not wanted:
        return []
    with get_engine().begin() as connection:
        rows = connection.execute(
            select(dispatch_offers.c.payload)
            .where(dispatch_offers.c.order_id.in_(sorted(wanted)))
            .order_by(dispatch_offers.c.created_at)
        ).all()
    return [_json_safe_copy(row[0]) for row in rows]


def sql_invalidate_order_offers(order_id: str, status: str, *, now: datetime | None = None) -> list[dict[str, Any]]:
    wanted = str(order_id or "").strip()
    if not wanted:
        return []
    target_status = "cancelled" if status == "cancelled" else "lost"
    checked_at = now or datetime.now(timezone.utc).replace(tzinfo=None)
    now_iso = f"{checked_at.isoformat(timespec='seconds')}Z"
    with get_engine().begin() as connection:
        rows = connection.execute(
            select(dispatch_offers.c.id, dispatch_offers.c.payload)
            .where(dispatch_offers.c.order_id == wanted)
            .where(dispatch_offers.c.status == "pending")
        ).mappings().all()
        for row in rows:
            payload = _json_object(row["payload"])
            payload["status"] = target_status
            payload["respondedAt"] = now_iso
            connection.execute(
                update(dispatch_offers)
                .where(dispatch_offers.c.id == str(row["id"]))
                .values(status=target_status, responded_at=now_iso, payload=payload)
            )
        all_rows = connection.execute(
            select(dispatch_offers.c.payload)
            .where(dispatch_offers.c.order_id == wanted)
            .order_by(dispatch_offers.c.created_at)
        ).all()
    return [_json_safe_copy(row[0]) for row in all_rows]


def sql_commit_dispatch_wave(
    proposed_order: dict[str, Any],
    proposed_offers: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Atomically lock an order, add non-duplicate offers, and persist dispatch state."""
    order_id = str(proposed_order.get("id") or "").strip()
    if not order_id:
        raise ValueError("order id is required")
    with get_engine().begin() as connection:
        locked = connection.execute(
            select(orders.c.payload).where(orders.c.id == order_id).with_for_update()
        ).first()
        if locked is None:
            raise ValueError("order was not found")
        current_order = _json_object(locked[0])
        if str(current_order.get("status") or "").strip().lower() != "searching":
            all_rows = connection.execute(
                select(dispatch_offers.c.payload)
                .where(dispatch_offers.c.order_id == order_id)
                .order_by(dispatch_offers.c.created_at)
            ).all()
            return current_order, [_json_safe_copy(row[0]) for row in all_rows]
        existing_rows = connection.execute(
            select(dispatch_offers.c.provider_id, dispatch_offers.c.payload)
            .where(dispatch_offers.c.order_id == order_id)
            .where(dispatch_offers.c.status != "expired")
        ).mappings().all()
        blocked_provider_ids = {str(row["provider_id"]) for row in existing_rows}
        from bot.order_store import MAX_PROVIDER_OFFERS
        pending_count = sum(1 for row in existing_rows if _json_object(row["payload"]).get("status") == "pending")
        slots_left = max(0, MAX_PROVIDER_OFFERS - pending_count)
        inserted = [
            _json_safe_copy(offer)
            for offer in proposed_offers
            if str(offer.get("providerId") or "") not in blocked_provider_ids
        ][:slots_left]
        if not inserted:
            all_rows = connection.execute(
                select(dispatch_offers.c.payload)
                .where(dispatch_offers.c.order_id == order_id)
                .order_by(dispatch_offers.c.created_at)
            ).all()
            return current_order, [_json_safe_copy(row[0]) for row in all_rows]

        inserted_ids = {str(offer.get("id")) for offer in inserted}
        existing_offer_ids = {
            str(row["payload"].get("id") or "")
            for row in existing_rows
            if isinstance(row["payload"], dict)
        }
        persisted_order = {**current_order, **_json_safe_copy(proposed_order)}
        current_events = current_order.get("dispatchEvents") if isinstance(current_order.get("dispatchEvents"), list) else []
        proposed_events = proposed_order.get("dispatchEvents") if isinstance(proposed_order.get("dispatchEvents"), list) else []
        merged_events: list[dict[str, Any]] = []
        seen_events: set[tuple[str, str, str, str]] = set()
        for event in [*current_events, *proposed_events]:
            if not isinstance(event, dict):
                continue
            if event.get("type") == "OFFER_CREATED" and str(event.get("offerId") or "") not in inserted_ids:
                # Keep events already committed by another worker; drop only this
                # worker's offer events that did not win the uniqueness check.
                if str(event.get("offerId") or "") not in existing_offer_ids:
                    continue
            key = (
                str(event.get("type") or ""),
                str(event.get("at") or ""),
                str(event.get("offerId") or ""),
                str(event.get("providerId") or ""),
            )
            if key in seen_events:
                continue
            seen_events.add(key)
            merged_events.append(_json_safe_copy(event))
        persisted_order["dispatchEvents"] = merged_events
        current_info = current_order.get("dispatchInfo") if isinstance(current_order.get("dispatchInfo"), dict) else {}
        proposed_info = proposed_order.get("dispatchInfo") if isinstance(proposed_order.get("dispatchInfo"), dict) else {}
        if current_info or proposed_info:
            dispatch_info = {**current_info, **_json_safe_copy(proposed_info)}
            dispatch_info["offersSentThisWave"] = len(inserted)
            dispatch_info["offersSent"] = len(existing_rows) + len(inserted)
            dispatch_info["wave"] = max(int(current_info.get("wave") or 0), int(dispatch_info.get("wave") or 0))
            persisted_order["dispatchInfo"] = dispatch_info

        for offer in inserted:
            connection.execute(insert(dispatch_offers).values(**_offer_row_values(offer)))

        customer_lat, customer_lng = _point(persisted_order.get("customerCoordinates"))
        destination_lat, destination_lng = _point(persisted_order.get("destinationCoordinates"))
        connection.execute(
            update(orders)
            .where(orders.c.id == order_id)
            .values(
                status=str(persisted_order.get("status") or "searching"),
                service=str(persisted_order.get("service") or "") or None,
                source=str(persisted_order.get("source") or "") or None,
                customer_id=str(persisted_order.get("customerId") or persisted_order.get("customer_id") or "") or None,
                chat_id=str(persisted_order.get("chatId") or "") or None,
                assigned_provider_id=str(persisted_order.get("assignedProviderId") or persisted_order.get("partnerId") or "") or None,
                customer_lat=customer_lat,
                customer_lng=customer_lng,
                destination_lat=destination_lat,
                destination_lng=destination_lng,
                updated_at=str(persisted_order.get("updatedAt") or ""),
                payload=persisted_order,
            )
        )
        _insert_order_events(connection, persisted_order)
        all_rows = connection.execute(
            select(dispatch_offers.c.payload)
            .where(dispatch_offers.c.order_id == order_id)
            .order_by(dispatch_offers.c.created_at)
        ).all()
    return persisted_order, [_json_safe_copy(row[0]) for row in all_rows]


def _offer_row_values(offer: dict[str, Any]) -> dict[str, Any]:
    payload = _json_safe_copy(offer)
    return {
        "id": str(payload.get("id") or "").strip(),
        "order_id": str(payload.get("orderId") or "").strip(),
        "provider_id": str(payload.get("providerId") or "").strip(),
        "status": str(payload.get("status") or "pending"),
        "distance_km": float(payload.get("distanceKm")) if payload.get("distanceKm") is not None else None,
        "created_at": str(payload.get("createdAt") or ""),
        "expires_at": str(payload.get("expiresAt") or ""),
        "responded_at": str(payload.get("respondedAt") or ""),
        "payload": payload,
    }


def sql_upsert_offer(offer: dict[str, Any]) -> dict[str, Any]:
    """Insert or update a single dispatch offer without rewriting the offers table."""
    values = _offer_row_values(offer)
    offer_id = values["id"]
    if not offer_id or not values["order_id"] or not values["provider_id"]:
        raise ValueError("offer id, orderId and providerId are required")
    with get_engine().begin() as connection:
        existing = connection.execute(select(dispatch_offers.c.id).where(dispatch_offers.c.id == offer_id)).first()
        if existing:
            connection.execute(
                update(dispatch_offers)
                .where(dispatch_offers.c.id == offer_id)
                .values(**{key: value for key, value in values.items() if key != "id"})
            )
        else:
            connection.execute(insert(dispatch_offers).values(**values))
    return values["payload"]


def sql_insert_offers(offers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Insert new offer rows only (used by wave dispatch)."""
    if not offers:
        return []
    persisted: list[dict[str, Any]] = []
    with get_engine().begin() as connection:
        for offer in offers:
            values = _offer_row_values(offer)
            if not values["id"] or not values["order_id"] or not values["provider_id"]:
                raise ValueError("offer id, orderId and providerId are required")
            connection.execute(insert(dispatch_offers).values(**values))
            persisted.append(values["payload"])
    return persisted


def sql_expire_pending_offers(
    *, order_id: str | None = None, now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Serialize expiry with acceptance: order first, then its pending offers."""
    engine = get_engine()
    now_dt = now or datetime.now(timezone.utc).replace(tzinfo=None)
    now_iso = f"{now_dt.isoformat(timespec='seconds')}Z"
    changed: list[dict[str, Any]] = []
    with engine.begin() as connection:
        query = select(dispatch_offers.c.order_id).where(dispatch_offers.c.status == "pending")
        if order_id:
            query = query.where(dispatch_offers.c.order_id == str(order_id))
        ids = list(connection.execute(query.distinct().order_by(dispatch_offers.c.order_id)).scalars())
        for wanted in ids:
            order_row = connection.execute(_for_update(
                select(orders.c.status, orders.c.payload).where(orders.c.id == wanted), engine,
            )).mappings().first()
            rows = connection.execute(_for_update(select(dispatch_offers).where(
                dispatch_offers.c.order_id == wanted, dispatch_offers.c.status == "pending"
            ).order_by(dispatch_offers.c.id), engine)).mappings().all()
            order_status = str(order_row["status"] or "") if order_row else ""
            order_payload = _json_object(order_row["payload"]) if order_row else None
            order_changed = False
            for row in rows:
                expires_at = _parse_iso(row["expires_at"])
                if order_status in {"", "cancelled"}:
                    new_status = "cancelled"
                elif order_status != "searching":
                    new_status = "lost"
                elif expires_at and now_dt >= expires_at:
                    new_status = "expired"
                else:
                    continue
                payload = _json_object(row["payload"])
                payload.update(status=new_status, respondedAt=now_iso)
                connection.execute(update(dispatch_offers).where(
                    dispatch_offers.c.id == row["id"], dispatch_offers.c.status == "pending"
                ).values(status=new_status, responded_at=now_iso, payload=payload))
                if new_status == "expired" and order_payload is not None:
                    _append_event(order_payload, "OFFER_EXPIRED", now_iso,
                        {"offerId": row["id"], "providerId": row["provider_id"]})
                    order_changed = True
                changed.append(payload)
            if order_changed:
                order_payload["updatedAt"] = now_iso
                connection.execute(update(orders).where(orders.c.id == wanted)
                    .values(payload=order_payload, updated_at=now_iso))
                _insert_order_events(connection, order_payload)
    return changed


def sql_decline_offer(offer_id: str, provider_id: str, now: datetime | None = None) -> dict[str, Any]:
    """Mark one pending offer declined and append an order event — no full-table rewrite."""
    now_dt = now or datetime.now(timezone.utc).replace(tzinfo=None)
    now_iso = f"{now_dt.isoformat(timespec='seconds')}Z"
    with _locked_transaction() as connection:
        # Cancellation/acceptance lock order first, then offers. Match that order.
        lookup = connection.execute(select(dispatch_offers.c.order_id, dispatch_offers.c.provider_id)
            .where(dispatch_offers.c.id == str(offer_id))).first()
        if lookup is None or str(lookup.provider_id) != str(provider_id):
            raise SqlDispatchConflict("OFFER_NOT_FOUND", "Offer was not found.")
        locked_order_id = str(lookup.order_id)
        locked_order = connection.execute(_for_update(
            select(orders.c.id).where(orders.c.id == locked_order_id), connection.engine,
        )).first()
        if locked_order is None:
            raise SqlDispatchConflict("ORDER_NOT_FOUND", "Order was not found.")
        offer_row = connection.execute(
            _for_update(
                select(
                    dispatch_offers.c.id,
                    dispatch_offers.c.order_id,
                    dispatch_offers.c.provider_id,
                    dispatch_offers.c.status,
                    dispatch_offers.c.payload,
                ).where(dispatch_offers.c.id == str(offer_id)),
                get_engine(),
            )
        ).mappings().first()
        if offer_row is None or str(offer_row["provider_id"]) != str(provider_id):
            raise SqlDispatchConflict("OFFER_NOT_FOUND", "Offer was not found.")
        if str(offer_row["order_id"]) != locked_order_id:
            raise SqlDispatchConflict("ORDER_CHANGED", "Offer changed concurrently. Refresh and retry.")
        if str(offer_row["status"]) != "pending":
            raise SqlDispatchConflict(str(offer_row["status"]), f"Offer status is {offer_row['status']}.")

        offer_payload = _json_safe_copy(offer_row["payload"] if isinstance(offer_row["payload"], dict) else {})
        offer_payload["status"] = "declined"
        offer_payload["respondedAt"] = now_iso
        connection.execute(
            update(dispatch_offers)
            .where(dispatch_offers.c.id == str(offer_id))
            .values(status="declined", responded_at=now_iso, payload=offer_payload)
        )

        order_id = str(offer_row["order_id"])
        order_row = connection.execute(
            select(orders.c.payload).where(orders.c.id == order_id)
        ).first()
        if order_row is not None and isinstance(order_row[0], dict):
            order_payload = _json_safe_copy(order_row[0])
            _append_event(
                order_payload,
                "OFFER_DECLINED",
                now_iso,
                {"offerId": offer_id, "providerId": provider_id},
            )
            connection.execute(
                update(orders)
                .where(orders.c.id == order_id)
                .values(payload=order_payload, updated_at=now_iso)
            )
            _insert_order_events(connection, order_payload)

    return offer_payload


def sql_map_providers(
    *,
    bbox: tuple[float, float, float, float] | None = None,
    kind: str | None = None,
    status_keys: set[str] | None = None,
    verification_status: str | None = None,
    service: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    """Filtered provider rows for the public map — SQL/PostGIS where possible."""
    capped = max(1, min(int(limit or 500), 2000))
    engine = get_engine()
    with engine.begin() as connection:
        query = (
            select(
                providers.c.id,
                providers.c.name,
                providers.c.rating,
                providers.c.capabilities,
                providers.c.verification_status,
                providers.c.service_radius_km,
                providers.c.payload.label("provider_payload"),
                provider_presence.c.status,
                provider_presence.c.lat,
                provider_presence.c.lng,
                provider_presence.c.eta_minutes,
                provider_presence.c.payload.label("presence_payload"),
            )
            .select_from(providers.outerjoin(provider_presence, providers.c.id == provider_presence.c.provider_id))
        )
        if kind:
            query = query.where(providers.c.provider_kind == str(kind).strip().lower())
        if service:
            query = query.where(providers.c.capabilities.like(f"%|{str(service).strip().lower()}|%"))
        if status_keys:
            query = query.where(provider_presence.c.status.in_(sorted(status_keys)))
        if verification_status:
            query = query.where(providers.c.verification_status == verification_status)
        if bbox is not None:
            min_lng, min_lat, max_lng, max_lat = bbox
            if engine.dialect.name == "postgresql":
                query = query.where(text("""
                    ST_Intersects(
                        ST_SetSRID(ST_MakePoint(provider_presence.lng, provider_presence.lat), 4326),
                        ST_MakeEnvelope(:map_min_lng, :map_min_lat, :map_max_lng, :map_max_lat, 4326)
                    )
                """)).params(
                    map_min_lng=min_lng,
                    map_min_lat=min_lat,
                    map_max_lng=max_lng,
                    map_max_lat=max_lat,
                )
            else:
                query = query.where(
                    provider_presence.c.lat.is_not(None),
                    provider_presence.c.lng.is_not(None),
                    provider_presence.c.lat >= min_lat,
                    provider_presence.c.lat <= max_lat,
                    provider_presence.c.lng >= min_lng,
                    provider_presence.c.lng <= max_lng,
                )
        query = query.order_by(providers.c.id).limit(capped)
        rows = connection.execute(query).mappings().all()

    results: list[dict[str, Any]] = []
    for row in rows:
        merged = _merge_provider_payload(row["provider_payload"], row["presence_payload"])
        if row["lat"] is not None and row["lng"] is not None:
            merged["location"] = {"lat": float(row["lat"]), "lng": float(row["lng"])}
        if row["status"]:
            merged["status"] = row["status"]
        if row["eta_minutes"] is not None:
            merged["etaMinutes"] = row["eta_minutes"]
        if row["rating"] is not None:
            merged["rating"] = row["rating"]
        if row["verification_status"]:
            merged["verificationStatus"] = row["verification_status"]
        if row["service_radius_km"] is not None:
            merged["serviceRadiusKm"] = row["service_radius_km"]
        results.append(merged)
        if len(results) >= capped:
            break
    return results


def sql_customers_by_phone_lookup(lookup: str) -> list[dict[str, Any]]:
    key = str(lookup or "").strip()
    if not key:
        return []
    engine = get_engine()
    with engine.begin() as connection:
        rows = connection.execute(
            select(customers.c.payload).where(customers.c.phone_lookup == key)
        ).all()
    return [_json_safe_copy(row[0]) for row in rows]


def sql_providers_by_phone_lookup(lookup: str) -> list[dict[str, Any]]:
    key = str(lookup or "").strip()
    if not key:
        return []
    engine = get_engine()
    with engine.begin() as connection:
        rows = connection.execute(
            select(
                providers.c.payload.label("provider_payload"),
                provider_presence.c.payload.label("presence_payload"),
            )
            .select_from(providers.outerjoin(provider_presence, providers.c.id == provider_presence.c.provider_id))
            .where(providers.c.phone_lookup == key)
        ).mappings().all()
    return [
        _merge_provider_payload(row["provider_payload"], row["presence_payload"])
        for row in rows
    ]


def sql_orders_for_provider(provider_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    wanted = str(provider_id or "").strip()
    if not wanted:
        return []
    capped = max(1, min(int(limit or 50), 200))
    engine = get_engine()
    with engine.begin() as connection:
        rows = connection.execute(
            select(orders.c.payload)
            .where(orders.c.assigned_provider_id == wanted)
            .order_by(orders.c.updated_at.desc())
            .limit(capped)
        ).all()
    return [_json_safe_copy(row[0]) for row in rows]


def sql_pending_offers_for_provider(provider_id: str) -> list[dict[str, Any]]:
    """Pending offers for a provider whose order is still searching and unassigned."""
    wanted = str(provider_id or "").strip()
    if not wanted:
        return []
    engine = get_engine()
    with engine.begin() as connection:
        rows = connection.execute(
            select(
                dispatch_offers.c.payload.label("offer_payload"),
                orders.c.payload.label("order_payload"),
            )
            .select_from(
                dispatch_offers.join(orders, dispatch_offers.c.order_id == orders.c.id)
            )
            .where(dispatch_offers.c.provider_id == wanted)
            .where(dispatch_offers.c.status == "pending")
            .where(orders.c.status == "searching")
            .where((orders.c.assigned_provider_id.is_(None)) | (orders.c.assigned_provider_id == ""))
            .order_by(dispatch_offers.c.created_at.desc())
        ).mappings().all()
    results: list[dict[str, Any]] = []
    for row in rows:
        offer = _json_safe_copy(row["offer_payload"] if isinstance(row["offer_payload"], dict) else {})
        order = _json_safe_copy(row["order_payload"] if isinstance(row["order_payload"], dict) else {})
        offer["order"] = order
        results.append(offer)
    return results


def _load_legacy_collection(name: str) -> tuple[bool, Any]:
    engine = get_engine()
    with engine.begin() as connection:
        row = connection.execute(
            select(runtime_collections.c.payload).where(runtime_collections.c.name == name)
        ).first()

    if row is None:
        return False, None
    return True, _json_safe_copy(row[0])


def load_collection(name: str) -> tuple[bool, Any]:
    if name == "orders":
        found, payload = _load_payload_list(orders, orders.c.created_at)
    elif name == "offers":
        found, payload = _load_payload_list(dispatch_offers, dispatch_offers.c.created_at)
    elif name == "providers":
        found, payload = _load_providers_with_presence()
    elif name == "customers":
        found, payload = _load_payload_list(customers, customers.c.id)
    elif name == "telegram_sessions":
        engine = get_engine()
        with engine.begin() as connection:
            rows = connection.execute(select(sessions.c.chat_id, sessions.c.payload)).all()
        found = bool(rows)
        payload = {str(row.chat_id): _json_safe_copy(row.payload) for row in rows}
    else:
        return _load_legacy_collection(name)

    if found:
        return True, payload
    return _load_legacy_collection(name)


def sql_candidate_providers_for_order(
    order_id: str,
    service: str,
    already_offered_provider_ids: set[str] | None,
    max_radius_km: float,
    ttl_seconds: int,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    engine = get_engine()
    checked_at = now or datetime.now(timezone.utc).replace(tzinfo=None)
    threshold_iso = f"{(checked_at - timedelta(seconds=ttl_seconds)).isoformat(timespec='seconds')}Z"
    offered_ids = {str(item) for item in (already_offered_provider_ids or set())}

    if engine.dialect.name == "postgresql":
        return _postgres_candidate_providers(order_id, service, offered_ids, max_radius_km, threshold_iso)
    return _portable_candidate_providers(order_id, service, offered_ids, max_radius_km, threshold_iso)


def sql_accept_offer(
    offer_id: str,
    provider_id: str,
    proposed_price: float | None = None,
    price_note: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    engine = get_engine()
    now_dt = now or datetime.now(timezone.utc).replace(tzinfo=None)
    now_iso = f"{now_dt.isoformat(timespec='seconds')}Z"

    with _locked_transaction() as connection:
        # Lock the shared order before offer rows so competing accept attempts use one lock order.
        offer_lookup = connection.execute(
            select(
                dispatch_offers.c.id,
                dispatch_offers.c.order_id,
                dispatch_offers.c.provider_id,
                dispatch_offers.c.status,
                dispatch_offers.c.payload,
            ).where(dispatch_offers.c.id == str(offer_id))
        ).mappings().first()

        if offer_lookup is None or str(offer_lookup["provider_id"]) != str(provider_id):
            raise SqlDispatchConflict("OFFER_NOT_FOUND", "Offer was not found.")

        order_row = connection.execute(
            _for_update(
                select(
                    orders.c.id,
                    orders.c.status,
                    orders.c.payload,
                ).where(orders.c.id == str(offer_lookup["order_id"])),
                engine,
            )
        ).mappings().first()
        if order_row is None:
            offer = _json_object(offer_lookup["payload"])
            offer["status"] = "lost"
            offer["respondedAt"] = now_iso
            connection.execute(
                update(dispatch_offers)
                .where(dispatch_offers.c.id == str(offer_id))
                .values(status="lost", responded_at=now_iso, payload=offer)
            )
            raise SqlDispatchConflict("ORDER_NOT_FOUND", "Order was not found.")

        if str(order_row["status"] or "") != "searching":
            offer = _json_object(offer_lookup["payload"])
            offer["status"] = "lost"
            offer["respondedAt"] = now_iso
            connection.execute(
                update(dispatch_offers)
                .where(dispatch_offers.c.id == str(offer_id))
                .values(status="lost", responded_at=now_iso, payload=offer)
            )
            raise SqlDispatchConflict("ORDER_ALREADY_ACCEPTED", "Order has already been accepted by another provider.")

        offer_row = connection.execute(
            _for_update(
                select(
                    dispatch_offers.c.id,
                    dispatch_offers.c.order_id,
                    dispatch_offers.c.provider_id,
                    dispatch_offers.c.status,
                    dispatch_offers.c.payload,
                ).where(dispatch_offers.c.id == str(offer_id)),
                engine,
            )
        ).mappings().first()

        if offer_row is None or str(offer_row["provider_id"]) != str(provider_id):
            raise SqlDispatchConflict("OFFER_NOT_FOUND", "Offer was not found.")

        offer = _json_object(offer_row["payload"])
        offer_status = str(offer_row["status"] or offer.get("status") or "")
        if offer_status != "pending":
            raise _offer_error_for_status(offer_status)

        expires_at = _parse_iso(offer.get("expiresAt"))
        if expires_at is not None and expires_at <= now_dt:
            offer["status"] = "expired"
            offer["respondedAt"] = now_iso
            connection.execute(
                update(dispatch_offers)
                .where(dispatch_offers.c.id == str(offer_id))
                .values(status="expired", responded_at=now_iso, payload=offer)
            )
            raise SqlDispatchConflict("OFFER_EXPIRED", "Offer has expired.")

        provider = _locked_provider(connection, str(provider_id))
        if provider is None:
            raise SqlDispatchConflict("PROVIDER_NOT_FOUND", "Provider was not found.")
        if not provider_can_take_orders(provider):
            raise SqlDispatchConflict("PROVIDER_NOT_VERIFIED", "Provider verification is not approved.")
        if provider.get("assignedOrderId") or provider.get("status") == "busy":
            raise SqlDispatchConflict("PROVIDER_BUSY", "Provider already has an active order.")
        from bot.order_store import ACTIVE_ORDER_STATUSES
        active_assignment = connection.execute(select(orders.c.id).where(
            orders.c.assigned_provider_id == str(provider_id), orders.c.status.in_(ACTIVE_ORDER_STATUSES),
        ).limit(1)).first()
        if active_assignment:
            raise SqlDispatchConflict("PROVIDER_BUSY", "Provider already has an active order.")
        from bot.order_store import _provider_is_recent
        if provider.get("status") != "online" or not _provider_is_recent(provider, now_dt):
            raise SqlDispatchConflict("PROVIDER_OFFLINE", "Provider must be online to accept an offer.")

        if proposed_price is None or proposed_price <= 0:
            raise SqlDispatchConflict("PRICE_REQUIRED", "Partner must specify proposed price when accepting.")

        order = _json_object(order_row["payload"])
        accepted_offer = _json_object(offer)

        accepted_offer["status"] = "accepted"
        accepted_offer["respondedAt"] = now_iso
        accepted_offer["proposedPrice"] = proposed_price
        if price_note:
            accepted_offer["priceNote"] = price_note
        order["status"] = "accepted"
        order["assignedProviderId"] = str(provider_id)
        order["partnerId"] = str(provider_id)
        order["assignedOfferId"] = str(offer_id)
        order["partnerProposedPrice"] = proposed_price
        order["partnerPriceNote"] = price_note
        order["acceptedAt"] = now_iso
        order["assignedProvider"] = {
            "id": provider.get("id"),
            "name": provider.get("name"),
            "rating": provider.get("rating"),
            "vehicle": provider.get("vehicle"),
            "plate": provider.get("plate"),
            "phone": provider.get("phone"),
            "telegram": None,  # resolved from the linked Telegram identity on read
            "location": provider.get("location"),
            "verificationStatus": provider.get("verificationStatus"),
            "trustedBadges": provider.get("trustedBadges"),
            "distanceKm": accepted_offer.get("distanceKm"),
            "etaMinutes": accepted_offer.get("etaMinutes") or max(2, math.ceil(float(accepted_offer.get("distanceKm") or 0) * 4)),
            "etaSource": accepted_offer.get("etaSource", "approximate"),
            "roadDistanceKm": accepted_offer.get("roadDistanceKm"),
        }
        if provider.get("name"):
            order["providerName"] = provider.get("name")
        order["dispatchState"] = "ACCEPTED"
        order["updatedAt"] = now_iso
        history = order.get("statusHistory") if isinstance(order.get("statusHistory"), list) else []
        history.append({"status": "accepted", "at": now_iso})
        order["statusHistory"] = history
        _append_event(order, "OFFER_ACCEPTED", now_iso, {"offerId": str(offer_id), "providerId": str(provider_id), "proposedPrice": proposed_price})
        _append_event(order, "PROVIDER_ASSIGNED", now_iso, {"providerId": str(provider_id)})

        order_update = connection.execute(
            update(orders)
            .where(orders.c.id == str(order.get("id")), orders.c.status == "searching")
            .values(
                status="accepted",
                assigned_provider_id=str(provider_id),
                updated_at=now_iso,
                payload=order,
            )
        )
        if order_update.rowcount != 1:
            raise SqlDispatchConflict("ORDER_ALREADY_ACCEPTED", "Order has already been accepted by another provider.")

        connection.execute(
            update(dispatch_offers)
            .where(dispatch_offers.c.id == str(offer_id), dispatch_offers.c.status == "pending")
            .values(status="accepted", responded_at=now_iso, payload=accepted_offer)
        )

        other_offer_rows = connection.execute(
            select(dispatch_offers.c.id, dispatch_offers.c.payload)
            .where(
                dispatch_offers.c.order_id == str(order.get("id")),
                dispatch_offers.c.id != str(offer_id),
                dispatch_offers.c.status == "pending",
            )
        ).mappings().all()
        for other_row in other_offer_rows:
            other_offer = _json_object(other_row["payload"])
            other_offer["status"] = "lost"
            other_offer["respondedAt"] = now_iso
            connection.execute(
                update(dispatch_offers)
                .where(dispatch_offers.c.id == str(other_row["id"]))
                .values(status="lost", responded_at=now_iso, payload=other_offer)
            )

        provider["status"] = "busy"
        provider["assignedOrderId"] = str(order.get("id"))
        provider["updatedAt"] = now_iso
        provider["lastSeenAt"] = now_iso
        provider_presence_payload = {
            "status": "busy",
            "location": provider.get("location"),
            "etaMinutes": provider.get("etaMinutes"),
            "assignedOrderId": str(order.get("id")),
            "lastSeenAt": now_iso,
            "lastLocationAt": provider.get("lastLocationAt"),
            "updatedAt": now_iso,
        }
        connection.execute(
            update(providers)
            .where(providers.c.id == str(provider_id))
            .values(updated_at=now_iso, payload=provider)
        )
        connection.execute(
            update(provider_presence)
            .where(provider_presence.c.provider_id == str(provider_id))
            .values(
                status="busy",
                assigned_order_id=str(order.get("id")),
                last_seen_at=now_iso,
                updated_at=now_iso,
                payload=provider_presence_payload,
            )
        )

        _insert_order_events(connection, order)
        order_offers = [
            _json_object(row.payload)
            for row in connection.execute(
                select(dispatch_offers.c.payload)
                .where(dispatch_offers.c.order_id == str(order.get("id")))
                .order_by(dispatch_offers.c.created_at)
            )
        ]

    order_with_offers = dict(order)
    order_with_offers["offers"] = order_offers
    return {"offer": accepted_offer, "order": order_with_offers, "provider": provider}


def _postgres_candidate_providers(order_id, service, offered_ids, max_radius_km, threshold_iso):
    from bot.geo_search import _postgres_candidate_providers as query_candidates
    return query_candidates(order_id, service, offered_ids, max_radius_km, threshold_iso)


def _portable_candidate_providers(
    order_id: str,
    service: str,
    offered_ids: set[str],
    max_radius_km: float,
    threshold_iso: str,
) -> list[dict[str, Any]]:
    engine = get_engine()
    with engine.begin() as connection:
        order_row = connection.execute(
            select(orders.c.customer_lat, orders.c.customer_lng).where(orders.c.id == str(order_id))
        ).mappings().first()
        if order_row is None or order_row["customer_lat"] is None or order_row["customer_lng"] is None:
            return []

        query = (
            select(
                providers.c.payload.label("provider_payload"),
                providers.c.service_radius_km,
                provider_presence.c.payload.label("presence_payload"),
                provider_presence.c.lat,
                provider_presence.c.lng,
            )
            .select_from(providers.join(provider_presence, providers.c.id == provider_presence.c.provider_id))
            .where(
                providers.c.capabilities.like(f"%|{service}|%"),
                provider_presence.c.status == "online",
                provider_presence.c.assigned_order_id.is_(None),
                provider_presence.c.last_seen_at >= threshold_iso,
                provider_presence.c.last_location_at >= threshold_iso,
                provider_presence.c.lat.is_not(None),
                provider_presence.c.lng.is_not(None),
            )
        )
        if offered_ids:
            query = query.where(providers.c.id.not_in(sorted(offered_ids)))
        rows = connection.execute(query).mappings().all()

    pickup = {"lat": float(order_row["customer_lat"]), "lng": float(order_row["customer_lng"])}
    candidates: list[dict[str, Any]] = []
    for row in rows:
        provider_payload = _json_object(row["provider_payload"])
        if not provider_can_take_orders(provider_payload):
            continue
        provider_point = {"lat": float(row["lat"]), "lng": float(row["lng"])}
        distance_km = _haversine_distance_km(pickup, provider_point)
        provider_radius = float(row["service_radius_km"] or 15)
        if distance_km > min(provider_radius, max_radius_km):
            continue
        candidates.append(_merge_provider_payload(row["provider_payload"], row["presence_payload"], distance_km))

    return sorted(candidates, key=lambda provider: (provider["distanceKm"], str(provider["id"])))[:max(8, min(100, int(os.getenv("POMICH_MATCH_CANDIDATE_LIMIT", "32"))))]


def _for_update(statement, engine: Engine):
    return statement.with_for_update() if engine.dialect.name == "postgresql" else statement


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return _json_safe_copy(value if isinstance(value, dict) else {})


def _append_event(order: dict[str, Any], event_type: str, at: str, extra: dict[str, Any] | None = None) -> None:
    events = order.get("dispatchEvents")
    if not isinstance(events, list):
        events = []
    event = {"type": event_type, "at": at}
    if extra:
        event.update(extra)
    events.append(event)
    order["dispatchEvents"] = events


def _insert_order_events(connection, order: dict[str, Any]) -> None:
    from bot.delivery_store import schedule_order_notifications
    from bot.dispatch_jobs import schedule_order_jobs
    schedule_order_notifications(connection, order)
    schedule_order_jobs(connection, order)
    from bot.realtime_broker import notify_order_commit
    notify_order_commit(connection, order)
    events = order.get("dispatchEvents") if isinstance(order.get("dispatchEvents"), list) else []
    for index, event in enumerate(events):
        event_id = f"{order.get('id')}:{index}:{event.get('type')}:{event.get('at')}"[:240]
        exists = connection.execute(select(order_events.c.id).where(order_events.c.id == event_id)).first()
        if exists:
            continue
        connection.execute(
            insert(order_events).values(
                id=event_id,
                order_id=str(order.get("id")),
                event_type=str(event.get("type") or "") or None,
                event_at=str(event.get("at") or "") or None,
                provider_id=str(event.get("providerId") or "") or None,
                offer_id=str(event.get("offerId") or "") or None,
                payload=event,
            )
        )


def save_collection(name: str, payload: Any) -> Any:
    stored_payload = _json_safe_copy(payload)
    engine = get_engine()

    with engine.begin() as connection:
        if name == "orders":
            _save_orders(connection, stored_payload if isinstance(stored_payload, list) else [])
        elif name == "offers":
            _save_offers(connection, stored_payload if isinstance(stored_payload, list) else [])
        elif name == "providers":
            _save_providers(connection, stored_payload if isinstance(stored_payload, list) else [])
        elif name == "customers":
            _save_customers(connection, stored_payload if isinstance(stored_payload, list) else [])
        elif name == "telegram_sessions":
            _save_sessions(connection, stored_payload if isinstance(stored_payload, dict) else {})
        else:
            _save_collection_marker(connection, name, stored_payload)
            return _json_safe_copy(stored_payload)

        _save_collection_marker(connection, name, stored_payload)
    return _json_safe_copy(stored_payload)


def _save_collection_marker(connection, name: str, payload: Any) -> None:
    connection.execute(delete(runtime_collections).where(runtime_collections.c.name == name))
    connection.execute(
        insert(runtime_collections).values(
            name=name,
            payload=payload,
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        )
    )


def _save_orders(connection, order_payloads: list[dict[str, Any]]) -> None:
    connection.execute(delete(order_events))
    connection.execute(delete(orders))
    for order in order_payloads:
        from bot.delivery_store import schedule_order_notifications
        from bot.dispatch_jobs import schedule_order_jobs
        schedule_order_notifications(connection, order)
        schedule_order_jobs(connection, order)
        customer_lat, customer_lng = _point(order.get("customerCoordinates"))
        destination_lat, destination_lng = _point(order.get("destinationCoordinates"))
        connection.execute(
            insert(orders).values(
                id=str(order.get("id")),
                status=str(order.get("status") or "searching"),
                service=str(order.get("service") or "") or None,
                source=str(order.get("source") or "") or None,
                customer_id=str(order.get("customerId") or order.get("customer_id") or "") or None,
                chat_id=str(order.get("chatId") or "") or None,
                assigned_provider_id=str(order.get("assignedProviderId") or order.get("partnerId") or "") or None,
                customer_lat=customer_lat,
                customer_lng=customer_lng,
                destination_lat=destination_lat,
                destination_lng=destination_lng,
                created_at=str(order.get("createdAt") or ""),
                updated_at=str(order.get("updatedAt") or ""),
                payload=order,
            )
        )
        for index, event in enumerate(order.get("dispatchEvents") if isinstance(order.get("dispatchEvents"), list) else []):
            event_id = f"{order.get('id')}:{index}:{event.get('type')}:{event.get('at')}"
            connection.execute(
                insert(order_events).values(
                    id=event_id[:240],
                    order_id=str(order.get("id")),
                    event_type=str(event.get("type") or "") or None,
                    event_at=str(event.get("at") or "") or None,
                    provider_id=str(event.get("providerId") or "") or None,
                    offer_id=str(event.get("offerId") or "") or None,
                    payload=event,
                )
            )


def _save_offers(connection, offer_payloads: list[dict[str, Any]]) -> None:
    connection.execute(delete(dispatch_offers))
    for offer in offer_payloads:
        connection.execute(
            insert(dispatch_offers).values(
                id=str(offer.get("id")),
                order_id=str(offer.get("orderId")),
                provider_id=str(offer.get("providerId")),
                status=str(offer.get("status") or "pending"),
                distance_km=float(offer.get("distanceKm")) if offer.get("distanceKm") is not None else None,
                created_at=str(offer.get("createdAt") or ""),
                expires_at=str(offer.get("expiresAt") or ""),
                responded_at=str(offer.get("respondedAt") or ""),
                payload=offer,
            )
        )


def sql_upsert_provider(provider: dict[str, Any], *, update_location: bool = False) -> dict[str, Any]:
    payload = _json_safe_copy(provider)
    provider_id = str(payload.get("id") or "").strip()
    if not provider_id:
        raise ValueError("provider id is required")

    now_iso = str(payload.get("updatedAt") or payload.get("lastSeenAt") or datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds") + "Z")
    payload["updatedAt"] = now_iso
    with _locked_transaction() as connection:
        current = _locked_provider(connection, provider_id)
        existing = current is not None
        if current is not None:
            # Profile/OTP/rating saves cannot overwrite assignment or heartbeat state.
            # Only the presence patch, acceptance and terminal transaction own these fields.
            for key in ("status", "assignedOrderId", "lastSeenAt", "lastLocationAt"):
                if key == "lastLocationAt" and update_location:
                    continue
                if key in current:
                    payload[key] = current[key]
                else:
                    payload.pop(key, None)
            if not update_location:
                for key in ("location", "etaMinutes"):
                    if key in current:
                        payload[key] = current[key]
            if "ordersCompleted" in current:
                payload["ordersCompleted"] = current["ordersCompleted"]
        has_location_update = isinstance(payload.get("location"), dict)
        location_lat, location_lng = _point(payload.get("location")) if has_location_update else (None, None)
        presence_payload = {key: payload.get(key) for key in (
            "status", "location", "etaMinutes", "assignedOrderId", "lastSeenAt", "lastLocationAt", "updatedAt",
        )}
        from bot.phone_lookup import phone_lookup_key_from_payload

        provider_values = {
            "id": provider_id,
            "name": str(payload.get("name") or "") or None,
            "phone": str(payload.get("phone") or "") or None,
            "phone_lookup": phone_lookup_key_from_payload(payload),
            "telegram": str(payload.get("telegram") or "") or None,
            "vehicle": str(payload.get("vehicle") or "") or None,
            "plate": str(payload.get("plate") or "") or None,
            "provider_kind": str(payload.get("providerKind") or "dispatch").strip().lower() or "dispatch",
            "capabilities": _capability_index(payload.get("specialties")),
            "rating": float(payload.get("rating")) if payload.get("rating") is not None else None,
            "verification_status": str(payload.get("verificationStatus") or "unverified"),
            "service_radius_km": float(payload.get("serviceRadiusKm")) if payload.get("serviceRadiusKm") is not None else None,
            "registered_at": str(payload.get("registeredAt") or ""),
            "updated_at": now_iso,
            "payload": payload,
        }
        if existing:
            connection.execute(
                update(providers)
                .where(providers.c.id == provider_id)
                .values(**{key: value for key, value in provider_values.items() if key != "id"})
            )
        else:
            connection.execute(insert(providers).values(**provider_values))

        presence_values = {
            "provider_id": provider_id,
            "status": str(payload.get("status") or "offline"),
            "eta_minutes": float(payload.get("etaMinutes")) if payload.get("etaMinutes") is not None else None,
            "assigned_order_id": str(payload.get("assignedOrderId") or "") or None,
            "last_seen_at": str(payload.get("lastSeenAt") or ""),
            "last_location_at": str(payload.get("lastLocationAt") or ""),
            "updated_at": now_iso,
            "payload": presence_payload,
        }
        if has_location_update and location_lat is not None and location_lng is not None:
            presence_values["lat"] = location_lat
            presence_values["lng"] = location_lng
        existing_presence = connection.execute(
            select(provider_presence.c.provider_id).where(provider_presence.c.provider_id == provider_id)
        ).first()
        if existing_presence:
            connection.execute(
                update(provider_presence)
                .where(provider_presence.c.provider_id == provider_id)
                .values(**{key: value for key, value in presence_values.items() if key != "provider_id"})
            )
        else:
            insert_values = dict(presence_values)
            insert_values.setdefault("lat", location_lat)
            insert_values.setdefault("lng", location_lng)
            connection.execute(insert(provider_presence).values(**insert_values))

    return payload


def _save_providers(connection, provider_payloads: list[dict[str, Any]]) -> None:
    from bot.phone_lookup import phone_lookup_key_from_payload

    connection.execute(delete(provider_presence))
    connection.execute(delete(providers))
    for provider in provider_payloads:
        location_lat, location_lng = _point(provider.get("location"))
        connection.execute(
            insert(providers).values(
                id=str(provider.get("id")),
                name=str(provider.get("name") or "") or None,
                phone=str(provider.get("phone") or "") or None,
                phone_lookup=phone_lookup_key_from_payload(provider),
                telegram=str(provider.get("telegram") or "") or None,
                vehicle=str(provider.get("vehicle") or "") or None,
                plate=str(provider.get("plate") or "") or None,
                provider_kind=str(provider.get("providerKind") or "dispatch").strip().lower() or "dispatch",
                capabilities=_capability_index(provider.get("specialties")),
                rating=float(provider.get("rating")) if provider.get("rating") is not None else None,
                verification_status=str(provider.get("verificationStatus") or "unverified"),
                service_radius_km=float(provider.get("serviceRadiusKm")) if provider.get("serviceRadiusKm") is not None else None,
                registered_at=str(provider.get("registeredAt") or ""),
                updated_at=str(provider.get("updatedAt") or provider.get("profileUpdatedAt") or ""),
                payload=provider,
            )
        )
        connection.execute(
            insert(provider_presence).values(
                provider_id=str(provider.get("id")),
                status=str(provider.get("status") or "offline"),
                lat=location_lat,
                lng=location_lng,
                eta_minutes=float(provider.get("etaMinutes")) if provider.get("etaMinutes") is not None else None,
                assigned_order_id=str(provider.get("assignedOrderId") or "") or None,
                last_seen_at=str(provider.get("lastSeenAt") or ""),
                last_location_at=str(provider.get("lastLocationAt") or ""),
                updated_at=str(provider.get("updatedAt") or ""),
                payload={
                    "status": provider.get("status") or "offline",
                    "location": provider.get("location"),
                    "etaMinutes": provider.get("etaMinutes"),
                    "assignedOrderId": provider.get("assignedOrderId"),
                    "lastSeenAt": provider.get("lastSeenAt"),
                    "lastLocationAt": provider.get("lastLocationAt"),
                    "updatedAt": provider.get("updatedAt"),
                },
            )
        )


def _customer_column_value(value: Any, max_len: int) -> str | None:
    normalized = str(value or "").strip()
    if not normalized:
        return None
    # Encrypted PII lives in payload JSON only; indexed columns stay plaintext-sized.
    if normalized.startswith("enc:v1:"):
        return None
    return normalized[:max_len]


def _save_customers(connection, customer_payloads: list[dict[str, Any]]) -> None:
    from bot.phone_lookup import phone_lookup_key_from_payload

    connection.execute(delete(customers))
    for customer in customer_payloads:
        connection.execute(
            insert(customers).values(
                id=str(customer.get("id")),
                name=_customer_column_value(customer.get("name"), 180),
                phone=_customer_column_value(customer.get("phone"), 80),
                phone_lookup=phone_lookup_key_from_payload(customer),
                email=_customer_column_value(customer.get("email"), 180),
                telegram=_customer_column_value(customer.get("telegram"), 180),
                city=_customer_column_value(customer.get("city"), 120),
                verification_status=str(customer.get("verificationStatus") or "unverified"),
                created_at=str(customer.get("createdAt") or ""),
                updated_at=str(customer.get("updatedAt") or ""),
                payload=customer,
            )
        )


def _save_sessions(connection, session_payloads: dict[str, dict[str, Any]]) -> None:
    connection.execute(delete(sessions))
    for chat_id, session in session_payloads.items():
        connection.execute(
            insert(sessions).values(
                chat_id=str(chat_id),
                updated_at=str(session.get("updatedAt") or ""),
                payload=session,
            )
        )


def sql_purge_stale_guest_customers(threshold) -> dict[str, Any]:
    """Delete only locked, still-idle guest rows; never replace a customer snapshot."""
    from bot.order_store import _decrypt_customer_record, _profile_is_older_than, is_real_customer_profile
    from sqlalchemy import func
    removed = []
    with _locked_transaction() as connection:
        candidates = connection.execute(_for_update(
            select(customers.c.id, customers.c.payload).where((customers.c.id.like("guest-%")) | (customers.c.id == "customer-web")),
            connection.engine,
        )).all()
        for customer_id, raw in candidates:
            profile = _decrypt_customer_record(_json_safe_copy(raw))
            if is_real_customer_profile(profile) or not _profile_is_older_than(profile, threshold):
                continue
            has_orders = select(orders.c.id).where(orders.c.customer_id == customer_id).exists()
            result = connection.execute(delete(customers).where(customers.c.id == customer_id, ~has_orders))
            if result.rowcount:
                removed.append(customer_id)
        remaining = connection.execute(select(func.count()).select_from(customers)).scalar_one()
    return {"deleted": len(removed), "customerIds": removed, "remaining": remaining}
