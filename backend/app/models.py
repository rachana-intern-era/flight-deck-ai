"""SQLAlchemy ORM models for the Flight Deck sample data model.

All money columns are INR (rupees). Table/column names are a sample design: the
catalog explicitly says the real Flight Deck schema must not be assumed, so the
query registry is the only place that needs to change when pointing at real sources.
"""
from datetime import date, datetime

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer,
                        Numeric, String, Text, func)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class BusinessUnit(Base):
    __tablename__ = "business_units"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)


class Practice(Base):
    __tablename__ = "practices"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    bu_id: Mapped[int] = mapped_column(ForeignKey("business_units.id"))


class Geography(Base):
    __tablename__ = "geographies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40), unique=True)


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    industry: Mapped[str] = mapped_column(String(40))
    geography_id: Mapped[int] = mapped_column(ForeignKey("geographies.id"))


class SalesOwner(Base):
    __tablename__ = "sales_owners"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    bu_id: Mapped[int] = mapped_column(ForeignKey("business_units.id"))


class Opportunity(Base):
    __tablename__ = "opportunities"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    bu_id: Mapped[int] = mapped_column(ForeignKey("business_units.id"), index=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id"))
    geography_id: Mapped[int] = mapped_column(ForeignKey("geographies.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("sales_owners.id"))
    stage: Mapped[str] = mapped_column(String(30))  # Qualification..Negotiation, Won, Lost
    forecast_category: Mapped[str] = mapped_column(String(20))  # Pipeline/Best Case/Committed/Closed/Omitted
    value_inr: Mapped[float] = mapped_column(Numeric(16, 2))
    probability: Mapped[int] = mapped_column(Integer)
    created_date: Mapped[date] = mapped_column(Date)
    expected_close_date: Mapped[date] = mapped_column(Date, index=True)
    last_stage_change_date: Mapped[date] = mapped_column(Date)
    close_date_push_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), index=True)  # Open/Won/Lost


class PipelineSnapshot(Base):
    """Month-end snapshot of open pipeline (needed for trend & QoQ questions)."""
    __tablename__ = "pipeline_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_date: Mapped[date] = mapped_column(Date, index=True)
    bu_id: Mapped[int] = mapped_column(ForeignKey("business_units.id"))
    geography_id: Mapped[int] = mapped_column(ForeignKey("geographies.id"))
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id"))
    stage: Mapped[str] = mapped_column(String(30))
    total_value_inr: Mapped[float] = mapped_column(Numeric(16, 2))
    opp_count: Mapped[int] = mapped_column(Integer)


class RevenueEntry(Base):
    """Recognized revenue, one row per customer / practice / month."""
    __tablename__ = "revenue_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    recognized_month: Mapped[date] = mapped_column(Date, index=True)  # first day of month
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    bu_id: Mapped[int] = mapped_column(ForeignKey("business_units.id"), index=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id"))
    geography_id: Mapped[int] = mapped_column(ForeignKey("geographies.id"))
    amount_inr: Mapped[float] = mapped_column(Numeric(16, 2))


class RevenueTarget(Base):
    __tablename__ = "revenue_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    fiscal_year: Mapped[int] = mapped_column(Integer)  # FY27 -> 2027
    fiscal_quarter: Mapped[int] = mapped_column(Integer)
    bu_id: Mapped[int] = mapped_column(ForeignKey("business_units.id"))
    target_inr: Mapped[float] = mapped_column(Numeric(16, 2))
    version: Mapped[str] = mapped_column(String(20), default="Approved v1")


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_no: Mapped[str] = mapped_column(String(20), unique=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    bu_id: Mapped[int] = mapped_column(ForeignKey("business_units.id"), index=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id"))
    geography_id: Mapped[int] = mapped_column(ForeignKey("geographies.id"))
    invoice_date: Mapped[date] = mapped_column(Date, index=True)
    due_date: Mapped[date] = mapped_column(Date, index=True)
    amount_inr: Mapped[float] = mapped_column(Numeric(16, 2))
    status: Mapped[str] = mapped_column(String(20))  # Pending Approval/Sent/Partially Paid/Paid/Disputed


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    paid_date: Mapped[date] = mapped_column(Date)
    amount_inr: Mapped[float] = mapped_column(Numeric(16, 2))


class UnbilledWork(Base):
    """Delivered, billable work that has not been invoiced yet (= pending billing)."""
    __tablename__ = "unbilled_work"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"), index=True)
    bu_id: Mapped[int] = mapped_column(ForeignKey("business_units.id"), index=True)
    practice_id: Mapped[int] = mapped_column(ForeignKey("practices.id"))
    geography_id: Mapped[int] = mapped_column(ForeignKey("geographies.id"))
    work_completed_date: Mapped[date] = mapped_column(Date)
    amount_inr: Mapped[float] = mapped_column(Numeric(16, 2))
    billing_type: Mapped[str] = mapped_column(String(30))  # Milestone / Time & Material / Fixed Fee
    blocker: Mapped[str] = mapped_column(String(80))  # reason not billed yet
    is_billed: Mapped[bool] = mapped_column(Boolean, default=False)


class DataSourceMeta(Base):
    """Freshness metadata per source system."""
    __tablename__ = "data_source_meta"
    source: Mapped[str] = mapped_column(String(40), primary_key=True)
    description: Mapped[str] = mapped_column(String(200))
    as_of_date: Mapped[date] = mapped_column(Date)
    refreshed_at: Mapped[datetime] = mapped_column(DateTime)


class QueryLog(Base):
    """Observability: one row per question processed."""
    __tablename__ = "query_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    session_id: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[str] = mapped_column(String(40))
    question: Mapped[str] = mapped_column(Text)
    route: Mapped[str] = mapped_column(String(30), index=True)
    layer: Mapped[str] = mapped_column(String(30))
    question_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    domain: Mapped[str | None] = mapped_column(String(20), nullable=True)
    intent: Mapped[str | None] = mapped_column(String(30), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    models_used: Mapped[str] = mapped_column(String(120), default="")
    llm_failovers: Mapped[int] = mapped_column(Integer, default=0)  # failed LLM calls (answer fell back to rules)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    est_cost_usd: Mapped[float] = mapped_column(Float, default=0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0)
    classify_ms: Mapped[float] = mapped_column(Float, default=0)
    query_ms: Mapped[float] = mapped_column(Float, default=0)
    llm_ms: Mapped[float] = mapped_column(Float, default=0)
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback: Mapped[int | None] = mapped_column(Integer, nullable=True)  # +1 / -1
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class CatalogEmbedding(Base):
    """Embedding vectors of catalog questions/paraphrases (Layer 0 semantic matching)."""
    __tablename__ = "catalog_embeddings"
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(40), index=True)
    question_id: Mapped[str] = mapped_column(String(20), index=True)
    text: Mapped[str] = mapped_column(Text)
    dims: Mapped[int] = mapped_column(Integer)
    embedding: Mapped[list] = mapped_column(ARRAY(Float))
