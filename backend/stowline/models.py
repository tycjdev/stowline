"""Database tables.

The stock ledger is double-entry: every StockMove takes a quantity of one product (and lot) from one
location to another. Suppliers, customers, adjustments, scrap and goods in transit are "virtual"
locations, so a receipt is a move Supplier -> Receiving and a shipment is Packing -> Customer.
StockQuant holds the current balance per product, location and lot and is only ever changed by
stock.post_move together with the move that explains it.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from stowline.db import Base

QTY = Numeric(18, 4)
MONEY = Numeric(18, 4)

ROLES = ("admin", "warehouse", "purchasing", "sales", "viewer")
TRACKING = ("none", "lot", "serial")
COSTING = ("fifo", "average")
# Where a location sits in the flow. internal ones hold stock; the rest are virtual (double-entry partners).
LOCATION_USAGE = ("internal", "supplier", "customer", "adjustment", "scrap", "transit")
# What an internal location is used for inside a warehouse.
LOCATION_ROLE = ("receiving", "storage", "picking", "packing", "shipping", "quarantine")
OPERATION_KINDS = ("receipt", "transfer", "adjustment", "issue", "scrap", "count", "pick", "pack", "shipment", "return")
TAX_KINDS = ("standard", "reduced", "zero", "exempt", "reverse_charge")
INCOTERMS = ("EXW", "FCA", "CPT", "CIP", "DAP", "DPU", "DDP", "FAS", "FOB", "CFR", "CIF")


def now() -> datetime:
    return datetime.now(UTC)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


# ---------------------------------------------------------------- people, settings, audit


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20))
    password_hash: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Optional: limit warehouse staff to some warehouses (empty = all). Used from v2 on.
    warehouse_ids: Mapped[list] = mapped_column(JSON, default=list)
    is_api: Mapped[bool] = mapped_column(Boolean, default=False)  # the identity of an API key
    __table_args__ = (CheckConstraint(f"role IN {ROLES}", name="ck_users_role"),)


class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    user: Mapped[User] = relationship(lazy="joined")


class AppSettings(Base):
    """One row (id=1) of company-wide settings."""

    __tablename__ = "app_settings"
    id: Mapped[int] = mapped_column(primary_key=True, default=1)
    company_name: Mapped[str] = mapped_column(String(120), default="My Company")
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    default_costing: Mapped[str] = mapped_column(String(10), default="fifo")
    expiry_warning_days: Mapped[int] = mapped_column(Integer, default=60)
    gs1_company_prefix: Mapped[str | None] = mapped_column(String(12))
    # Company identity printed on documents
    country: Mapped[str | None] = mapped_column(String(2))
    legal_name: Mapped[str | None] = mapped_column(String(200))
    address: Mapped[str] = mapped_column(Text, default="")
    phone: Mapped[str | None] = mapped_column(String(60))
    email: Mapped[str | None] = mapped_column(String(254))
    website: Mapped[str | None] = mapped_column(String(200))
    tax_id_label: Mapped[str] = mapped_column(String(30), default="Tax ID")
    tax_id: Mapped[str | None] = mapped_column(String(40))
    tax_label: Mapped[str] = mapped_column(String(30), default="Tax")  # VAT, GST, Sales tax...
    prices_include_tax: Mapped[bool] = mapped_column(Boolean, default=False)
    locale: Mapped[str] = mapped_column(String(10), default="en-US")  # number format
    date_format: Mapped[str] = mapped_column(String(12), default="YYYY-MM-DD")
    brand_color: Mapped[str] = mapped_column(String(7), default="#0b6e8a")
    logo_data: Mapped[str | None] = mapped_column(Text)  # data: URL of a small PNG or JPEG
    doc_footer: Mapped[str] = mapped_column(Text, default="")
    payment_terms_days: Mapped[int] = mapped_column(Integer, default=30)
    bank_details: Mapped[str] = mapped_column(Text, default="")
    po_approval_limit: Mapped[Decimal | None] = mapped_column(MONEY)  # POs above this (base currency) need an admin
    match_qty_tolerance_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    match_price_tolerance_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=1)
    setup_done: Mapped[bool] = mapped_column(Boolean, default=False)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    user_name: Mapped[str | None] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(40))  # create, update, delete, post, login, ...
    entity: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str | None] = mapped_column(String(40))
    summary: Mapped[str] = mapped_column(String(300))
    changes: Mapped[dict | None] = mapped_column(JSON)
    ip: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (Index("ix_audit_entity", "entity", "entity_id"),)


class Sequence(Base):
    """Document numbering, e.g. MNL/IN/00012."""

    __tablename__ = "sequences"
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    next_value: Mapped[int] = mapped_column(Integer, default=1)


# ---------------------------------------------------------------- catalogue


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))


class Uom(Base):
    """Base units of measure (piece, kg, litre...). Packagings convert to them per product."""

    __tablename__ = "uoms"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)  # UN/ECE Rec 20 where one exists (H87, KGM, LTR, MTR)
    name: Mapped[str] = mapped_column(String(40))
    symbol: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(10), default="count")  # count, weight, volume, length
    decimals: Mapped[int] = mapped_column(Integer, default=0)  # how many decimals a quantity may have


class Product(TimestampMixin, Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    uom_id: Mapped[int] = mapped_column(ForeignKey("uoms.id"))
    gtin: Mapped[str | None] = mapped_column(String(14), unique=True)  # GS1 GTIN of the base unit
    barcode: Mapped[str | None] = mapped_column(String(64), unique=True)  # any other code printed on the item
    tracking: Mapped[str] = mapped_column(String(10), default="none")
    track_expiry: Mapped[bool] = mapped_column(Boolean, default=False)
    shelf_life_days: Mapped[int | None] = mapped_column(Integer)
    costing_method: Mapped[str] = mapped_column(String(10), default="fifo")
    avg_cost: Mapped[Decimal] = mapped_column(MONEY, default=0)  # moving weighted average (kept for every product)
    standard_cost: Mapped[Decimal | None] = mapped_column(MONEY)  # cost to use when receiving without one
    sale_price: Mapped[Decimal | None] = mapped_column(MONEY)
    reorder_point: Mapped[Decimal | None] = mapped_column(QTY)  # company-wide minimum
    reorder_qty: Mapped[Decimal | None] = mapped_column(QTY)
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 3))
    length_cm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    width_cm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    height_cm: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    hs_code: Mapped[str | None] = mapped_column(String(12))  # customs tariff code
    sales_tax_id: Mapped[int | None] = mapped_column(ForeignKey("taxes.id", ondelete="SET NULL"))
    purchase_tax_id: Mapped[int | None] = mapped_column(ForeignKey("taxes.id", ondelete="SET NULL"))
    country_of_origin: Mapped[str | None] = mapped_column(String(2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    uom: Mapped[Uom] = relationship(lazy="joined")
    category: Mapped[Category | None] = relationship(lazy="joined")
    packagings: Mapped[list["Packaging"]] = relationship(
        back_populates="product", cascade="all, delete-orphan", order_by="Packaging.qty", lazy="selectin"
    )
    __table_args__ = (
        CheckConstraint(f"tracking IN {TRACKING}", name="ck_products_tracking"),
        CheckConstraint(f"costing_method IN {COSTING}", name="ck_products_costing"),
    )


class Packaging(Base):
    """A pack of the product, e.g. Box of 12 = 12 pieces, with its own GTIN (GS1 packaging hierarchy)."""

    __tablename__ = "packagings"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    qty: Mapped[Decimal] = mapped_column(QTY)  # in the product's base unit
    gtin: Mapped[str | None] = mapped_column(String(14), unique=True)
    product: Mapped[Product] = relationship(back_populates="packagings")
    __table_args__ = (CheckConstraint("qty > 0", name="ck_packagings_qty"),)


# ---------------------------------------------------------------- places


class Warehouse(TimestampMixin, Base):
    __tablename__ = "warehouses"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(Text, default="")
    city: Mapped[str] = mapped_column(String(80), default="")
    country: Mapped[str] = mapped_column(String(2), default="US")
    gln: Mapped[str | None] = mapped_column(String(13))  # GS1 Global Location Number
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Location(Base):
    __tablename__ = "locations"
    id: Mapped[int] = mapped_column(primary_key=True)
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouses.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))  # e.g. A-01-02-B
    name: Mapped[str] = mapped_column(String(120), default="")
    usage: Mapped[str] = mapped_column(String(12), default="internal")
    role: Mapped[str | None] = mapped_column(String(12))  # for internal locations
    zone: Mapped[str | None] = mapped_column(String(20))
    barcode: Mapped[str] = mapped_column(String(64), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    max_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    pick_sequence: Mapped[int | None] = mapped_column(Integer)  # walking order for pick routes
    warehouse: Mapped[Warehouse | None] = relationship(lazy="joined")
    __table_args__ = (
        UniqueConstraint("warehouse_id", "code", name="uq_locations_wh_code"),
        CheckConstraint(f"usage IN {LOCATION_USAGE}", name="ck_locations_usage"),
    )

    @property
    def full_code(self) -> str:
        return f"{self.warehouse.code}/{self.code}" if self.warehouse else self.code


# ---------------------------------------------------------------- stock


class Lot(Base):
    """A lot/batch or a serial number of one product."""

    __tablename__ = "lots"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    code: Mapped[str] = mapped_column(String(60))
    expiry_date: Mapped[date | None] = mapped_column(Date, index=True)
    production_date: Mapped[date | None] = mapped_column(Date)
    supplier_lot: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("product_id", "code", name="uq_lots_product_code"),)


class StockQuant(Base):
    """On-hand balance of a product (and lot) in one internal location."""

    __tablename__ = "stock_quants"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("lots.id"))
    qty: Mapped[Decimal] = mapped_column(QTY, default=0)
    reserved_qty: Mapped[Decimal] = mapped_column(QTY, default=0)  # held for orders (v2)
    in_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)  # for FIFO picking
    __table_args__ = (
        Index("uq_quants_key", "product_id", "location_id", func.coalesce(lot_id, 0), unique=True),
        CheckConstraint("qty >= 0", name="ck_quants_qty"),
        CheckConstraint("reserved_qty >= 0 AND reserved_qty <= qty", name="ck_quants_reserved"),
    )


class StockOperation(Base):
    """A document grouping moves: a receipt, transfer, adjustment, issue... Numbered per warehouse."""

    __tablename__ = "stock_operations"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    kind: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(12), default="done")  # draft, ready, done, cancelled
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouses.id"))
    partner: Mapped[str | None] = mapped_column(String(120))  # supplier or customer name until v2 links them
    reference: Mapped[str | None] = mapped_column(String(80))  # supplier delivery note, ASN, waybill...
    reason: Mapped[str | None] = mapped_column(String(40))
    note: Mapped[str] = mapped_column(Text, default="")
    dest_warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouses.id"))  # in-transit transfers
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_type: Mapped[str | None] = mapped_column(String(30))  # purchase_order, sales_order, count (v2)
    source_id: Mapped[int | None] = mapped_column(Integer)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    warehouse: Mapped[Warehouse | None] = relationship(foreign_keys=[warehouse_id], lazy="joined")
    dest_warehouse: Mapped[Warehouse | None] = relationship(foreign_keys=[dest_warehouse_id], lazy="joined")
    created_by: Mapped[User | None] = relationship(lazy="joined")
    moves: Mapped[list["StockMove"]] = relationship(back_populates="operation", order_by="StockMove.id")
    __table_args__ = (CheckConstraint(f"kind IN {OPERATION_KINDS}", name="ck_operations_kind"),)


class StockMove(Base):
    """One line of the ledger. Never edited or deleted; mistakes are fixed by a new move."""

    __tablename__ = "stock_moves"
    id: Mapped[int] = mapped_column(primary_key=True)
    operation_id: Mapped[int] = mapped_column(ForeignKey("stock_operations.id"), index=True)
    kind: Mapped[str] = mapped_column(String(12))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("lots.id"), index=True)
    qty: Mapped[Decimal] = mapped_column(QTY)  # base unit, always > 0
    entered_qty: Mapped[Decimal | None] = mapped_column(QTY)  # as typed, in packaging_id's unit
    packaging_id: Mapped[int | None] = mapped_column(ForeignKey("packagings.id", ondelete="SET NULL"))
    from_location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    to_location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    unit_cost: Mapped[Decimal] = mapped_column(MONEY, default=0)
    value: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0)  # +in / -out of stock value, 0 for internal
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    note: Mapped[str | None] = mapped_column(String(300))
    reverses_move_id: Mapped[int | None] = mapped_column(ForeignKey("stock_moves.id"))
    po_line_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_order_lines.id"), index=True)
    so_line_id: Mapped[int | None] = mapped_column(ForeignKey("sales_order_lines.id"), index=True)

    operation: Mapped[StockOperation] = relationship(back_populates="moves")
    product: Mapped[Product] = relationship(lazy="joined")
    lot: Mapped[Lot | None] = relationship(lazy="joined")
    packaging: Mapped[Packaging | None] = relationship(lazy="joined")
    from_location: Mapped[Location] = relationship(foreign_keys=[from_location_id], lazy="joined")
    to_location: Mapped[Location] = relationship(foreign_keys=[to_location_id], lazy="joined")
    created_by: Mapped[User | None] = relationship(lazy="joined")
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_moves_qty"),
        CheckConstraint("from_location_id <> to_location_id", name="ck_moves_locations"),
    )


class CostLayer(Base):
    """FIFO cost layer: one per receipt into stock. Outgoing moves use up the oldest layers first."""

    __tablename__ = "cost_layers"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    move_id: Mapped[int] = mapped_column(ForeignKey("stock_moves.id"))
    qty: Mapped[Decimal] = mapped_column(QTY)
    remaining_qty: Mapped[Decimal] = mapped_column(QTY)
    unit_cost: Mapped[Decimal] = mapped_column(MONEY)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (CheckConstraint("remaining_qty >= 0", name="ck_layers_remaining"),)


class ReorderRule(Base):
    """Min/max for one product in one warehouse."""

    __tablename__ = "reorder_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id", ondelete="CASCADE"))
    min_qty: Mapped[Decimal] = mapped_column(QTY)
    max_qty: Mapped[Decimal] = mapped_column(QTY)
    warehouse: Mapped[Warehouse] = relationship(lazy="joined")
    __table_args__ = (
        UniqueConstraint("product_id", "warehouse_id", name="uq_reorder_product_wh"),
        CheckConstraint("min_qty >= 0 AND max_qty >= min_qty", name="ck_reorder_minmax"),
    )


# ================================================================ money, tax, partners


class Currency(Base):
    """Currencies in use. rate = how much of the base currency one unit of this currency is worth."""

    __tablename__ = "currencies"
    code: Mapped[str] = mapped_column(String(3), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    decimals: Mapped[int] = mapped_column(Integer, default=2)
    rate: Mapped[Decimal] = mapped_column(Numeric(20, 10), default=1)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
    __table_args__ = (CheckConstraint("rate > 0", name="ck_currencies_rate"),)


class Tax(Base):
    __tablename__ = "taxes"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))  # shown on documents, e.g. "VAT 20%"
    rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=0)  # percent
    kind: Mapped[str] = mapped_column(String(16), default="standard")
    applies_to: Mapped[str] = mapped_column(String(10), default="both")  # sales, purchases, both
    is_default_sales: Mapped[bool] = mapped_column(Boolean, default=False)
    is_default_purchases: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(String(200))  # printed under totals, e.g. reverse-charge wording
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (CheckConstraint(f"kind IN {TAX_KINDS}", name="ck_taxes_kind"),
                      CheckConstraint("rate >= 0 AND rate < 100", name="ck_taxes_rate"))


class DocSeries(Base):
    """Numbering per document type: prefix with {YYYY}/{YY}, zero padding, optional yearly restart.
    Numbers are taken inside the posting transaction under a row lock, so they have no gaps."""

    __tablename__ = "doc_series"
    doc_type: Mapped[str] = mapped_column(String(10), primary_key=True)
    prefix: Mapped[str] = mapped_column(String(30))
    padding: Mapped[int] = mapped_column(Integer, default=5)
    next_number: Mapped[int] = mapped_column(Integer, default=1)
    yearly_reset: Mapped[bool] = mapped_column(Boolean, default=False)
    current_year: Mapped[int | None] = mapped_column(Integer)


class Partner(TimestampMixin, Base):
    """A customer, a supplier or both."""

    __tablename__ = "partners"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    is_customer: Mapped[bool] = mapped_column(Boolean, default=False)
    is_supplier: Mapped[bool] = mapped_column(Boolean, default=False)
    tax_id: Mapped[str | None] = mapped_column(String(40))
    contact_name: Mapped[str | None] = mapped_column(String(120))
    email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(60))
    billing_address: Mapped[str] = mapped_column(Text, default="")
    shipping_address: Mapped[str] = mapped_column(Text, default="")
    country: Mapped[str | None] = mapped_column(String(2))
    currency: Mapped[str | None] = mapped_column(ForeignKey("currencies.code"))
    payment_terms_days: Mapped[int | None] = mapped_column(Integer)
    tax_id_default: Mapped[int | None] = mapped_column(ForeignKey("taxes.id", ondelete="SET NULL"))  # e.g. zero-rated export
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    incoterm: Mapped[str | None] = mapped_column(String(3))
    incoterm_place: Mapped[str | None] = mapped_column(String(80))
    credit_limit: Mapped[Decimal | None] = mapped_column(MONEY)
    notes: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Carrier(Base):
    __tablename__ = "carriers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    tracking_url: Mapped[str | None] = mapped_column(String(300))  # with {tracking} where the number goes
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class DocMixin:
    """Common header fields of priced documents (orders, invoices, bills)."""

    currency: Mapped[str] = mapped_column(String(3))
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(20, 10), default=1)  # base per 1 unit of currency
    prices_include_tax: Mapped[bool] = mapped_column(Boolean, default=False)
    subtotal: Mapped[Decimal] = mapped_column(MONEY, default=0)
    tax_total: Mapped[Decimal] = mapped_column(MONEY, default=0)
    total: Mapped[Decimal] = mapped_column(MONEY, default=0)
    notes: Mapped[str] = mapped_column(Text, default="")


class LineMixin:
    description: Mapped[str] = mapped_column(String(300), default="")
    qty: Mapped[Decimal] = mapped_column(QTY)  # in the entered unit (packaging_id) or the base unit
    qty_base: Mapped[Decimal] = mapped_column(QTY)
    unit_price: Mapped[Decimal] = mapped_column(MONEY, default=0)  # per entered unit, document currency
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=0)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=0)
    tax_kind: Mapped[str] = mapped_column(String(16), default="standard")
    tax_name: Mapped[str] = mapped_column(String(60), default="")
    line_subtotal: Mapped[Decimal] = mapped_column(MONEY, default=0)
    line_tax: Mapped[Decimal] = mapped_column(MONEY, default=0)
    line_total: Mapped[Decimal] = mapped_column(MONEY, default=0)


# ================================================================ purchasing

PO_STATUS = ("draft", "to_approve", "approved", "sent", "partial", "received", "closed", "cancelled")


class PurchaseOrder(DocMixin, Base):
    __tablename__ = "purchase_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)
    order_date: Mapped[date] = mapped_column(Date)
    expected_date: Mapped[date | None] = mapped_column(Date)
    supplier_ref: Mapped[str | None] = mapped_column(String(80))
    incoterm: Mapped[str | None] = mapped_column(String(3))
    incoterm_place: Mapped[str | None] = mapped_column(String(80))
    payment_terms_days: Mapped[int | None] = mapped_column(Integer)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supplier: Mapped[Partner] = relationship(lazy="joined")
    warehouse: Mapped[Warehouse] = relationship(lazy="joined")
    lines: Mapped[list["PurchaseOrderLine"]] = relationship(back_populates="order", cascade="all, delete-orphan",
                                                            order_by="PurchaseOrderLine.id", lazy="selectin")
    __table_args__ = (CheckConstraint(f"status IN {PO_STATUS}", name="ck_po_status"),)


class PurchaseOrderLine(LineMixin, Base):
    __tablename__ = "purchase_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    packaging_id: Mapped[int | None] = mapped_column(ForeignKey("packagings.id", ondelete="SET NULL"))
    tax_id: Mapped[int | None] = mapped_column(ForeignKey("taxes.id", ondelete="SET NULL"))
    qty_received: Mapped[Decimal] = mapped_column(QTY, default=0)  # base units
    qty_billed: Mapped[Decimal] = mapped_column(QTY, default=0)  # base units
    qty_returned: Mapped[Decimal] = mapped_column(QTY, default=0)
    order: Mapped[PurchaseOrder] = relationship(back_populates="lines")
    product: Mapped[Product] = relationship(lazy="joined")
    packaging: Mapped[Packaging | None] = relationship(lazy="joined")


BILL_STATUS = ("draft", "posted", "partial", "paid", "cancelled")


class SupplierBill(DocMixin, Base):
    __tablename__ = "supplier_bills"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str | None] = mapped_column(String(30), unique=True)  # given when posted
    supplier_invoice_no: Mapped[str] = mapped_column(String(80))
    supplier_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    purchase_order_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    status: Mapped[str] = mapped_column(String(10), default="draft")
    bill_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    amount_paid: Mapped[Decimal] = mapped_column(MONEY, default=0)
    match_status: Mapped[str] = mapped_column(String(12), default="no_po")  # matched, variance, no_po
    match_notes: Mapped[list] = mapped_column(JSON, default=list)
    on_hold: Mapped[bool] = mapped_column(Boolean, default=False)
    variance_approved_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supplier: Mapped[Partner] = relationship(lazy="joined")
    lines: Mapped[list["SupplierBillLine"]] = relationship(back_populates="bill", cascade="all, delete-orphan",
                                                           order_by="SupplierBillLine.id", lazy="selectin")
    __table_args__ = (UniqueConstraint("supplier_id", "supplier_invoice_no", name="uq_bills_supplier_no"),
                      CheckConstraint(f"status IN {BILL_STATUS}", name="ck_bills_status"))


class SupplierBillLine(LineMixin, Base):
    __tablename__ = "supplier_bill_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    bill_id: Mapped[int] = mapped_column(ForeignKey("supplier_bills.id", ondelete="CASCADE"), index=True)
    po_line_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_order_lines.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    packaging_id: Mapped[int | None] = mapped_column(ForeignKey("packagings.id", ondelete="SET NULL"))
    tax_id: Mapped[int | None] = mapped_column(ForeignKey("taxes.id", ondelete="SET NULL"))
    bill: Mapped[SupplierBill] = relationship(back_populates="lines")
    product: Mapped[Product | None] = relationship(lazy="joined")


class LandedCost(Base):
    """Freight, duty, insurance... spread over the goods of one receipt and added to their cost."""

    __tablename__ = "landed_costs"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    operation_id: Mapped[int] = mapped_column(ForeignKey("stock_operations.id"), index=True)
    description: Mapped[str] = mapped_column(String(200))
    amount: Mapped[Decimal] = mapped_column(MONEY)  # in currency
    currency: Mapped[str] = mapped_column(String(3))
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(20, 10), default=1)
    split_by: Mapped[str] = mapped_column(String(10), default="value")  # value, qty, weight
    allocation: Mapped[list] = mapped_column(JSON, default=list)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


# ================================================================ sales and fulfilment

SO_STATUS = ("draft", "confirmed", "picking", "packed", "partial", "shipped", "closed", "cancelled")


class PickWave(Base):
    __tablename__ = "pick_waves"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str] = mapped_column(String(10), default="open")  # open, done, cancelled
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    warehouse: Mapped[Warehouse] = relationship(lazy="joined")


class SalesOrder(DocMixin, Base):
    __tablename__ = "sales_orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)
    order_date: Mapped[date] = mapped_column(Date)
    requested_date: Mapped[date | None] = mapped_column(Date)
    customer_ref: Mapped[str | None] = mapped_column(String(80))
    ship_to: Mapped[str] = mapped_column(Text, default="")
    incoterm: Mapped[str | None] = mapped_column(String(3))
    incoterm_place: Mapped[str | None] = mapped_column(String(80))
    carrier_id: Mapped[int | None] = mapped_column(ForeignKey("carriers.id", ondelete="SET NULL"))
    payment_terms_days: Mapped[int | None] = mapped_column(Integer)
    wave_id: Mapped[int | None] = mapped_column(ForeignKey("pick_waves.id", ondelete="SET NULL"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    customer: Mapped[Partner] = relationship(lazy="joined")
    warehouse: Mapped[Warehouse] = relationship(lazy="joined")
    carrier: Mapped[Carrier | None] = relationship(lazy="joined")
    lines: Mapped[list["SalesOrderLine"]] = relationship(back_populates="order", cascade="all, delete-orphan",
                                                         order_by="SalesOrderLine.id", lazy="selectin")
    __table_args__ = (CheckConstraint(f"status IN {SO_STATUS}", name="ck_so_status"),)


class SalesOrderLine(LineMixin, Base):
    __tablename__ = "sales_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    packaging_id: Mapped[int | None] = mapped_column(ForeignKey("packagings.id", ondelete="SET NULL"))
    tax_id: Mapped[int | None] = mapped_column(ForeignKey("taxes.id", ondelete="SET NULL"))
    qty_reserved: Mapped[Decimal] = mapped_column(QTY, default=0)
    qty_picked: Mapped[Decimal] = mapped_column(QTY, default=0)  # picked and waiting in packing
    qty_shipped: Mapped[Decimal] = mapped_column(QTY, default=0)
    qty_invoiced: Mapped[Decimal] = mapped_column(QTY, default=0)
    qty_returned: Mapped[Decimal] = mapped_column(QTY, default=0)
    order: Mapped[SalesOrder] = relationship(back_populates="lines")
    product: Mapped[Product] = relationship(lazy="joined")
    packaging: Mapped[Packaging | None] = relationship(lazy="joined")


class Reservation(Base):
    """Stock held for one sales order line at one location and lot (the pick list)."""

    __tablename__ = "reservations"
    id: Mapped[int] = mapped_column(primary_key=True)
    so_line_id: Mapped[int] = mapped_column(ForeignKey("sales_order_lines.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("lots.id"))
    qty: Mapped[Decimal] = mapped_column(QTY)
    location: Mapped[Location] = relationship(lazy="joined")
    lot: Mapped[Lot | None] = relationship(lazy="joined")


SHIP_STATUS = ("packing", "ready", "shipped", "in_transit", "delivered", "failed", "returned", "cancelled")


class Shipment(Base):
    __tablename__ = "shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    sales_order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str] = mapped_column(String(12), default="packing", index=True)
    carrier_id: Mapped[int | None] = mapped_column(ForeignKey("carriers.id", ondelete="SET NULL"))
    service: Mapped[str | None] = mapped_column(String(60))
    tracking_number: Mapped[str | None] = mapped_column(String(80))
    incoterm: Mapped[str | None] = mapped_column(String(3))
    incoterm_place: Mapped[str | None] = mapped_column(String(80))
    ship_to: Mapped[str] = mapped_column(Text, default="")
    shipping_cost: Mapped[Decimal | None] = mapped_column(MONEY)
    operation_id: Mapped[int | None] = mapped_column(ForeignKey("stock_operations.id"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_by: Mapped[str | None] = mapped_column(String(120))
    status_note: Mapped[str | None] = mapped_column(String(300))
    order: Mapped[SalesOrder] = relationship(lazy="joined")
    carrier: Mapped[Carrier | None] = relationship(lazy="joined")
    packages: Mapped[list["Package"]] = relationship(back_populates="shipment", cascade="all, delete-orphan",
                                                     order_by="Package.id", lazy="selectin")
    __table_args__ = (CheckConstraint(f"status IN {SHIP_STATUS}", name="ck_shipments_status"),)


class Package(Base):
    """A carton or pallet, identified by a GS1 SSCC."""

    __tablename__ = "packages"
    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"), index=True)
    sscc: Mapped[str] = mapped_column(String(18), unique=True)
    kind: Mapped[str] = mapped_column(String(10), default="carton")  # carton, pallet
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    length_cm: Mapped[Decimal | None] = mapped_column(Numeric(8, 1))
    width_cm: Mapped[Decimal | None] = mapped_column(Numeric(8, 1))
    height_cm: Mapped[Decimal | None] = mapped_column(Numeric(8, 1))
    shipment: Mapped[Shipment] = relationship(back_populates="packages")
    lines: Mapped[list["PackageLine"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class PackageLine(Base):
    __tablename__ = "package_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    package_id: Mapped[int] = mapped_column(ForeignKey("packages.id", ondelete="CASCADE"), index=True)
    so_line_id: Mapped[int] = mapped_column(ForeignKey("sales_order_lines.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("lots.id"))
    qty: Mapped[Decimal] = mapped_column(QTY)
    product: Mapped[Product] = relationship(lazy="joined")
    lot: Mapped[Lot | None] = relationship(lazy="joined")


# ================================================================ invoicing and payments

INVOICE_STATUS = ("draft", "posted", "partial", "paid", "cancelled")


class Invoice(DocMixin, Base):
    """A sales invoice or a credit note (kind). Numbered when posted, with no gaps; never deleted once posted."""

    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(12), default="invoice")  # invoice, credit_note
    number: Mapped[str | None] = mapped_column(String(30), unique=True)
    status: Mapped[str] = mapped_column(String(10), default="draft", index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    sales_order_id: Mapped[int | None] = mapped_column(ForeignKey("sales_orders.id"), index=True)
    shipment_id: Mapped[int | None] = mapped_column(ForeignKey("shipments.id"))
    credit_for_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"))
    invoice_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    customer_ref: Mapped[str | None] = mapped_column(String(80))
    bill_to: Mapped[str] = mapped_column(Text, default="")
    customer_tax_id: Mapped[str | None] = mapped_column(String(40))
    reason: Mapped[str | None] = mapped_column(String(200))  # credit notes
    amount_paid: Mapped[Decimal] = mapped_column(MONEY, default=0)
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    customer: Mapped[Partner] = relationship(lazy="joined")
    lines: Mapped[list["InvoiceLine"]] = relationship(back_populates="invoice", cascade="all, delete-orphan",
                                                      order_by="InvoiceLine.id", lazy="selectin")
    __table_args__ = (CheckConstraint(f"status IN {INVOICE_STATUS}", name="ck_invoices_status"),
                      CheckConstraint("kind IN ('invoice', 'credit_note')", name="ck_invoices_kind"))


class InvoiceLine(LineMixin, Base):
    __tablename__ = "invoice_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    so_line_id: Mapped[int | None] = mapped_column(ForeignKey("sales_order_lines.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))
    packaging_id: Mapped[int | None] = mapped_column(ForeignKey("packagings.id", ondelete="SET NULL"))
    tax_id: Mapped[int | None] = mapped_column(ForeignKey("taxes.id", ondelete="SET NULL"))
    credit_line_id: Mapped[int | None] = mapped_column(ForeignKey("invoice_lines.id"))  # credit notes: the line credited
    invoice: Mapped[Invoice] = relationship(back_populates="lines")
    product: Mapped[Product | None] = relationship(lazy="joined")


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    direction: Mapped[str] = mapped_column(String(3))  # in (from customers), out (to suppliers)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    payment_date: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3))
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(20, 10), default=1)
    method: Mapped[str] = mapped_column(String(20), default="bank")
    reference: Mapped[str | None] = mapped_column(String(80))
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    voided_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    void_reason: Mapped[str | None] = mapped_column(String(200))
    partner: Mapped[Partner] = relationship(lazy="joined")
    allocations: Mapped[list["PaymentAllocation"]] = relationship(cascade="all, delete-orphan", lazy="selectin")
    __table_args__ = (CheckConstraint("amount > 0", name="ck_payments_amount"),
                      CheckConstraint("direction IN ('in', 'out')", name="ck_payments_direction"))


class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), index=True)
    bill_id: Mapped[int | None] = mapped_column(ForeignKey("supplier_bills.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(MONEY)


# ================================================================ returns and counts


class Return(Base):
    """An RMA: goods coming back from a customer, or going back to a supplier."""

    __tablename__ = "returns"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    kind: Mapped[str] = mapped_column(String(10))  # customer, supplier
    status: Mapped[str] = mapped_column(String(10), default="open")  # open, done, cancelled
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"))
    sales_order_id: Mapped[int | None] = mapped_column(ForeignKey("sales_orders.id"))
    purchase_order_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_orders.id"))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    reason: Mapped[str] = mapped_column(String(200), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    operation_id: Mapped[int | None] = mapped_column(ForeignKey("stock_operations.id"))
    credit_note_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    partner: Mapped[Partner] = relationship(lazy="joined")
    warehouse: Mapped[Warehouse] = relationship(lazy="joined")
    lines: Mapped[list["ReturnLine"]] = relationship(cascade="all, delete-orphan", order_by="ReturnLine.id", lazy="selectin")


class ReturnLine(Base):
    __tablename__ = "return_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    return_id: Mapped[int] = mapped_column(ForeignKey("returns.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    lot_code: Mapped[str | None] = mapped_column(String(60))
    qty: Mapped[Decimal] = mapped_column(QTY)  # base units
    disposition: Mapped[str] = mapped_column(String(12), default="restock")  # restock, quarantine, scrap
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"))
    so_line_id: Mapped[int | None] = mapped_column(ForeignKey("sales_order_lines.id"))
    po_line_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_order_lines.id"))
    product: Mapped[Product] = relationship(lazy="joined")


class StockCount(Base):
    """A counting session (cycle count or full count). Posting turns the differences into adjustments."""

    __tablename__ = "stock_counts"
    id: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[str] = mapped_column(String(30), unique=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str] = mapped_column(String(10), default="open")  # open, review, posted, cancelled
    blind: Mapped[bool] = mapped_column(Boolean, default=True)  # counters don't see the expected quantity
    scope: Mapped[str] = mapped_column(String(200), default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    operation_id: Mapped[int | None] = mapped_column(ForeignKey("stock_operations.id"))
    warehouse: Mapped[Warehouse] = relationship(lazy="joined")
    lines: Mapped[list["StockCountLine"]] = relationship(cascade="all, delete-orphan", lazy="selectin",
                                                         order_by="StockCountLine.id")


class StockCountLine(Base):
    __tablename__ = "stock_count_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    count_id: Mapped[int] = mapped_column(ForeignKey("stock_counts.id", ondelete="CASCADE"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("lots.id"))
    expected_qty: Mapped[Decimal] = mapped_column(QTY, default=0)
    counted_qty: Mapped[Decimal | None] = mapped_column(QTY)
    system_qty: Mapped[Decimal | None] = mapped_column(QTY)  # what the system had at the moment of counting
    counted_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    counted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    location: Mapped[Location] = relationship(lazy="joined")
    product: Mapped[Product] = relationship(lazy="joined")
    lot: Mapped[Lot | None] = relationship(lazy="joined")


# ================================================================ integrations


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    prefix: Mapped[str] = mapped_column(String(12), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    role: Mapped[str] = mapped_column(String(20))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))  # acts as this (API) user
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Webhook(Base):
    __tablename__ = "webhooks"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(500))
    events: Mapped[list] = mapped_column(JSON, default=list)  # empty = every event
    secret: Mapped[str] = mapped_column(String(64))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"
    id: Mapped[int] = mapped_column(primary_key=True)
    webhook_id: Mapped[int] = mapped_column(ForeignKey("webhooks.id", ondelete="CASCADE"), index=True)
    event: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)  # pending, sent, failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_status_code: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
