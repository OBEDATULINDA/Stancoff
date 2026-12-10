
import os
import re
import io
import calendar
from datetime import datetime, timedelta
from functools import wraps

from flask import Flask, render_template, request, redirect, url_for, flash, session, abort, send_file
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, desc, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import generate_password_hash, check_password_hash
import xlsxwriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "change-this-in-production")
database_url = os.getenv("DATABASE_URL", "sqlite:///stancoff.db")
if database_url.startswith("postgres://"):
    database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
elif database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)
app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)

ROLE_PERMISSIONS = {
    "Admin": {"*"},
    "Manager": {"dashboard","suppliers","prices","batches","purchases","processing","drying","inventory","locations","stations","transfers","sales","dispatch","casuals","rates","attendance","payments","reports"},
    "Receiving Clerk": {"dashboard","suppliers","batches","purchases"},
    "Processing Supervisor": {"dashboard","batches","processing","drying","inventory","locations","stations","transfers","reports"},
    "Storekeeper": {"dashboard","batches","drying","inventory","locations","stations","transfers","sales","dispatch","reports"},
    "Payroll Officer": {"dashboard","casuals","rates","attendance","payments"},
    "Viewer": {"dashboard","reports"},
}


# ---------------------------------------------------------------------------
# Version 8.0 multi-company foundation
# ---------------------------------------------------------------------------

class Company(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(160), nullable=False)
    slug = db.Column(db.String(80), unique=True, nullable=False)
    business_type = db.Column(db.String(120))
    status = db.Column(db.String(20), nullable=False, default="Active")
    is_legacy_stancoff = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class CompanyUser(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    role = db.Column(db.String(50), nullable=False, default="Viewer")
    status = db.Column(db.String(20), nullable=False, default="Active")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    company = db.relationship("Company")
    user = db.relationship("User")
    __table_args__ = (
        db.UniqueConstraint("company_id", "user_id", name="uq_company_user_access"),
    )


class CompanyModule(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    module_key = db.Column(db.String(80), nullable=False)
    label = db.Column(db.String(120), nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    module_kind = db.Column(db.String(30), nullable=False, default="Configured")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    company = db.relationship("Company")
    __table_args__ = (
        db.UniqueConstraint("company_id", "module_key", name="uq_company_module"),
    )


class SystemAdmin(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship("User")


MODULE_CATALOG = [
    ("coffee_operations", "Coffee Operations"),
    ("workforce", "Workforce & Payroll"),
    ("accounting", "Accounting & Finance"),
    ("general_sales", "Sales"),
    ("general_inventory", "Inventory"),
    ("customers", "Customers"),
    ("projects", "Projects / Jobs"),
    ("reports", "Reports & Analytics"),
]

COMPANY_ROLES = [
    "Admin",
    "Manager",
    "Receiving Clerk",
    "Quality / Analysis",
    "Production Supervisor",
    "Storekeeper",
    "Payroll Officer",
    "Viewer",
]


# ---------------------------------------------------------------------------
# Mothers Harvest Suppliers - Version 8.1 isolated operational foundation
# IMPORTANT: These tables are intentionally separate from Stancoff's legacy
# Supplier/Purchase/Batch/Drying/Inventory models.
# ---------------------------------------------------------------------------

class MHSSupplier(db.Model):
    __tablename__ = "mhs_supplier"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(160), nullable=False)
    phone = db.Column(db.String(60))
    location = db.Column(db.String(160))
    status = db.Column(db.String(20), nullable=False, default="Active")
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    company = db.relationship("Company")
    __table_args__ = (
        db.UniqueConstraint("company_id", "code", name="uq_mhs_supplier_company_code"),
    )


class MHSLot(db.Model):
    __tablename__ = "mhs_lot"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    lot_no = db.Column(db.String(30), nullable=False)
    coffee_type = db.Column(db.String(50), nullable=False)
    coffee_state = db.Column(db.String(50), nullable=False)
    current_weight = db.Column(db.Float, nullable=False, default=0)
    current_moisture = db.Column(db.Float)
    source_location = db.Column(db.String(160))
    readiness = db.Column(db.String(40), nullable=False, default="Ready")
    status = db.Column(db.String(30), nullable=False, default="Active")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    company = db.relationship("Company")
    __table_args__ = (
        db.UniqueConstraint("company_id", "lot_no", name="uq_mhs_lot_company_no"),
    )


class MHSPurchase(db.Model):
    __tablename__ = "mhs_purchase"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    purchase_no = db.Column(db.String(30), nullable=False)
    purchase_date = db.Column(db.Date, nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("mhs_supplier.id"), nullable=False)
    lot_id = db.Column(db.Integer, db.ForeignKey("mhs_lot.id"), nullable=False)
    coffee_type = db.Column(db.String(50), nullable=False)
    weight = db.Column(db.Float, nullable=False)
    moisture = db.Column(db.Float)
    price_per_kg = db.Column(db.Float, nullable=False, default=0)
    total_amount = db.Column(db.Float, nullable=False, default=0)
    source_location = db.Column(db.String(160))
    needs_drying = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(30), nullable=False, default="Active")
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    supplier = db.relationship("MHSSupplier")
    lot = db.relationship("MHSLot")
    __table_args__ = (
        db.UniqueConstraint("company_id", "purchase_no", name="uq_mhs_purchase_company_no"),
    )



class MHSDrying(db.Model):
    __tablename__ = "mhs_drying"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    drying_no = db.Column(db.String(30), nullable=False)
    lot_id = db.Column(db.Integer, db.ForeignKey("mhs_lot.id"), nullable=False)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)
    input_weight = db.Column(db.Float, nullable=False)
    start_moisture = db.Column(db.Float)
    dry_weight = db.Column(db.Float)
    final_moisture = db.Column(db.Float)
    drying_loss = db.Column(db.Float)
    outturn = db.Column(db.Float)
    location = db.Column(db.String(160))
    supervisor = db.Column(db.String(160))
    status = db.Column(db.String(30), nullable=False, default="Drying")
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    lot = db.relationship("MHSLot")
    __table_args__ = (
        db.UniqueConstraint("company_id", "drying_no", name="uq_mhs_drying_company_no"),
    )


class MHSAnalysis(db.Model):
    __tablename__ = "mhs_analysis"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    analysis_no = db.Column(db.String(30), nullable=False)
    lot_id = db.Column(db.Integer, db.ForeignKey("mhs_lot.id"), nullable=False)
    analysis_date = db.Column(db.Date, nullable=False)
    sample_size = db.Column(db.Float, nullable=False)
    hulled_sample_weight = db.Column(db.Float)
    moisture = db.Column(db.Float)
    defects_weight = db.Column(db.Float, nullable=False, default=0)
    sound_weight = db.Column(db.Float)
    general_outturn = db.Column(db.Float)
    net_outturn = db.Column(db.Float)
    aa_percent = db.Column(db.Float)
    ab_percent = db.Column(db.Float)
    cpb_percent = db.Column(db.Float)
    wugar_percent = db.Column(db.Float)
    blacks = db.Column(db.Float, default=0)
    partly_blacks = db.Column(db.Float, default=0)
    insect_damaged = db.Column(db.Float, default=0)
    ut200 = db.Column(db.Float, default=0)
    diseased = db.Column(db.Float, default=0)
    chalky_whites = db.Column(db.Float, default=0)
    faded = db.Column(db.Float, default=0)
    withered = db.Column(db.Float, default=0)
    broken_pulp_nipped = db.Column(db.Float, default=0)
    pods = db.Column(db.Float, default=0)
    foreign_matter = db.Column(db.Float, default=0)
    color = db.Column(db.String(120))
    smell = db.Column(db.String(120))
    remarks = db.Column(db.Text)
    analysed_by = db.Column(db.String(160))
    status = db.Column(db.String(30), nullable=False, default="Active")
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    lot = db.relationship("MHSLot")
    __table_args__ = (
        db.UniqueConstraint("company_id", "analysis_no", name="uq_mhs_analysis_company_no"),
    )



class MHSProduction(db.Model):
    __tablename__ = "mhs_production"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    production_no = db.Column(db.String(30), nullable=False)
    lot_id = db.Column(db.Integer, db.ForeignKey("mhs_lot.id"), nullable=False)
    production_date = db.Column(db.Date, nullable=False)
    process_type = db.Column(db.String(50), nullable=False)

    # Intake control: system weight vs physically reweighed factory input.
    expected_input_weight = db.Column(db.Float, nullable=False)
    actual_input_weight = db.Column(db.Float, nullable=False)
    source_lot_weight = db.Column(db.Float, nullable=False)
    source_coffee_type = db.Column(db.String(50), nullable=False)
    source_coffee_state = db.Column(db.String(50), nullable=False)
    source_readiness = db.Column(db.String(40), nullable=False)
    input_difference = db.Column(db.Float, nullable=False, default=0)
    input_difference_percent = db.Column(db.Float, nullable=False, default=0)
    difference_reason = db.Column(db.Text)

    # Analysis expectation captured at production time for later comparison.
    analysis_id = db.Column(db.Integer, db.ForeignKey("mhs_analysis.id"))
    expected_net_outturn = db.Column(db.Float)
    expected_clean_weight = db.Column(db.Float)
    expected_aa_weight = db.Column(db.Float)
    expected_ab_weight = db.Column(db.Float)
    expected_cpb_weight = db.Column(db.Float)
    expected_wugar_weight = db.Column(db.Float)

    # Actual outputs. Fields are deliberately flexible across process types.
    hulled_output = db.Column(db.Float, default=0)
    aa_weight = db.Column(db.Float, default=0)
    ab_weight = db.Column(db.Float, default=0)
    cpb_weight = db.Column(db.Float, default=0)
    wugar_weight = db.Column(db.Float, default=0)
    drugar_clean_weight = db.Column(db.Float, default=0)
    gravity_clean_weight = db.Column(db.Float, default=0)
    color_sorted_weight = db.Column(db.Float, default=0)

    blacks = db.Column(db.Float, default=0)
    triage = db.Column(db.Float, default=0)
    broken = db.Column(db.Float, default=0)
    pods = db.Column(db.Float, default=0)
    dust = db.Column(db.Float, default=0)
    stones = db.Column(db.Float, default=0)
    rabble = db.Column(db.Float, default=0)
    foreign_matter = db.Column(db.Float, default=0)
    other_byproducts = db.Column(db.Float, default=0)

    total_clean_output = db.Column(db.Float, default=0)
    total_byproducts = db.Column(db.Float, default=0)
    processing_loss = db.Column(db.Float, default=0)
    actual_outturn = db.Column(db.Float)
    mass_balance_percent = db.Column(db.Float)

    destination_station = db.Column(db.String(160))
    destination_warehouse = db.Column(db.String(160))
    operator = db.Column(db.String(160))
    status = db.Column(db.String(30), nullable=False, default="Open")
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    lot = db.relationship("MHSLot")
    analysis = db.relationship("MHSAnalysis")
    __table_args__ = (
        db.UniqueConstraint("company_id", "production_no", name="uq_mhs_production_company_no"),
    )


class MHSProductionLot(db.Model):
    """Source-lot traceability for a combined Mothers Harvest production batch."""
    __tablename__ = "mhs_production_lot"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    production_id = db.Column(db.Integer, db.ForeignKey("mhs_production.id"), nullable=False)
    lot_id = db.Column(db.Integer, db.ForeignKey("mhs_lot.id"), nullable=False)
    analysis_id = db.Column(db.Integer, db.ForeignKey("mhs_analysis.id"))
    source_weight = db.Column(db.Float, nullable=False, default=0)
    # Amount deliberately taken from this source lot for this production run.
    # source_weight remains the pre-production available balance for audit/restore.
    selected_weight = db.Column(db.Float)
    allocated_input_weight = db.Column(db.Float, nullable=False, default=0)
    source_moisture = db.Column(db.Float)
    source_coffee_type = db.Column(db.String(50), nullable=False)
    source_coffee_state = db.Column(db.String(50), nullable=False)
    source_readiness = db.Column(db.String(40), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    production = db.relationship("MHSProduction")
    lot = db.relationship("MHSLot")
    analysis = db.relationship("MHSAnalysis")
    __table_args__ = (
        db.UniqueConstraint("production_id", "lot_id", name="uq_mhs_production_source_lot"),
    )


MHS_PROCESS_TYPES = [
    "Hulling Only",
    "Grading Only",
    "Gravity Table Only",
    "Color Sorting Only",
    "Full Production",
]



class MHSInventoryStock(db.Model):
    __tablename__ = "mhs_inventory_stock"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    stock_no = db.Column(db.String(30), nullable=False)
    lot_id = db.Column(db.Integer, db.ForeignKey("mhs_lot.id"), nullable=False)
    production_id = db.Column(db.Integer, db.ForeignKey("mhs_production.id"))
    product = db.Column(db.String(80), nullable=False)
    current_weight = db.Column(db.Float, nullable=False, default=0)
    moisture = db.Column(db.Float)
    station = db.Column(db.String(160))
    warehouse = db.Column(db.String(160))
    status = db.Column(db.String(30), nullable=False, default="Active")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    lot = db.relationship("MHSLot")
    production = db.relationship("MHSProduction")
    __table_args__ = (
        db.UniqueConstraint("company_id", "stock_no", name="uq_mhs_inventory_stock_company_no"),
    )


class MHSInventoryMovement(db.Model):
    __tablename__ = "mhs_inventory_movement"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    movement_no = db.Column(db.String(30), nullable=False)
    movement_date = db.Column(db.Date, nullable=False)
    movement_type = db.Column(db.String(30), nullable=False, default="Transfer")
    lot_id = db.Column(db.Integer, db.ForeignKey("mhs_lot.id"), nullable=False)
    product = db.Column(db.String(80), nullable=False)

    source_stock_id = db.Column(db.Integer, db.ForeignKey("mhs_inventory_stock.id"))
    destination_stock_id = db.Column(db.Integer, db.ForeignKey("mhs_inventory_stock.id"))

    source_station = db.Column(db.String(160))
    source_warehouse = db.Column(db.String(160))
    destination_station = db.Column(db.String(160))
    destination_warehouse = db.Column(db.String(160))

    system_weight_before = db.Column(db.Float, nullable=False, default=0)
    dispatched_weight = db.Column(db.Float, nullable=False, default=0)
    received_weight = db.Column(db.Float, nullable=False, default=0)
    dispatch_variance = db.Column(db.Float, nullable=False, default=0)
    dispatch_variance_percent = db.Column(db.Float, nullable=False, default=0)
    weight_variance = db.Column(db.Float, nullable=False, default=0)
    variance_percent = db.Column(db.Float, nullable=False, default=0)
    full_stock_move = db.Column(db.Boolean, nullable=False, default=False)

    reason = db.Column(db.Text)
    moved_by_name = db.Column(db.String(160))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    status = db.Column(db.String(30), nullable=False, default="Active")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    lot = db.relationship("MHSLot")
    source_stock = db.relationship("MHSInventoryStock", foreign_keys=[source_stock_id])
    destination_stock = db.relationship("MHSInventoryStock", foreign_keys=[destination_stock_id])
    __table_args__ = (
        db.UniqueConstraint("company_id", "movement_no", name="uq_mhs_inventory_movement_company_no"),
    )


class MHSInventoryAdjustment(db.Model):
    __tablename__ = "mhs_inventory_adjustment"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    adjustment_no = db.Column(db.String(30), nullable=False)
    adjustment_date = db.Column(db.Date, nullable=False)
    stock_id = db.Column(db.Integer, db.ForeignKey("mhs_inventory_stock.id"), nullable=False)
    old_weight = db.Column(db.Float, nullable=False)
    new_weight = db.Column(db.Float, nullable=False)
    difference = db.Column(db.Float, nullable=False, default=0)
    reason = db.Column(db.Text, nullable=False)
    adjusted_by_name = db.Column(db.String(160))
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    status = db.Column(db.String(30), nullable=False, default="Active")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    stock = db.relationship("MHSInventoryStock")
    __table_args__ = (
        db.UniqueConstraint("company_id", "adjustment_no", name="uq_mhs_inventory_adjustment_company_no"),
    )


class MHSSetting(db.Model):
    __tablename__ = "mhs_setting"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"), nullable=False)
    setting_key = db.Column(db.String(80), nullable=False)
    setting_value = db.Column(db.String(120), nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (
        db.UniqueConstraint("company_id", "setting_key", name="uq_mhs_setting_company_key"),
    )


MHS_PURCHASE_TYPES = [
    "Parchment Cherries",
    "Wet Parchment",
    "Dry Parchment",
    "DRUGAR FAQ",
    "FAQ",
    "Processed AA",
    "Processed AB",
    "Processed CPB",
    "Processed WUGAR",
]

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(50), nullable=False, default="Viewer")
    status = db.Column(db.String(20), nullable=False, default="Active")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_login = db.Column(db.DateTime)

class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    company_id = db.Column(db.Integer, db.ForeignKey("company.id"))
    username = db.Column(db.String(80))
    action = db.Column(db.String(80), nullable=False)
    module = db.Column(db.String(80), nullable=False)
    record_id = db.Column(db.String(80))
    details = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Supplier(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    phone = db.Column(db.String(50))
    location = db.Column(db.String(150))
    status = db.Column(db.String(20), default="Active")

class PriceHistory(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    effective_date = db.Column(db.Date, nullable=False)
    cherry_price = db.Column(db.Float, nullable=False)
    floater_price = db.Column(db.Float, nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("supplier.id"))
    purchase_id = db.Column(db.Integer, db.ForeignKey("purchase.id"))
    receipt_no = db.Column(db.String(30))
    source = db.Column(db.String(30), default="Purchase")
    status = db.Column(db.String(20), default="Active")
    notes = db.Column(db.Text)
    supplier = db.relationship("Supplier", foreign_keys=[supplier_id])

class Batch(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    batch_no = db.Column(db.String(20), unique=True, nullable=False)
    batch_date = db.Column(db.Date, nullable=False)
    process_type = db.Column(db.String(50), nullable=False)
    status = db.Column(db.String(30), default="Open")
    notes = db.Column(db.Text)

class Purchase(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    receipt_no = db.Column(db.String(30), unique=True, nullable=False)
    purchase_date = db.Column(db.Date, nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("batch.id"), nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("supplier.id"), nullable=False)
    gross_weight = db.Column(db.Float, nullable=False)
    floaters_weight = db.Column(db.Float, default=0)
    good_weight = db.Column(db.Float, nullable=False)
    floaters_bought = db.Column(db.String(10), nullable=False)
    cherry_price = db.Column(db.Float, nullable=False)
    floater_price = db.Column(db.Float, nullable=False)
    total_amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default="Active")
    void_reason = db.Column(db.Text)
    created_by = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    batch = db.relationship("Batch")
    supplier = db.relationship("Supplier")

class Processing(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    processing_no = db.Column(db.String(30), unique=True, nullable=False)
    processing_date = db.Column(db.Date, nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("batch.id"), nullable=False, unique=True)
    station_id = db.Column(db.Integer, db.ForeignKey("station.id"))
    input_weight = db.Column(db.Float, nullable=False)
    grade_a_weight = db.Column(db.Float, nullable=False, default=0)
    grade_b_weight = db.Column(db.Float, nullable=False, default=0)
    grade_c_weight = db.Column(db.Float, nullable=False, default=0)
    total_sorted_weight = db.Column(db.Float, nullable=False, default=0)
    processing_loss = db.Column(db.Float, nullable=False, default=0)
    outturn_percent = db.Column(db.Float, nullable=False, default=0)
    moisture = db.Column(db.Float)
    processed_by = db.Column(db.String(120))
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="Active")
    void_reason = db.Column(db.Text)
    created_by = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    batch = db.relationship("Batch")
    station = db.relationship("Station", foreign_keys=[station_id])

class Drying(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    drying_no = db.Column(db.String(30), unique=True, nullable=False)
    processing_id = db.Column(db.Integer, db.ForeignKey("processing.id"), nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("batch.id"), nullable=False)
    grade = db.Column(db.String(20), nullable=False)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date)
    input_weight = db.Column(db.Float, nullable=False)
    dry_weight = db.Column(db.Float)
    drying_loss = db.Column(db.Float, nullable=False, default=0)
    outturn_percent = db.Column(db.Float, nullable=False, default=0)
    moisture = db.Column(db.Float)
    drying_location = db.Column(db.String(150))
    dried_by = db.Column(db.String(120))
    drying_status = db.Column(db.String(20), nullable=False, default="Drying")
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="Active")
    void_reason = db.Column(db.Text)
    created_by = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    processing = db.relationship("Processing")
    batch = db.relationship("Batch")

class Station(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(150), unique=True, nullable=False)
    district = db.Column(db.String(120))
    status = db.Column(db.String(20), nullable=False, default="Active")
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Location(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), unique=True, nullable=False)
    location_type = db.Column(db.String(40), nullable=False)
    station_id = db.Column(db.Integer, db.ForeignKey("station.id"))
    status = db.Column(db.String(20), nullable=False, default="Active")
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    station = db.relationship("Station")

class CoffeeStock(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    drying_id = db.Column(db.Integer, db.ForeignKey("drying.id"), nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("batch.id"), nullable=False)
    grade = db.Column(db.String(20), nullable=False)
    location_id = db.Column(db.Integer, db.ForeignKey("location.id"), nullable=False)
    weight = db.Column(db.Float, nullable=False, default=0)
    moisture = db.Column(db.Float)
    stock_status = db.Column(db.String(30), nullable=False, default="Drying")
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    drying = db.relationship("Drying")
    batch = db.relationship("Batch")
    location = db.relationship("Location")
    __table_args__ = (db.UniqueConstraint("drying_id", "location_id", name="uq_stock_drying_location"),)

class CoffeeMovement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    movement_no = db.Column(db.String(30), unique=True, nullable=False)
    drying_id = db.Column(db.Integer, db.ForeignKey("drying.id"), nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("batch.id"), nullable=False)
    grade = db.Column(db.String(20), nullable=False)
    from_location_id = db.Column(db.Integer, db.ForeignKey("location.id"), nullable=False)
    to_location_id = db.Column(db.Integer, db.ForeignKey("location.id"), nullable=False)
    movement_date = db.Column(db.Date, nullable=False)
    weight = db.Column(db.Float, nullable=False)
    source_weight = db.Column(db.Float)
    moisture = db.Column(db.Float)
    movement_type = db.Column(db.String(40), nullable=False)
    reason = db.Column(db.Text)
    moved_by = db.Column(db.String(120))
    status = db.Column(db.String(20), nullable=False, default="Active")
    void_reason = db.Column(db.Text)
    created_by = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    drying = db.relationship("Drying")
    batch = db.relationship("Batch")
    from_location = db.relationship("Location", foreign_keys=[from_location_id])
    to_location = db.relationship("Location", foreign_keys=[to_location_id])


class StationTransfer(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    transfer_no = db.Column(db.String(30), unique=True, nullable=False)
    movement_id = db.Column(db.Integer, db.ForeignKey("coffee_movement.id"), nullable=False, unique=True)
    from_station_id = db.Column(db.Integer, db.ForeignKey("station.id"), nullable=False)
    to_station_id = db.Column(db.Integer, db.ForeignKey("station.id"), nullable=False)
    number_of_bags = db.Column(db.Integer)
    vehicle_no = db.Column(db.String(80))
    driver_name = db.Column(db.String(150))
    driver_phone = db.Column(db.String(60))
    dispatch_time = db.Column(db.String(20))
    arrival_time = db.Column(db.String(20))
    dispatched_by = db.Column(db.String(120))
    received_by = db.Column(db.String(120))
    authorized_by = db.Column(db.String(120))
    received_date = db.Column(db.Date)
    received_weight = db.Column(db.Float)
    received_moisture = db.Column(db.Float)
    received_bags = db.Column(db.Integer)
    weight_difference = db.Column(db.Float)
    receipt_notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="Completed")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    movement = db.relationship("CoffeeMovement")
    from_station = db.relationship("Station", foreign_keys=[from_station_id])
    to_station = db.relationship("Station", foreign_keys=[to_station_id])

class StationTransferDocument(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    transfer_no = db.Column(db.String(30), unique=True, nullable=False)
    transfer_date = db.Column(db.Date, nullable=False)
    from_station_id = db.Column(db.Integer, db.ForeignKey("station.id"), nullable=False)
    to_station_id = db.Column(db.Integer, db.ForeignKey("station.id"), nullable=False)
    vehicle_no = db.Column(db.String(80))
    driver_name = db.Column(db.String(150))
    driver_phone = db.Column(db.String(60))
    dispatch_time = db.Column(db.String(20))
    arrival_time = db.Column(db.String(20))
    dispatched_by = db.Column(db.String(120))
    received_by = db.Column(db.String(120))
    authorized_by = db.Column(db.String(120))
    remarks = db.Column(db.Text)
    received_date = db.Column(db.Date)
    receipt_notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="In Transit")
    created_by = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    from_station = db.relationship("Station", foreign_keys=[from_station_id])
    to_station = db.relationship("Station", foreign_keys=[to_station_id])
    items = db.relationship("StationTransferItem", back_populates="document", cascade="all, delete-orphan", order_by="StationTransferItem.id")


class StationTransferItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("station_transfer_document.id"), nullable=False)
    movement_id = db.Column(db.Integer, db.ForeignKey("coffee_movement.id"), nullable=False, unique=True)
    number_of_bags = db.Column(db.Integer)
    received_weight = db.Column(db.Float)
    received_moisture = db.Column(db.Float)
    received_bags = db.Column(db.Integer)
    weight_difference = db.Column(db.Float)
    document = db.relationship("StationTransferDocument", back_populates="items")
    movement = db.relationship("CoffeeMovement")


class Sale(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sale_no = db.Column(db.String(30), unique=True, nullable=False)
    sale_date = db.Column(db.Date, nullable=False)
    buyer_name = db.Column(db.String(180), nullable=False)
    buyer_phone = db.Column(db.String(60))
    destination = db.Column(db.String(220), nullable=False)
    contract_ref = db.Column(db.String(80))
    contracted_weight = db.Column(db.Float, nullable=False, default=0)
    price_per_kg = db.Column(db.Float, nullable=False, default=0)
    total_value = db.Column(db.Float, nullable=False, default=0)
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="Open")
    void_reason = db.Column(db.Text)
    created_by = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Dispatch(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    dispatch_no = db.Column(db.String(30), unique=True, nullable=False)
    sale_id = db.Column(db.Integer, db.ForeignKey("sale.id"), nullable=False)
    stock_id = db.Column(db.Integer, db.ForeignKey("coffee_stock.id"), nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("batch.id"), nullable=False)
    grade = db.Column(db.String(20), nullable=False)
    from_location_id = db.Column(db.Integer, db.ForeignKey("location.id"), nullable=False)
    dispatch_date = db.Column(db.Date, nullable=False)
    weight = db.Column(db.Float, nullable=False)
    number_of_bags = db.Column(db.Integer)
    bag_size = db.Column(db.Float)
    moisture = db.Column(db.Float)
    vehicle_no = db.Column(db.String(80))
    driver_name = db.Column(db.String(150))
    driver_phone = db.Column(db.String(60))
    destination = db.Column(db.String(220), nullable=False)
    reason = db.Column(db.Text)
    dispatched_by = db.Column(db.String(120))
    status = db.Column(db.String(20), nullable=False, default="Active")
    void_reason = db.Column(db.Text)
    created_by = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    sale = db.relationship("Sale")
    stock = db.relationship("CoffeeStock")
    batch = db.relationship("Batch")
    from_location = db.relationship("Location")

class Casual(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    sex = db.Column(db.String(20))
    phone = db.Column(db.String(50))
    pay_frequency = db.Column(db.String(20), nullable=False, default="Daily")
    status = db.Column(db.String(20), default="Active")

class CasualRate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    casual_id = db.Column(db.Integer, db.ForeignKey("casual.id"), nullable=False)
    effective_date = db.Column(db.Date, nullable=False)
    daily_rate = db.Column(db.Float, nullable=False)  # Stores the rate amount for Daily, Weekly, or Monthly pay.
    pay_type = db.Column(db.String(20), nullable=False, default="Daily")
    notes = db.Column(db.Text)
    casual = db.relationship("Casual")

class Attendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    work_date = db.Column(db.Date, nullable=False)
    casual_id = db.Column(db.Integer, db.ForeignKey("casual.id"), nullable=False)
    work_done = db.Column(db.String(180))
    work_type = db.Column(db.String(30), nullable=False)
    rate = db.Column(db.Float, nullable=False)
    amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default="Unpaid")
    payment_ref = db.Column(db.String(30))
    casual = db.relationship("Casual")

class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    payment_ref = db.Column(db.String(30), unique=True, nullable=False)
    casual_id = db.Column(db.Integer, db.ForeignKey("casual.id"), nullable=False)
    period_start = db.Column(db.Date, nullable=False)
    period_end = db.Column(db.Date, nullable=False)
    gross_pay = db.Column(db.Float, nullable=False)
    deduction = db.Column(db.Float, default=0)
    advance_deduction = db.Column(db.Float, default=0)
    net_paid = db.Column(db.Float, nullable=False)
    payment_date = db.Column(db.Date, nullable=False)
    method = db.Column(db.String(30))
    pay_type = db.Column(db.String(20), nullable=False, default="Daily")
    rate_applied = db.Column(db.Float)
    attendance_days = db.Column(db.Float, default=0)
    status = db.Column(db.String(20), default="Paid")
    void_reason = db.Column(db.Text)
    casual = db.relationship("Casual")



class SalaryAdvance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    advance_ref = db.Column(db.String(30), unique=True, nullable=False)
    casual_id = db.Column(db.Integer, db.ForeignKey("casual.id"), nullable=False)
    cycle_start = db.Column(db.Date, nullable=False)
    cycle_end = db.Column(db.Date, nullable=False)
    advance_date = db.Column(db.Date, nullable=False)
    amount = db.Column(db.Float, nullable=False)
    notes = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="Active")
    deducted_payment_id = db.Column(db.Integer, db.ForeignKey("payment.id"))
    casual = db.relationship("Casual")
    deducted_payment = db.relationship("Payment", foreign_keys=[deducted_payment_id])

def log_action(action, module, record_id=None, details=None):
    if "user_id" not in session:
        return
    db.session.add(AuditLog(
        user_id=session["user_id"],
        company_id=session.get("company_id"),
        username=session.get("username"),
        action=action,
        module=module,
        record_id=str(record_id) if record_id else None,
        details=details
    ))
    db.session.commit()

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper

def permission_required(permission):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if "user_id" not in session:
                return redirect(url_for("login"))
            role = session.get("role", "Viewer")
            allowed = ROLE_PERMISSIONS.get(role, set())
            if "*" not in allowed and permission not in allowed:
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def current_company():
    company_id = session.get("company_id")
    if not company_id:
        return None
    return db.session.get(Company, company_id)


def user_is_super_admin(user_id=None):
    uid = user_id or session.get("user_id")
    if not uid:
        return False
    return SystemAdmin.query.filter_by(user_id=uid).first() is not None


def super_admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        if not user_is_super_admin():
            abort(403)
        return fn(*args, **kwargs)
    return wrapper


def available_companies_for_user(user_id):
    user = db.session.get(User, user_id)
    if not user:
        return []
    if user_is_super_admin(user_id):
        return Company.query.filter_by(status="Active").order_by(Company.name).all()
    return (
        Company.query
        .join(CompanyUser, CompanyUser.company_id == Company.id)
        .filter(
            CompanyUser.user_id == user_id,
            CompanyUser.status == "Active",
            Company.status == "Active",
        )
        .order_by(Company.name)
        .all()
    )


def company_membership(user_id, company_id):
    return CompanyUser.query.filter_by(
        user_id=user_id,
        company_id=company_id,
        status="Active",
    ).first()


def enabled_company_modules(company_id):
    return CompanyModule.query.filter_by(
        company_id=company_id,
        enabled=True,
    ).order_by(CompanyModule.id).all()


def slugify_company(value):
    slug = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return slug or "company"


def unique_company_slug(value, exclude_id=None):
    base = slugify_company(value)
    slug = base
    counter = 2
    while True:
        query = Company.query.filter(func.lower(Company.slug) == slug.lower())
        if exclude_id:
            query = query.filter(Company.id != exclude_id)
        if not query.first():
            return slug
        slug = f"{base}-{counter}"
        counter += 1


def ensure_company_foundation():
    """Create the multi-company foundation without deleting existing ERP data."""
    # db.create_all() in ensure_multistation_schema creates the new company tables.
    stancoff = Company.query.filter_by(is_legacy_stancoff=True).first()
    if not stancoff:
        stancoff = Company.query.filter(func.lower(Company.code) == "stancoff").first()
    if not stancoff:
        stancoff = Company(
            code="STANCOFF",
            name="Stancoff Company Limited",
            slug="stancoff",
            business_type="Coffee processing and trading",
            status="Active",
            is_legacy_stancoff=True,
        )
        db.session.add(stancoff)
        db.session.flush()
    else:
        stancoff.is_legacy_stancoff = True
        if not stancoff.slug:
            stancoff.slug = "stancoff"

    # Version 8 migration safeguard:
    # bulk-grant the pre-existing users to Stancoff ONLY on the first migration.
    # Once Stancoff memberships exist, future users may belong only to another
    # company (for example Mothers Harvest) and must not be auto-added here.
    existing_stancoff_memberships = CompanyUser.query.filter_by(
        company_id=stancoff.id
    ).count()
    if existing_stancoff_memberships == 0:
        for user in User.query.all():
            db.session.add(CompanyUser(
                company_id=stancoff.id,
                user_id=user.id,
                role=user.role or "Viewer",
                status="Active" if user.status == "Active" else "Inactive",
            ))

    # The oldest existing Admin becomes the first system administrator.
    # This avoids changing or replacing any existing login.
    if not SystemAdmin.query.first():
        first_admin = User.query.filter_by(role="Admin").order_by(User.id).first()
        if first_admin:
            db.session.add(SystemAdmin(user_id=first_admin.id))

    # Enable the modules that already exist in the Stancoff ERP.
    stancoff_modules = [
        ("coffee_operations", "Coffee Operations", "Legacy"),
        ("workforce", "Workforce & Payroll", "Legacy"),
        ("reports", "Reports & Analytics", "Legacy"),
    ]
    for key, label, kind in stancoff_modules:
        row = CompanyModule.query.filter_by(
            company_id=stancoff.id,
            module_key=key,
        ).first()
        if not row:
            db.session.add(CompanyModule(
                company_id=stancoff.id,
                module_key=key,
                label=label,
                enabled=True,
                module_kind=kind,
            ))

    db.session.commit()

    # Existing audit rows were created before companies existed. They belong
    # to the legacy Stancoff ERP, so assign only previously-unassigned rows.
    AuditLog.query.filter(AuditLog.company_id.is_(None)).update(
        {AuditLog.company_id: stancoff.id},
        synchronize_session=False,
    )
    db.session.commit()
    return stancoff


def add_months_safe(d, months=1):
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return d.replace(year=year, month=month, day=day)

def worker_first_date(casual_id):
    first = Attendance.query.filter(
        Attendance.casual_id == casual_id,
        Attendance.status != "Voided",
    ).order_by(Attendance.work_date.asc(), Attendance.id.asc()).first()
    return first.work_date if first else datetime.utcnow().date()

def rolling_month_cycle(anchor, target):
    if target < anchor:
        return anchor, add_months_safe(anchor, 1) - timedelta(days=1)
    start = anchor
    while True:
        next_start = add_months_safe(start, 1)
        if target < next_start:
            return start, next_start - timedelta(days=1)
        start = next_start

def worker_pay_cycle(casual, target=None):
    target = target or datetime.utcnow().date()
    anchor = worker_first_date(casual.id)
    pay_type = casual.pay_frequency or "Daily"
    if pay_type == "Monthly":
        return rolling_month_cycle(anchor, target)
    days_since = max(0, (target - anchor).days)
    start = anchor + timedelta(days=(days_since // 7) * 7)
    return start, start + timedelta(days=6)

def worker_advance_due(casual, target=None):
    cycle_start, cycle_end = worker_pay_cycle(casual, target)
    return cycle_start + timedelta(days=13), cycle_start, cycle_end

def next_code(model, field, prefix, width):
    row = model.query.order_by(model.id.desc()).first()
    if not row:
        return f"{prefix}{1:0{width}d}"
    old = getattr(row, field)
    try:
        n = int(old.replace(prefix, "")) + 1
    except Exception:
        n = 1
    return f"{prefix}{n:0{width}d}"

def get_price(d):
    return PriceHistory.query.filter(PriceHistory.effective_date <= d).order_by(
        PriceHistory.effective_date.desc(), PriceHistory.id.desc()).first()

def get_rate(casual_id, d, pay_type=None):
    query = CasualRate.query.filter(
        CasualRate.casual_id == casual_id,
        CasualRate.effective_date <= d
    )
    if pay_type:
        query = query.filter(CasualRate.pay_type == pay_type)
    return query.order_by(CasualRate.effective_date.desc(), CasualRate.id.desc()).first()


def attendance_amount(casual, rate_row, work_type):
    """Attendance creates earnings only for daily-paid workers."""
    if casual.pay_frequency != "Daily":
        return 0.0
    return float(rate_row.daily_rate) if work_type == "Full Day" else float(rate_row.daily_rate) / 2


def payment_period_units(pay_type, start, end):
    days = (end - start).days + 1
    if pay_type == "Weekly":
        return max(1, (days + 6) // 7)
    if pay_type == "Monthly":
        # Count rolling monthly cycles from the selected period start.
        # Example: 05 Aug-04 Sep is one monthly period, not two.
        units = 0
        cursor = start
        while cursor <= end:
            units += 1
            cursor = add_months_safe(cursor, 1)
        return max(1, units)
    return 1

def ensure_multistation_schema():
    """Add multi-station support without deleting or recreating existing data."""
    inspector = inspect(db.engine)
    table_names = inspector.get_table_names()
    if "location" in table_names:
        columns = {c["name"] for c in inspector.get_columns("location")}
        if "station_id" not in columns:
            db.session.execute(text("ALTER TABLE location ADD COLUMN station_id INTEGER"))
            db.session.commit()
    if "price_history" in table_names:
        price_columns = {c["name"] for c in inspector.get_columns("price_history")}
        for column_name, column_type in {
            "supplier_id": "INTEGER",
            "purchase_id": "INTEGER",
            "receipt_no": "VARCHAR(30)",
            "source": "VARCHAR(30) DEFAULT 'Manual'",
            "status": "VARCHAR(20) DEFAULT 'Active'",
        }.items():
            if column_name not in price_columns:
                db.session.execute(text(f"ALTER TABLE price_history ADD COLUMN {column_name} {column_type}"))
                db.session.commit()
    if "processing" in table_names:
        processing_columns = {c["name"] for c in inspector.get_columns("processing")}
        if "station_id" not in processing_columns:
            db.session.execute(text("ALTER TABLE processing ADD COLUMN station_id INTEGER"))
            db.session.commit()
    if "coffee_movement" in table_names:
        movement_columns = {c["name"] for c in inspector.get_columns("coffee_movement")}
        if "source_weight" not in movement_columns:
            db.session.execute(text("ALTER TABLE coffee_movement ADD COLUMN source_weight FLOAT"))
            db.session.commit()
    if "station_transfer" in table_names:
        legacy_columns = {c["name"] for c in inspector.get_columns("station_transfer")}
        for column_name, column_type in {
            "received_date": "DATE",
            "received_weight": "FLOAT",
            "received_moisture": "FLOAT",
            "received_bags": "INTEGER",
            "weight_difference": "FLOAT",
            "receipt_notes": "TEXT",
        }.items():
            if column_name not in legacy_columns:
                db.session.execute(text(f"ALTER TABLE station_transfer ADD COLUMN {column_name} {column_type}"))
                db.session.commit()
    if "station_transfer_document" in table_names:
        document_columns = {c["name"] for c in inspector.get_columns("station_transfer_document")}
        for column_name, column_type in {
            "received_date": "DATE",
            "receipt_notes": "TEXT",
        }.items():
            if column_name not in document_columns:
                db.session.execute(text(f"ALTER TABLE station_transfer_document ADD COLUMN {column_name} {column_type}"))
                db.session.commit()
    if "casual" in table_names:
        casual_columns = {c["name"] for c in inspector.get_columns("casual")}
        if "pay_frequency" not in casual_columns:
            db.session.execute(text("ALTER TABLE casual ADD COLUMN pay_frequency VARCHAR(20) DEFAULT 'Daily'"))
            db.session.commit()
    if "casual_rate" in table_names:
        rate_columns = {c["name"] for c in inspector.get_columns("casual_rate")}
        if "pay_type" not in rate_columns:
            db.session.execute(text("ALTER TABLE casual_rate ADD COLUMN pay_type VARCHAR(20) DEFAULT 'Daily'"))
            db.session.commit()
    if "payment" in table_names:
        payment_columns = {c["name"] for c in inspector.get_columns("payment")}
        for column_name, column_type in {
            "pay_type": "VARCHAR(20) DEFAULT 'Daily'",
            "rate_applied": "FLOAT",
            "attendance_days": "FLOAT DEFAULT 0",
            "advance_deduction": "FLOAT DEFAULT 0",
        }.items():
            if column_name not in payment_columns:
                db.session.execute(text(f"ALTER TABLE payment ADD COLUMN {column_name} {column_type}"))
                db.session.commit()

    if "station_transfer_item" in table_names:
        item_columns = {c["name"] for c in inspector.get_columns("station_transfer_item")}
        for column_name, column_type in {
            "received_weight": "FLOAT",
            "received_moisture": "FLOAT",
            "received_bags": "INTEGER",
            "weight_difference": "FLOAT",
        }.items():
            if column_name not in item_columns:
                db.session.execute(text(f"ALTER TABLE station_transfer_item ADD COLUMN {column_name} {column_type}"))
                db.session.commit()
    # Version 8.0: add company context to the existing audit table.
    # This is additive only; no existing audit rows are removed.
    if "audit_log" in table_names:
        audit_columns = {c["name"] for c in inspector.get_columns("audit_log")}
        if "company_id" not in audit_columns:
            db.session.execute(text("ALTER TABLE audit_log ADD COLUMN company_id INTEGER"))
            db.session.commit()

    # Version 8.8.2: combined post-hulling/FAQ production may legitimately use
    # source lots that do not have a fresh analysis for every intermediate stage.
    # Earlier deployments could have created mhs_production_lot.analysis_id as
    # NOT NULL, which causes an Internal Server Error when such lots are combined.
    # Relax only that legacy constraint; this is additive/safe and preserves data.
    if "mhs_production_lot" in table_names:
        production_lot_columns = {c["name"]: c for c in inspector.get_columns("mhs_production_lot")}
        # Version 8.11: partial production. Keep the original source balance and
        # separately record the quantity deliberately selected for processing.
        if "selected_weight" not in production_lot_columns:
            db.session.execute(text("ALTER TABLE mhs_production_lot ADD COLUMN selected_weight FLOAT"))
            db.session.commit()
            production_lot_columns = {c["name"]: c for c in inspector.get_columns("mhs_production_lot")}
        analysis_col = production_lot_columns.get("analysis_id")
        if analysis_col and analysis_col.get("nullable") is False and db.engine.dialect.name == "postgresql":
            db.session.execute(text("ALTER TABLE mhs_production_lot ALTER COLUMN analysis_id DROP NOT NULL"))
            db.session.commit()

    # Version 8.4.1: explicit Mothers Harvest production by-products.
    # Additive only; existing production records and Stancoff tables are untouched.
    if "mhs_production" in table_names:
        mhs_production_columns = {c["name"] for c in inspector.get_columns("mhs_production")}
        for column_name in ("stones", "rabble", "triage"):
            if column_name not in mhs_production_columns:
                db.session.execute(text(f"ALTER TABLE mhs_production ADD COLUMN {column_name} FLOAT DEFAULT 0"))
                db.session.commit()

    db.create_all()

    default_station = Station.query.order_by(Station.id).first()
    if not default_station:
        default_station = Station(code="STA", name="Existing Station", status="Active", notes="Automatically created for locations that existed before Update 6.6.")
        db.session.add(default_station)
        db.session.commit()
    Location.query.filter(Location.station_id.is_(None)).update({Location.station_id: default_station.id}, synchronize_session=False)
    db.session.commit()

@app.before_request
def ensure_db():
    ensure_multistation_schema()
    if not User.query.first():
        admin_user = os.getenv("ADMIN_USERNAME", "admin")
        admin_password = os.getenv("ADMIN_PASSWORD", "ChangeMe123!")
        db.session.add(User(
            full_name="System Administrator",
            username=admin_user,
            password_hash=generate_password_hash(admin_password),
            role="Admin",
            status="Active"
        ))
        db.session.commit()

    stancoff = ensure_company_foundation()
    ensure_mhs_foundation()

    # Legacy Stancoff operational routes remain isolated from every newly
    # created company until each company's own modules are designed.
    if "user_id" in session and session.get("company_id"):
        selected = db.session.get(Company, session.get("company_id"))
        if selected and not selected.is_legacy_stancoff:
            legacy_prefixes = (
                "/suppliers", "/prices", "/batches", "/purchases",
                "/processing", "/drying", "/inventory", "/locations",
                "/stations", "/station-transfers", "/sales", "/dispatch",
                "/casual", "/casuals", "/casual-rate", "/casual-rates",
                "/attendance", "/payments", "/payment", "/payment-receipt",
                "/advances", "/advance", "/reports/processing",
                "/audit", "/users",
            )
            if request.path.startswith(legacy_prefixes):
                flash(
                    f"{selected.name} does not use the Stancoff modules. "
                    "Its operational modules will be designed separately."
                )
                return redirect(url_for("company_dashboard"))


@app.context_processor
def inject_helpers():
    company = current_company()
    modules = enabled_company_modules(company.id) if company else []
    return {
        "current_role": session.get("role"),
        "current_user": session.get("full_name"),
        "active_company": company,
        "active_modules": {m.module_key for m in modules},
        "active_module_rows": modules,
        "current_is_super_admin": user_is_super_admin() if session.get("user_id") else False,
    }

@app.route("/health")
def health():
    return {"status": "ok", "service": "stancoff"}, 200

@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        user = User.query.filter_by(username=request.form["username"]).first()
        if not user or user.status != "Active" or not check_password_hash(user.password_hash, request.form["password"]):
            flash("Invalid username or password.")
            return render_template("login.html")
        session.clear()
        session.update(user_id=user.id, username=user.username, full_name=user.full_name, role=user.role)
        user.last_login = datetime.utcnow()
        db.session.commit()
        log_action("LOGIN", "Authentication", user.id)
        return redirect(url_for("company_select"))
    return render_template("login.html")

@app.route("/logout")
def logout():
    log_action("LOGOUT", "Authentication")
    session.clear()
    return redirect(url_for("login"))


@app.route("/companies/select")
@login_required
def company_select():
    companies = available_companies_for_user(session["user_id"])
    if not companies:
        return render_template("company_select.html", companies=[])

    # Keep the currently selected company if it is still accessible.
    selected_id = session.get("company_id")
    if selected_id and any(c.id == selected_id for c in companies):
        selected_company = db.session.get(Company, selected_id)
    else:
        selected_company = None

    return render_template(
        "company_select.html",
        companies=companies,
        selected_company=selected_company,
    )


@app.route("/companies/<int:id>/select", methods=["POST"])
@login_required
def select_company(id):
    company = db.session.get(Company, id)
    if not company or company.status != "Active":
        flash("That company is not available.")
        return redirect(url_for("company_select"))

    membership = company_membership(session["user_id"], company.id)
    if not membership and not user_is_super_admin():
        abort(403)

    user = db.session.get(User, session["user_id"])
    session["company_id"] = company.id
    session["company_name"] = company.name
    session["company_slug"] = company.slug
    session["role"] = membership.role if membership else "Admin"
    session["system_role"] = user.role if user else "Viewer"

    log_action("SELECT", "Company", company.id, f"Opened {company.name}")

    if company.is_legacy_stancoff:
        return redirect(url_for("workspace_home"))
    return redirect(url_for("company_dashboard"))



@app.route("/workspace")
@login_required
def workspace_home():
    company = current_company()
    if not company:
        return redirect(url_for("company_select"))
    if not company.is_legacy_stancoff:
        return redirect(url_for("company_dashboard"))
    today = datetime.utcnow().date()
    totals = db.session.query(func.coalesce(func.sum(Purchase.good_weight), 0), func.coalesce(func.sum(Purchase.total_amount), 0)).filter(Purchase.status == "Active").one()
    active_drying = Drying.query.filter(Drying.status == "Active", Drying.drying_status != "Completed", Drying.input_weight > 0).order_by(Drying.start_date.asc()).all()
    # Current dry coffee physically held in temporary storage or final warehouses.
    # Excludes wet coffee on drying areas and avoids counting historical output twice.
    dry_coffee_kg = db.session.query(
        func.coalesce(func.sum(CoffeeStock.weight), 0)
    ).join(Location, CoffeeStock.location_id == Location.id).filter(
        CoffeeStock.weight > 0,
        Location.location_type.in_(["Temporary Storage", "Final Warehouse"])
    ).scalar()
    alerts = []
    for row in active_drying:
        age = max(0, (today - row.start_date).days)
        if age >= 14:
            alerts.append({"batch": row.batch.batch_no if row.batch else str(row.batch_id), "grade": row.grade, "days": age, "weight": float(row.input_weight or 0), "location": row.drying_location or "Unassigned", "id": row.id})
    return render_template("workspace_home.html", total_purchased=float(totals[0] or 0), total_spent=float(totals[1] or 0), dry_coffee_kg=float(dry_coffee_kg or 0), drying_count=len(active_drying), drying_weight=sum(float(r.input_weight or 0) for r in active_drying), alerts=alerts[:12], alert_count=len(alerts), drying_alert_days=14)

@app.route("/company-dashboard")
@login_required
def company_dashboard():
    company = current_company()
    if not company:
        return redirect(url_for("company_select"))
    if company.is_legacy_stancoff:
        return redirect(url_for("dashboard"))
    # Any non-legacy company with Coffee Operations enabled uses the same
    # company-scoped Commercial Coffee ERP as Mothers Harvest.
    if _company_has_commercial_coffee(company):
        return redirect(url_for("mhs_dashboard"))

    modules = enabled_company_modules(company.id)
    return render_template(
        "company_dashboard.html",
        company=company,
        modules=modules,
    )


@app.route("/system/companies", methods=["GET", "POST"])
@super_admin_required
def system_companies():
    if request.method == "POST":
        code = (request.form.get("code") or "").strip().upper()
        name = (request.form.get("name") or "").strip()
        business_type = (request.form.get("business_type") or "").strip()

        if not code or not name:
            flash("Company code and company name are required.")
            return redirect(url_for("system_companies"))

        if Company.query.filter(func.lower(Company.code) == code.lower()).first():
            flash("That company code already exists.")
            return redirect(url_for("system_companies"))

        company = Company(
            code=code,
            name=name,
            slug=unique_company_slug(name),
            business_type=business_type or None,
            status="Active",
            is_legacy_stancoff=False,
        )
        db.session.add(company)
        db.session.flush()

        # The system administrator who creates a company receives access
        # automatically. Other users can then be assigned from the company page.
        db.session.add(CompanyUser(
            company_id=company.id,
            user_id=session["user_id"],
            role="Admin",
            status="Active",
        ))
        db.session.commit()

        log_action("CREATE", "Companies", company.id, f"{company.code} - {company.name}")
        flash(
            f"{company.name} created. Now choose its modules and assign users. "
            "No Stancoff operational data is shared with it."
        )
        return redirect(url_for("system_company_detail", id=company.id))

    return render_template(
        "system_companies.html",
        companies=Company.query.order_by(Company.name).all(),
    )


@app.route("/system/companies/<int:id>", methods=["GET", "POST"])
@super_admin_required
def system_company_detail(id):
    company = db.session.get(Company, id)
    if not company:
        abort(404)

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        code = (request.form.get("code") or "").strip().upper()
        business_type = (request.form.get("business_type") or "").strip()
        status = request.form.get("status", "Active")

        if not name or not code:
            flash("Company name and code are required.")
            return redirect(url_for("system_company_detail", id=id))

        duplicate = Company.query.filter(
            Company.id != company.id,
            func.lower(Company.code) == code.lower(),
        ).first()
        if duplicate:
            flash("That company code is already in use.")
            return redirect(url_for("system_company_detail", id=id))

        company.name = name
        company.code = code
        company.business_type = business_type or None
        if not company.is_legacy_stancoff:
            company.status = status if status in {"Active", "Inactive"} else "Active"
        db.session.commit()

        log_action("EDIT", "Companies", company.id, f"Updated {company.name}")
        flash("Company details updated.")
        return redirect(url_for("system_company_detail", id=id))

    modules = CompanyModule.query.filter_by(company_id=company.id).order_by(CompanyModule.id).all()
    memberships = CompanyUser.query.filter_by(company_id=company.id).order_by(CompanyUser.id).all()
    users = User.query.order_by(User.full_name).all()
    catalog = [
        {"key": key, "label": label}
        for key, label in MODULE_CATALOG
    ]
    return render_template(
        "system_company_detail.html",
        company=company,
        modules=modules,
        memberships=memberships,
        users=users,
        catalog=catalog,
        company_roles=COMPANY_ROLES,
    )


@app.route("/system/companies/<int:id>/modules", methods=["POST"])
@super_admin_required
def system_company_modules(id):
    company = db.session.get(Company, id)
    if not company:
        abort(404)

    selected = set(request.form.getlist("modules"))
    catalog_map = dict(MODULE_CATALOG)

    # Built-in configurable modules.
    for key, label in MODULE_CATALOG:
        row = CompanyModule.query.filter_by(company_id=id, module_key=key).first()
        enabled = key in selected
        if row:
            # Legacy Stancoff modules keep their legacy kind.
            row.enabled = enabled
            row.label = label
        elif enabled:
            db.session.add(CompanyModule(
                company_id=id,
                module_key=key,
                label=label,
                enabled=True,
                module_kind="Legacy" if company.is_legacy_stancoff and key in {
                    "coffee_operations", "workforce", "reports"
                } else "Configured",
            ))

    # Existing custom modules keep their enabled/disabled setting from the form.
    custom_rows = CompanyModule.query.filter_by(
        company_id=id,
        module_kind="Custom",
    ).all()
    for row in custom_rows:
        row.enabled = row.module_key in selected

    db.session.commit()
    log_action("EDIT", "Company Modules", id, f"Updated modules for {company.name}")
    flash("Company modules updated.")
    return redirect(url_for("system_company_detail", id=id))


@app.route("/system/companies/<int:id>/modules/custom", methods=["POST"])
@super_admin_required
def system_company_custom_module(id):
    company = db.session.get(Company, id)
    if not company:
        abort(404)

    label = (request.form.get("label") or "").strip()
    if not label:
        flash("Enter a module name.")
        return redirect(url_for("system_company_detail", id=id))

    base = "custom_" + slugify_company(label).replace("-", "_")
    key = base
    counter = 2
    while CompanyModule.query.filter_by(company_id=id, module_key=key).first():
        key = f"{base}_{counter}"
        counter += 1

    db.session.add(CompanyModule(
        company_id=id,
        module_key=key,
        label=label,
        enabled=True,
        module_kind="Custom",
    ))
    db.session.commit()

    log_action("CREATE", "Company Modules", id, f"Added {label} to {company.name}")
    flash(f"{label} added as a custom module placeholder.")
    return redirect(url_for("system_company_detail", id=id))


@app.route("/system/companies/<int:id>/users", methods=["POST"])
@super_admin_required
def system_company_users(id):
    company = db.session.get(Company, id)
    if not company:
        abort(404)

    user_id = request.form.get("user_id", type=int)
    role = request.form.get("role", "Viewer")
    if role not in COMPANY_ROLES:
        role = "Viewer"

    user = db.session.get(User, user_id) if user_id else None
    if not user:
        flash("Select a valid user.")
        return redirect(url_for("system_company_detail", id=id))

    membership = CompanyUser.query.filter_by(company_id=id, user_id=user.id).first()
    if membership:
        membership.role = role
        membership.status = "Active"
    else:
        db.session.add(CompanyUser(
            company_id=id,
            user_id=user.id,
            role=role,
            status="Active",
        ))
    db.session.commit()

    log_action("GRANT", "Company Access", user.id, f"{user.username} -> {company.name} as {role}")
    flash(f"{user.full_name} now has access to {company.name} as {role}.")
    return redirect(url_for("system_company_detail", id=id))


@app.route("/system/companies/<int:company_id>/users/<int:user_id>/remove", methods=["POST"])
@super_admin_required
def system_company_user_remove(company_id, user_id):
    company = db.session.get(Company, company_id)
    membership = CompanyUser.query.filter_by(
        company_id=company_id,
        user_id=user_id,
    ).first()
    if not company or not membership:
        abort(404)

    # Never lock the last system administrator out of the legacy Stancoff company.
    if company.is_legacy_stancoff and user_is_super_admin(user_id):
        flash("System administrator access to Stancoff cannot be removed.")
        return redirect(url_for("system_company_detail", id=company_id))

    membership.status = "Inactive"
    db.session.commit()

    log_action("REVOKE", "Company Access", user_id, f"Removed from {company.name}")
    flash("Company access removed. The user's historical records were not changed.")
    return redirect(url_for("system_company_detail", id=company_id))


def batch_drying_duration_chart(drying_records):
    """Average completed grade drying durations, grouped by batch."""
    grouped = {}
    for row in drying_records:
        if row.status != "Active" or row.drying_status != "Completed" or not row.start_date or not row.end_date:
            continue
        days = (row.end_date - row.start_date).days
        if days < 0:
            continue
        batch_no = row.batch.batch_no if row.batch else str(row.batch_id)
        entry = grouped.setdefault(row.batch_id, {"batch": batch_no, "days": [], "last_date": row.end_date})
        entry["days"].append(days)
        if row.end_date > entry["last_date"]:
            entry["last_date"] = row.end_date
    recent = sorted(grouped.values(), key=lambda item: (item["last_date"], item["batch"]))[-12:]
    return {
        "labels": [item["batch"] for item in recent],
        "values": [round(sum(item["days"]) / len(item["days"]), 1) for item in recent],
    }


@app.route("/")
@login_required
def dashboard():
    """Operations dashboard using Python aggregation for PostgreSQL/SQLite compatibility."""
    company = current_company()
    if not company:
        return redirect(url_for("company_select"))
    if not company.is_legacy_stancoff:
        return redirect(url_for("company_dashboard"))
    period = request.args.get("period", "90")
    period_days = {"30": 30, "90": 90, "365": 365}
    start_date = None
    if period in period_days:
        start_date = datetime.utcnow().date() - timedelta(days=period_days[period] - 1)
    elif period != "all":
        period = "90"
        start_date = datetime.utcnow().date() - timedelta(days=89)

    all_active_purchases = Purchase.query.filter_by(status="Active").order_by(Purchase.purchase_date.asc()).all()
    active_purchases = [p for p in all_active_purchases if not start_date or p.purchase_date >= start_date]
    all_processing = Processing.query.filter_by(status="Active").order_by(Processing.processing_date.asc()).all()
    processing_rows = [r for r in all_processing if not start_date or r.processing_date >= start_date]
    all_drying = Drying.query.filter_by(status="Active").order_by(Drying.start_date.asc()).all()
    drying_rows = [r for r in all_drying if not start_date or r.start_date >= start_date]
    stock_rows = CoffeeStock.query.filter(CoffeeStock.weight > 0).all()
    movement_rows = CoffeeMovement.query.filter_by(status="Active").order_by(CoffeeMovement.movement_date.asc()).all()
    period_movements = [m for m in movement_rows if not start_date or m.movement_date >= start_date]

    total_good = sum(float(p.good_weight or 0) for p in active_purchases)
    total_spend = sum(float(p.total_amount or 0) for p in active_purchases)

    # All-time weighted average for good cherry purchases.
    # This is total cherry value divided by total good-cherry kilograms,
    # so large purchases have the correct influence on the average.
    all_time_good_kg = sum(float(p.good_weight or 0) for p in all_active_purchases)
    all_time_cherry_value = sum(
        float(p.good_weight or 0) * float(p.cherry_price or 0)
        for p in all_active_purchases
    )
    all_time_avg_cherry_price = (
        all_time_cherry_value / all_time_good_kg if all_time_good_kg else 0
    )
    current_stock = sum(float(s.weight or 0) for s in stock_rows)
    completed_drying = [r for r in drying_rows if r.drying_status == "Completed" and r.dry_weight is not None]
    processing_outturns = [float(r.outturn_percent or 0) for r in processing_rows if float(r.input_weight or 0) > 0]
    drying_outturns = [float(r.outturn_percent or 0) for r in completed_drying if float(r.input_weight or 0) > 0]

    stock_by_type = {"Drying Area": 0.0, "Temporary Storage": 0.0, "Final Warehouse": 0.0}
    grade_inventory = {"Grade A": 0.0, "Grade B": 0.0, "Grade C": 0.0}
    location_inventory = {}
    status_inventory = {}
    for stock in stock_rows:
        weight = float(stock.weight or 0)
        grade_inventory[stock.grade] = grade_inventory.get(stock.grade, 0.0) + weight
        location_name = stock.location.name if stock.location else "Unknown"
        location_inventory[location_name] = location_inventory.get(location_name, 0.0) + weight
        location_type = stock.location.location_type if stock.location else "Unknown"
        stock_by_type[location_type] = stock_by_type.get(location_type, 0.0) + weight
        status_inventory[stock.stock_status] = status_inventory.get(stock.stock_status, 0.0) + weight

    stats = {
        "suppliers": Supplier.query.filter_by(status="Active").count(),
        "open_batches": Batch.query.filter(Batch.status.in_(["Open", "Processing", "Drying"])).count(),
        "purchases": len(active_purchases),
        "good_weight": total_good,
        "total_spend": total_spend,
        "average_cherry_price": all_time_avg_cherry_price,
        "average_cherry_price_kg": all_time_good_kg,
        "current_stock": current_stock,
        "temporary_stock": stock_by_type.get("Temporary Storage", 0.0),
        "final_stock": stock_by_type.get("Final Warehouse", 0.0),
        "drying_stock": stock_by_type.get("Drying Area", 0.0),
        "processing_outturn": sum(processing_outturns) / len(processing_outturns) if processing_outturns else 0,
        "drying_outturn": sum(drying_outturns) / len(drying_outturns) if drying_outturns else 0,
        "movements": len(period_movements),
    }

    supplier_totals = {}
    area_totals = {}
    monthly_totals = {}
    process_totals = {}
    for p in active_purchases:
        weight = float(p.good_weight or 0)
        value = float(p.total_amount or 0)
        supplier = p.supplier
        batch = p.batch

        supplier_key = supplier.id
        row = supplier_totals.setdefault(supplier_key, {
            "name": supplier.name, "code": supplier.code, "weight": 0.0,
            "deliveries": 0, "value": 0.0,
        })
        row["weight"] += weight
        row["deliveries"] += 1
        row["value"] += value

        area = (supplier.location or "").strip() or "Unspecified"
        area_row = area_totals.setdefault(area, {"area": area, "weight": 0.0, "deliveries": 0})
        area_row["weight"] += weight
        area_row["deliveries"] += 1

        month = p.purchase_date.strftime("%Y-%m")
        month_row = monthly_totals.setdefault(month, {"month": month, "weight": 0.0, "value": 0.0})
        month_row["weight"] += weight
        month_row["value"] += value

        process_name = batch.process_type or "Unspecified"
        process_totals[process_name] = process_totals.get(process_name, 0.0) + weight

    top_suppliers = sorted(supplier_totals.values(), key=lambda r: r["weight"], reverse=True)[:8]
    area_rows = sorted(area_totals.values(), key=lambda r: r["weight"], reverse=True)[:8]
    monthly_rows = sorted(monthly_totals.values(), key=lambda r: r["month"])[-12:]
    location_rows = sorted(location_inventory.items(), key=lambda r: r[1], reverse=True)[:10]

    recent_purchases = list(reversed(active_purchases[-6:]))
    recent_movements = list(reversed(period_movements[-8:]))

    alerts = []
    for stock in stock_rows:
        location_type = stock.location.location_type if stock.location else ""
        if location_type == "Final Warehouse" and stock.moisture is not None and float(stock.moisture) > 13:
            alerts.append({
                "level": "warning",
                "title": "High moisture in final warehouse",
                "detail": f"{stock.batch.batch_no} · {stock.grade} · {float(stock.moisture):.1f}% moisture",
            })
    today = datetime.utcnow().date()
    for drying in all_drying:
        if drying.drying_status != "Completed" and drying.start_date and (today - drying.start_date).days > 14:
            alerts.append({
                "level": "info",
                "title": "Long-running drying record",
                "detail": f"{drying.batch.batch_no} · {drying.grade} · started {drying.start_date.strftime('%d %b %Y')}",
            })
    alerts = alerts[:8]

    drying_duration_chart = batch_drying_duration_chart(drying_rows)

    processing_batch_rows = sorted(
        [{"batch": r.batch.batch_no, "outturn": float(r.outturn_percent or 0)} for r in processing_rows],
        key=lambda r: r["batch"],
    )[-10:]

    charts = {
        "monthly": {
            "labels": [r["month"] for r in monthly_rows],
            "weights": [round(r["weight"], 2) for r in monthly_rows],
            "values": [round(r["value"], 2) for r in monthly_rows],
        },
        "areas": {
            "labels": [r["area"] for r in area_rows],
            "weights": [round(r["weight"], 2) for r in area_rows],
        },
        "processes": {
            "labels": list(process_totals.keys()),
            "weights": [round(v, 2) for v in process_totals.values()],
        },
        "grades": {
            "labels": list(grade_inventory.keys()),
            "weights": [round(v, 2) for v in grade_inventory.values()],
        },
        "locations": {
            "labels": [r[0] for r in location_rows],
            "weights": [round(r[1], 2) for r in location_rows],
        },
        "stock_status": {
            "labels": list(status_inventory.keys()),
            "weights": [round(v, 2) for v in status_inventory.values()],
        },
        "drying_duration": drying_duration_chart,
    }

    workforce_notices = []
    notice_today = datetime.utcnow().date()
    for worker in Casual.query.filter_by(status="Active").order_by(Casual.name).all():
        cycle_start, cycle_end = worker_pay_cycle(worker, notice_today)
        days_to_payment = (cycle_end - notice_today).days
        if 0 <= days_to_payment <= 5:
            workforce_notices.append({
                "type": "Payment",
                "worker": worker.name,
                "due": cycle_end,
                "message": f"Payment for {worker.name} is due " + (
                    "today." if days_to_payment == 0 else f"in {days_to_payment} day(s)."
                ),
                "url": url_for("payments", casual_id=worker.id,
                               period_start=cycle_start.isoformat(),
                               period_end=cycle_end.isoformat()),
            })

        if (worker.pay_frequency or "Daily") == "Monthly":
            advance_due, advance_start, advance_end = worker_advance_due(worker, notice_today)
            days_to_advance = (advance_due - notice_today).days
            has_advance = SalaryAdvance.query.filter(
                SalaryAdvance.casual_id == worker.id,
                SalaryAdvance.cycle_start == advance_start,
                SalaryAdvance.cycle_end == advance_end,
                SalaryAdvance.status == "Active",
            ).first()
            if not has_advance and 0 <= days_to_advance <= 2:
                workforce_notices.append({
                    "type": "Advance",
                    "worker": worker.name,
                    "due": advance_due,
                    "message": f"Advance for {worker.name} is due " + (
                        "today." if days_to_advance == 0 else f"in {days_to_advance} day(s)."
                    ),
                    "url": url_for("advances"),
                })

    return render_template(
        "dashboard.html",
        period=period,
        stats=stats,
        recent=recent_purchases,
        recent_movements=recent_movements,
        top_suppliers=top_suppliers,
        alerts=alerts,
        charts=charts,
        workforce_notices=workforce_notices,
    )

@app.route("/users", methods=["GET","POST"])
@permission_required("users")
def users():
    if request.method == "POST":
        user = User(
            full_name=request.form["full_name"],
            username=request.form["username"],
            password_hash=generate_password_hash(request.form["password"]),
            role=request.form["role"],
            status=request.form.get("status","Active")
        )
        db.session.add(user); db.session.commit()
        log_action("CREATE", "Users", user.id, f"Created user {user.username} role {user.role}")
        flash("User created.")
        return redirect(url_for("users"))
    return render_template("users.html", rows=User.query.order_by(User.id.desc()).all(), roles=ROLE_PERMISSIONS.keys())

@app.route("/users/<int:id>/toggle", methods=["POST"])
@permission_required("users")
def user_toggle(id):
    user = User.query.get_or_404(id)
    if user.id == session["user_id"]:
        flash("You cannot disable your own active account.")
    else:
        user.status = "Inactive" if user.status == "Active" else "Active"
        db.session.commit()
        log_action("UPDATE", "Users", user.id, f"Status changed to {user.status}")
    return redirect(url_for("users"))

@app.route("/users/<int:id>/reset-password", methods=["POST"])
@permission_required("users")
def reset_password(id):
    user = User.query.get_or_404(id)
    user.password_hash = generate_password_hash(request.form["password"])
    db.session.commit()
    log_action("RESET_PASSWORD", "Users", user.id)
    flash("Password reset.")
    return redirect(url_for("users"))


@app.route("/users/<int:id>/edit", methods=["GET", "POST"])
@permission_required("users")
def user_edit(id):
    if session.get("role") != "Admin":
        abort(403)

    user = User.query.get_or_404(id)

    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        username = (request.form.get("username") or "").strip()
        role = request.form.get("role")
        status = request.form.get("status", "Active")

        if not full_name or not username:
            flash("Full name and username are required.")
            return redirect(url_for("user_edit", id=id))

        if role not in ROLE_PERMISSIONS:
            flash("Select a valid role.")
            return redirect(url_for("user_edit", id=id))

        duplicate = User.query.filter(
            User.id != user.id,
            func.lower(User.username) == username.lower()
        ).first()
        if duplicate:
            flash("That username is already in use.")
            return redirect(url_for("user_edit", id=id))

        if user.id == session.get("user_id") and status != "Active":
            flash("You cannot disable your own account.")
            return redirect(url_for("user_edit", id=id))

        old = f"{user.full_name}; {user.username}; {user.role}; {user.status}"
        user.full_name = full_name
        user.username = username
        user.role = role
        user.status = status

        new_password = (request.form.get("password") or "").strip()
        if new_password:
            user.password_hash = generate_password_hash(new_password)

        db.session.commit()
        new = f"{user.full_name}; {user.username}; {user.role}; {user.status}"
        log_action("EDIT", "Users", user.id, f"Before: {old} | After: {new}")
        flash("User updated successfully.")
        return redirect(url_for("users"))

    return render_template("user_edit.html", row=user, roles=ROLE_PERMISSIONS.keys())


@app.route("/users/<int:id>/delete", methods=["POST"])
@permission_required("users")
def user_delete(id):
    if session.get("role") != "Admin":
        abort(403)

    user = User.query.get_or_404(id)

    if user.id == session.get("user_id"):
        flash("You cannot delete the account you are currently using.")
        return redirect(url_for("users"))

    has_audit_history = AuditLog.query.filter_by(user_id=user.id).first() is not None

    if has_audit_history:
        user.status = "Inactive"
        db.session.commit()
        log_action(
            "DEACTIVATE", "Users", user.id,
            f"{user.username} was deactivated instead of deleted because audit history exists."
        )
        flash("This user has system history, so the account was deactivated instead of permanently deleted.")
        return redirect(url_for("users"))

    username = user.username
    db.session.delete(user)
    db.session.commit()
    log_action("DELETE", "Users", id, username)
    flash("User deleted permanently.")
    return redirect(url_for("users"))


@app.route("/audit")
@permission_required("users")
def audit():
    return render_template("audit.html", rows=AuditLog.query.order_by(AuditLog.id.desc()).limit(500).all())

@app.route("/suppliers", methods=["GET","POST"])
@permission_required("suppliers")
def suppliers():
    if request.method == "POST":
        s = Supplier(code=request.form["code"], name=request.form["name"], phone=request.form.get("phone"),
                     location=request.form.get("location"), status=request.form.get("status","Active"))
        db.session.add(s); db.session.commit(); log_action("CREATE","Suppliers",s.id)
        return redirect(url_for("suppliers"))
    return render_template("suppliers.html", rows=Supplier.query.order_by(Supplier.id.desc()).all(),
                           next_code=next_code(Supplier,"code","SUP",3))


@app.route("/suppliers/<int:id>/edit", methods=["GET", "POST"])
@permission_required("suppliers")
def supplier_edit(id):
    supplier = Supplier.query.get_or_404(id)

    if request.method == "POST":
        code = (request.form.get("code") or "").strip()
        name = (request.form.get("name") or "").strip()
        if not code or not name:
            flash("Supplier code and name are required.")
            return redirect(url_for("supplier_edit", id=id))

        duplicate = Supplier.query.filter(
            Supplier.id != supplier.id,
            func.lower(Supplier.code) == code.lower()
        ).first()
        if duplicate:
            flash("That supplier code is already in use.")
            return redirect(url_for("supplier_edit", id=id))

        old = f"{supplier.code}; {supplier.name}; {supplier.phone or '-'}; {supplier.location or '-'}; {supplier.status}"
        supplier.code = code
        supplier.name = name
        supplier.phone = request.form.get("phone")
        supplier.location = request.form.get("location")
        supplier.status = request.form.get("status", "Active")
        db.session.commit()

        new = f"{supplier.code}; {supplier.name}; {supplier.phone or '-'}; {supplier.location or '-'}; {supplier.status}"
        log_action("EDIT", "Suppliers", supplier.id, f"Before: {old} | After: {new}")
        flash("Supplier updated successfully.")
        return redirect(url_for("suppliers"))

    return render_template("supplier_edit.html", row=supplier)

@app.route("/suppliers/<int:id>/delete", methods=["POST"])
@permission_required("suppliers")
def supplier_delete(id):
    s = Supplier.query.get_or_404(id)
    if Purchase.query.filter_by(supplier_id=id).count():
        s.status = "Inactive"; db.session.commit(); log_action("DEACTIVATE","Suppliers",id)
    else:
        db.session.delete(s); db.session.commit(); log_action("DELETE","Suppliers",id)
    return redirect(url_for("suppliers"))

@app.route("/prices")
@permission_required("prices")
def prices():
    rows = PriceHistory.query.order_by(
        PriceHistory.effective_date.desc(), PriceHistory.id.desc()
    ).all()
    active = Purchase.query.filter_by(status="Active").all()
    good_kg = sum(float(p.good_weight or 0) for p in active)
    cherry_value = sum(float(p.good_weight or 0) * float(p.cherry_price or 0) for p in active)
    weighted_average = cherry_value / good_kg if good_kg else 0
    return render_template(
        "prices.html",
        rows=rows,
        weighted_average=weighted_average,
        weighted_kg=good_kg,
    )

@app.route("/batches", methods=["GET","POST"])
@permission_required("batches")
def batches():
    if request.method == "POST":
        b = Batch(
            batch_no=request.form["batch_no"],
            batch_date=datetime.strptime(request.form["batch_date"], "%Y-%m-%d").date(),
            process_type=request.form["process_type"],
            status=request.form.get("status","Open"),
            notes=request.form.get("notes")
        )
        db.session.add(b); db.session.commit(); log_action("CREATE","Batches",b.id)
        return redirect(url_for("batches"))
    return render_template("batches.html", rows=Batch.query.order_by(Batch.id.desc()).all(),
                           next_batch=next_code(Batch,"batch_no","STA",3))

@app.route("/batches/<int:batch_id>")
@permission_required("batches")
def batch_detail(batch_id):
    batch = db.get_or_404(Batch, batch_id)
    purchases = Purchase.query.filter_by(batch_id=batch.id).order_by(Purchase.purchase_date.desc(), Purchase.id.desc()).all()
    processing = Processing.query.filter_by(batch_id=batch.id).order_by(Processing.processing_date.desc()).all()
    drying = Drying.query.filter_by(batch_id=batch.id).order_by(Drying.start_date.desc()).all()
    stocks = CoffeeStock.query.filter_by(batch_id=batch.id).order_by(CoffeeStock.id.desc()).all()
    movements = CoffeeMovement.query.filter_by(batch_id=batch.id).order_by(CoffeeMovement.movement_date.desc()).all()
    active_purchases = [p for p in purchases if p.status != "Voided"]
    return render_template(
        "batch_detail.html", batch=batch, purchases=purchases, processing=processing,
        drying=drying, stocks=stocks, movements=movements,
        gross_weight=sum(p.gross_weight or 0 for p in active_purchases),
        good_weight=sum(p.good_weight or 0 for p in active_purchases),
        floaters_weight=sum(p.floaters_weight or 0 for p in active_purchases),
        purchase_total=sum(p.total_amount or 0 for p in active_purchases),
    )


@app.route("/batches/<int:batch_id>/edit", methods=["GET", "POST"])
@permission_required("batches")
def batch_edit(batch_id):
    batch = db.get_or_404(Batch, batch_id)
    if request.method == "POST":
        try:
            date = datetime.strptime(request.form.get("batch_date", ""), "%Y-%m-%d").date()
        except ValueError:
            flash("Enter a valid batch date.")
            return redirect(url_for("batch_edit", batch_id=batch.id))
        process_type = request.form.get("process_type", "").strip()
        status = request.form.get("status", "").strip()
        if process_type not in {"Natural", "Washed", "Other"} or status not in {"Open", "Processing", "Drying", "Closed"}:
            flash("Choose a valid process type and status.")
            return redirect(url_for("batch_edit", batch_id=batch.id))
        previous = f"date={batch.batch_date}, process={batch.process_type}, status={batch.status}, notes={batch.notes or ''}"
        batch.batch_date = date
        batch.process_type = process_type
        batch.status = status
        batch.notes = request.form.get("notes", "").strip()
        db.session.commit()
        log_action("UPDATE", "Batches", batch.id, details=f"Before: {previous}; after: date={date}, process={process_type}, status={status}")
        flash("Batch updated successfully. Related records have been preserved.")
        return redirect(url_for("batch_detail", batch_id=batch.id))
    return render_template("batch_edit.html", batch=batch)


@app.route("/purchases", methods=["GET","POST"])
@permission_required("purchases")
def purchases():
    if request.method == "POST":
        d = datetime.strptime(request.form["purchase_date"], "%Y-%m-%d").date()
        gross = float(request.form["gross_weight"])
        fl = float(request.form.get("floaters_weight") or 0)
        bought = request.form["floaters_bought"]
        cp = float(request.form.get("cherry_price") or 0)
        fp_entered = float(request.form.get("floater_price") or 0)

        if gross <= 0 or fl < 0 or fl > gross:
            flash("Check the weights. Floaters cannot be more than gross weight.")
            return redirect(url_for("purchases"))
        if cp <= 0:
            flash("Enter the cherry price agreed with this supplier.")
            return redirect(url_for("purchases"))
        if fp_entered < 0:
            flash("Floater price cannot be negative.")
            return redirect(url_for("purchases"))

        good = gross - fl
        fp = fp_entered if bought == "Yes" else 0

        p = Purchase(
            receipt_no=next_code(Purchase,"receipt_no","REC",6),
            purchase_date=d,
            batch_id=int(request.form["batch_id"]),
            supplier_id=int(request.form["supplier_id"]),
            gross_weight=gross,
            floaters_weight=fl,
            good_weight=good,
            floaters_bought=bought,
            cherry_price=cp,
            floater_price=fp,
            total_amount=good * cp + fl * fp,
            created_by=session["username"]
        )
        db.session.add(p)
        db.session.flush()

        price_row = PriceHistory(
            effective_date=d,
            cherry_price=cp,
            floater_price=fp,
            supplier_id=p.supplier_id,
            purchase_id=p.id,
            receipt_no=p.receipt_no,
            source="Purchase",
            status="Active",
            notes=f"Automatically recorded from {p.receipt_no}"
        )
        db.session.add(price_row)
        db.session.commit()

        log_action(
            "CREATE", "Purchases", p.id,
            f"{p.receipt_no}; cherry UGX {cp:,.0f}/kg; floater UGX {fp:,.0f}/kg"
        )
        return redirect(url_for("purchases"))

    return render_template(
        "purchases.html",
        rows=Purchase.query.order_by(Purchase.id.desc()).all(),
        suppliers=Supplier.query.filter_by(status="Active").order_by(Supplier.name).all(),
        batches=Batch.query.filter_by(status="Open").order_by(Batch.batch_date.desc()).all()
    )

@app.route("/purchase-receipt/<int:id>")
@permission_required("purchases")
def purchase_receipt(id):
    return render_template("purchase_receipt.html", row=Purchase.query.get_or_404(id))

@app.route("/purchases/<int:id>/edit", methods=["GET", "POST"])
@permission_required("purchases")
def purchase_edit(id):
    purchase = Purchase.query.get_or_404(id)
    if purchase.status == "Voided":
        flash("A voided purchase cannot be edited.")
        return redirect(url_for("purchases"))

    active_processing = Processing.query.filter_by(batch_id=purchase.batch_id, status="Active").first()
    if active_processing:
        flash("This purchase cannot be edited because its batch has already been processed. Void the processing record first.")
        return redirect(url_for("purchases"))

    if request.method == "POST":
        d = datetime.strptime(request.form["purchase_date"], "%Y-%m-%d").date()
        gross = float(request.form["gross_weight"])
        floaters = float(request.form.get("floaters_weight") or 0)
        bought = request.form["floaters_bought"]
        cp = float(request.form.get("cherry_price") or 0)
        fp_entered = float(request.form.get("floater_price") or 0)

        if gross <= 0 or floaters < 0 or floaters > gross:
            flash("Check the weights. Floaters cannot be more than the gross weight.")
            return redirect(url_for("purchase_edit", id=id))
        if cp <= 0:
            flash("Enter the cherry price agreed with this supplier.")
            return redirect(url_for("purchase_edit", id=id))
        if fp_entered < 0:
            flash("Floater price cannot be negative.")
            return redirect(url_for("purchase_edit", id=id))

        good = gross - floaters
        fp = fp_entered if bought == "Yes" else 0

        purchase.purchase_date = d
        purchase.batch_id = int(request.form["batch_id"])
        purchase.supplier_id = int(request.form["supplier_id"])
        purchase.gross_weight = gross
        purchase.floaters_weight = floaters
        purchase.good_weight = good
        purchase.floaters_bought = bought
        purchase.cherry_price = cp
        purchase.floater_price = fp
        purchase.total_amount = good * cp + floaters * fp

        price_row = PriceHistory.query.filter_by(purchase_id=purchase.id).first()
        if not price_row:
            price_row = PriceHistory(
                purchase_id=purchase.id,
                source="Purchase",
                status="Active",
            )
            db.session.add(price_row)

        price_row.effective_date = d
        price_row.cherry_price = cp
        price_row.floater_price = fp
        price_row.supplier_id = purchase.supplier_id
        price_row.receipt_no = purchase.receipt_no
        price_row.source = "Purchase"
        price_row.status = "Active"
        price_row.notes = f"Automatically updated from {purchase.receipt_no}"

        db.session.commit()
        log_action(
            "UPDATE", "Purchases", purchase.id,
            f"{purchase.receipt_no}; cherry UGX {cp:,.0f}/kg; floater UGX {fp:,.0f}/kg"
        )
        flash("Purchase and price history updated successfully.")
        return redirect(url_for("purchases"))

    return render_template(
        "purchase_edit.html",
        row=purchase,
        suppliers=Supplier.query.order_by(Supplier.name).all(),
        batches=Batch.query.order_by(Batch.batch_date.desc()).all(),
    )


@app.route("/purchases/<int:id>/void", methods=["POST"])
@permission_required("purchases")
def purchase_void(id):
    purchase = Purchase.query.get_or_404(id)
    if purchase.status == "Voided":
        flash("This purchase is already voided.")
        return redirect(url_for("purchases"))

    active_processing = Processing.query.filter_by(batch_id=purchase.batch_id, status="Active").first()
    if active_processing:
        flash("This purchase cannot be voided because its batch has already been processed. Void the processing record first.")
        return redirect(url_for("purchases"))

    reason = (request.form.get("void_reason") or "").strip()
    if not reason:
        flash("Enter a reason for voiding the purchase.")
        return redirect(url_for("purchases"))

    purchase.status = "Voided"
    purchase.void_reason = reason
    price_row = PriceHistory.query.filter_by(purchase_id=purchase.id).first()
    if price_row:
        price_row.status = "Voided"
        price_row.notes = f"Voided with {purchase.receipt_no}: {reason}"
    db.session.commit()
    log_action("VOID", "Purchases", purchase.id, f"{purchase.receipt_no}: {reason}")
    flash("Purchase voided. It will no longer count in totals or processing.")
    return redirect(url_for("purchases"))

@app.route("/purchases/<int:id>/delete", methods=["POST"])
@permission_required("purchases")
def purchase_delete(id):
    if session.get("role") != "Admin":
        abort(403)

    purchase = Purchase.query.get_or_404(id)
    active_processing = Processing.query.filter_by(batch_id=purchase.batch_id, status="Active").first()
    if active_processing:
        flash("This purchase cannot be permanently deleted because its batch has already been processed.")
        return redirect(url_for("purchases"))

    receipt_no = purchase.receipt_no
    price_row = PriceHistory.query.filter_by(purchase_id=purchase.id).first()
    if price_row:
        db.session.delete(price_row)
    db.session.delete(purchase)
    db.session.commit()
    log_action("DELETE", "Purchases", id, receipt_no)
    flash("Purchase permanently deleted.")
    return redirect(url_for("purchases"))

@app.route("/processing", methods=["GET", "POST"])
@permission_required("processing")
def processing():
    if request.method == "POST":
        batch_id = int(request.form["batch_id"])
        station_id = int(request.form.get("station_id") or 0)
        station = db.session.get(Station, station_id)
        if not station or station.status != "Active":
            flash("Select an active station where processing is taking place.")
            return redirect(url_for("processing"))
        if Processing.query.filter_by(batch_id=batch_id).first():
            flash("This batch already has a processing record. Open it and use Edit.")
            return redirect(url_for("processing"))

        input_weight = float(request.form["input_weight"] or 0)
        grade_a = float(request.form.get("grade_a_weight") or 0)
        grade_b = float(request.form.get("grade_b_weight") or 0)
        grade_c = float(request.form.get("grade_c_weight") or 0)
        total_sorted = grade_a + grade_b + grade_c

        if input_weight <= 0:
            flash("Weight entering processing must be greater than zero.")
            return redirect(url_for("processing"))
        if min(grade_a, grade_b, grade_c) < 0:
            flash("Grade weights cannot be negative.")
            return redirect(url_for("processing"))
        if total_sorted > input_weight:
            flash("The total of Grade A, B and C cannot exceed the weight entering processing.")
            return redirect(url_for("processing"))

        loss = input_weight - total_sorted
        outturn = (total_sorted / input_weight * 100) if input_weight else 0
        record = Processing(
            processing_no=next_code(Processing, "processing_no", "PRO", 6),
            processing_date=datetime.strptime(request.form["processing_date"], "%Y-%m-%d").date(),
            batch_id=batch_id,
            station_id=station.id,
            input_weight=input_weight,
            grade_a_weight=grade_a,
            grade_b_weight=grade_b,
            grade_c_weight=grade_c,
            total_sorted_weight=total_sorted,
            processing_loss=loss,
            outturn_percent=outturn,
            moisture=float(request.form["moisture"]) if request.form.get("moisture") else None,
            processed_by=request.form.get("processed_by"),
            notes=request.form.get("notes"),
            created_by=session.get("username")
        )
        # Every sorted grade enters drying immediately at the processing station.
        # Use a deterministic station-specific area so stock is never placed at
        # a different station, and keep all records in one database transaction.
        drying_area = Location.query.filter_by(
            station_id=station.id, location_type="Drying Area", status="Active"
        ).order_by(Location.id).first()
        if not drying_area:
            flash("Set up an active Drying Area at this processing station before saving processing.")
            return redirect(url_for("processing"))

        db.session.add(record)
        db.session.flush()
        created_drying = []
        for grade_name, grade_weight in (
            ("Grade A", grade_a), ("Grade B", grade_b), ("Grade C", grade_c)
        ):
            if grade_weight <= 0:
                continue
            drying_row = Drying(
                drying_no=next_code(Drying, "drying_no", "DRY", 6),
                processing_id=record.id,
                batch_id=batch_id,
                grade=grade_name,
                start_date=record.processing_date,
                input_weight=grade_weight,
                dry_weight=None,
                drying_loss=0,
                outturn_percent=0,
                moisture=record.moisture,
                drying_location=drying_area.name,
                dried_by=None,
                drying_status="Drying",
                notes="Automatically created from processing " + record.processing_no,
                created_by=session.get("username"),
            )
            db.session.add(drying_row)
            db.session.flush()
            db.session.add(CoffeeStock(
                drying_id=drying_row.id,
                batch_id=batch_id,
                grade=grade_name,
                location_id=drying_area.id,
                weight=grade_weight,
                moisture=record.moisture,
                stock_status="Drying",
            ))
            created_drying.append(drying_row.drying_no)
        batch = db.session.get(Batch, batch_id)
        if batch:
            batch.status = "Drying" if created_drying else "Processing"
        db.session.commit()
        log_action("CREATE", "Processing", record.id, record.processing_no)
        flash(f"Processing saved. {len(created_drying)} drying record(s) and their drying-area stock were created automatically.")
        return redirect(url_for("processing"))

    batches = Batch.query.order_by(Batch.batch_date.desc(), Batch.id.desc()).all()
    purchase_totals = {}
    for batch in batches:
        total = db.session.query(func.coalesce(func.sum(Purchase.good_weight), 0)).filter(
            Purchase.batch_id == batch.id, Purchase.status == "Active"
        ).scalar()
        purchase_totals[batch.id] = float(total or 0)

    return render_template(
        "processing.html",
        rows=Processing.query.order_by(Processing.id.desc()).all(),
        batches=batches,
        purchase_totals=purchase_totals,
        next_processing=next_code(Processing, "processing_no", "PRO", 6),
        stations=Station.query.filter_by(status="Active").order_by(Station.name).all(),
    )

@app.route("/processing/<int:id>/edit", methods=["GET", "POST"])
@permission_required("processing")
def processing_edit(id):
    record = Processing.query.get_or_404(id)
    if record.status == "Voided":
        flash("A voided processing record cannot be edited.")
        return redirect(url_for("processing"))
    if Drying.query.filter_by(processing_id=record.id, status="Active").first():
        flash("This processing record cannot be edited because drying has already started. Void the drying record first.")
        return redirect(url_for("processing"))

    if request.method == "POST":
        station_id = int(request.form.get("station_id") or 0)
        station = db.session.get(Station, station_id)
        if not station or station.status != "Active":
            flash("Select an active processing station.")
            return redirect(url_for("processing_edit", id=id))
        input_weight = float(request.form["input_weight"] or 0)
        grade_a = float(request.form.get("grade_a_weight") or 0)
        grade_b = float(request.form.get("grade_b_weight") or 0)
        grade_c = float(request.form.get("grade_c_weight") or 0)
        total_sorted = grade_a + grade_b + grade_c

        if input_weight <= 0 or min(grade_a, grade_b, grade_c) < 0 or total_sorted > input_weight:
            flash("Check the weights. Grade totals cannot exceed the input weight.")
            return redirect(url_for("processing_edit", id=id))

        record.processing_date = datetime.strptime(request.form["processing_date"], "%Y-%m-%d").date()
        record.station_id = station.id
        record.input_weight = input_weight
        record.grade_a_weight = grade_a
        record.grade_b_weight = grade_b
        record.grade_c_weight = grade_c
        record.total_sorted_weight = total_sorted
        record.processing_loss = input_weight - total_sorted
        record.outturn_percent = total_sorted / input_weight * 100
        record.moisture = float(request.form["moisture"]) if request.form.get("moisture") else None
        record.processed_by = request.form.get("processed_by")
        record.notes = request.form.get("notes")
        db.session.commit()
        log_action("UPDATE", "Processing", record.id, record.processing_no)
        flash("Processing record updated.")
        return redirect(url_for("processing"))

    return render_template(
        "processing_edit.html",
        row=record,
        stations=Station.query.filter_by(status="Active").order_by(Station.name).all(),
    )

@app.route("/processing/<int:id>/void", methods=["POST"])
@permission_required("processing")
def processing_void(id):
    record = Processing.query.get_or_404(id)
    if Drying.query.filter_by(processing_id=record.id, status="Active").first():
        flash("This processing record cannot be voided because drying has already started. Void the drying record first.")
        return redirect(url_for("processing"))
    reason = (request.form.get("void_reason") or "").strip()
    if not reason:
        flash("Enter a reason before voiding the record.")
        return redirect(url_for("processing"))
    record.status = "Voided"
    record.void_reason = reason
    db.session.commit()
    log_action("VOID", "Processing", record.id, reason)
    flash("Processing record voided. It remains in the audit history.")
    return redirect(url_for("processing"))

@app.route("/processing/<int:id>")
@permission_required("processing")
def processing_detail(id):
    return render_template("processing_detail.html", row=Processing.query.get_or_404(id))


def grade_source_weight(processing_record, grade):
    return {
        "Grade A": processing_record.grade_a_weight,
        "Grade B": processing_record.grade_b_weight,
        "Grade C": processing_record.grade_c_weight,
    }.get(grade, 0)

@app.route("/drying", methods=["GET", "POST"])
@permission_required("drying")
def drying():
    active_processes = Processing.query.filter_by(status="Active").order_by(
        Processing.processing_date.desc(), Processing.id.desc()
    ).all()

    if request.method == "POST":
        processing_id = int(request.form["processing_id"])
        process = Processing.query.get_or_404(processing_id)
        grade = request.form["grade"]
        if grade not in {"Grade A", "Grade B", "Grade C"}:
            flash("Select a valid grade.")
            return redirect(url_for("drying"))

        source_weight = float(grade_source_weight(process, grade) or 0)
        if source_weight <= 0:
            flash(f"{grade} has no weight in this processing record.")
            return redirect(url_for("drying"))

        existing = Drying.query.filter_by(
            processing_id=processing_id, grade=grade, status="Active"
        ).first()
        if existing:
            flash(f"An active drying record already exists for {grade} in this batch. Open it and use Edit.")
            return redirect(url_for("drying"))

        input_weight = float(request.form.get("input_weight") or 0)
        dry_weight_text = request.form.get("dry_weight")
        dry_weight = float(dry_weight_text) if dry_weight_text else None
        if input_weight <= 0 or input_weight > source_weight:
            flash(f"Input weight must be greater than zero and cannot exceed the sorted {grade} weight of {source_weight:,.2f} kg.")
            return redirect(url_for("drying"))
        if dry_weight is not None and (dry_weight < 0 or dry_weight > input_weight):
            flash("Dry weight cannot be negative or greater than the input weight.")
            return redirect(url_for("drying"))

        drying_location_id = int(request.form.get("drying_location_id") or 0)
        drying_location = db.session.get(Location, drying_location_id)
        if not drying_location or drying_location.status != "Active" or drying_location.location_type != "Drying Area":
            flash("Select an active drying area.")
            return redirect(url_for("drying"))
        if process.station_id and drying_location.station_id != process.station_id:
            flash("The drying area must belong to the same station where this processing record started.")
            return redirect(url_for("drying"))

        start_date = datetime.strptime(request.form["start_date"], "%Y-%m-%d").date()
        end_text = request.form.get("end_date")
        end_date = datetime.strptime(end_text, "%Y-%m-%d").date() if end_text else None
        if end_date and end_date < start_date:
            flash("End date cannot be earlier than the start date.")
            return redirect(url_for("drying"))

        drying_status = "Completed" if dry_weight is not None and end_date else "Drying"
        loss = input_weight - dry_weight if dry_weight is not None else 0
        outturn = dry_weight / input_weight * 100 if dry_weight is not None and input_weight else 0
        row = Drying(
            drying_no=next_code(Drying, "drying_no", "DRY", 6),
            processing_id=process.id,
            batch_id=process.batch_id,
            grade=grade,
            start_date=start_date,
            end_date=end_date,
            input_weight=input_weight,
            dry_weight=dry_weight,
            drying_loss=loss,
            outturn_percent=outturn,
            moisture=float(request.form["moisture"]) if request.form.get("moisture") else None,
            drying_location=drying_location.name,
            dried_by=request.form.get("dried_by"),
            drying_status=drying_status,
            notes=request.form.get("notes"),
            created_by=session.get("username")
        )
        db.session.add(row)
        process.batch.status = "Drying"
        db.session.commit()
        log_action("CREATE", "Drying", row.id, row.drying_no)
        flash("Drying record saved successfully.")
        return redirect(url_for("drying"))

    ensure_initial_stock()
    finishable_ids = {
        stock.drying_id for stock in CoffeeStock.query.join(Location).filter(
            CoffeeStock.weight > 0.0001, Location.location_type != "Final Warehouse"
        ).all()
    }
    grade_weights = {
        p.id: {
            "Grade A": float(p.grade_a_weight or 0),
            "Grade B": float(p.grade_b_weight or 0),
            "Grade C": float(p.grade_c_weight or 0),
        } for p in active_processes
    }
    return render_template(
        "drying.html",
        rows=Drying.query.order_by(Drying.id.desc()).all(),
        processes=active_processes,
        grade_weights=grade_weights,
        finishable_ids=finishable_ids,
        next_drying=next_code(Drying, "drying_no", "DRY", 6),
        drying_locations=Location.query.join(Station).filter(
            Location.status == "Active",
            Location.location_type == "Drying Area",
            Station.status == "Active",
        ).order_by(Station.name, Location.name).all(),
    )


def refresh_drying_completion(drying_record):
    """Refresh drying totals using wet input consumed and actual dry output stored."""
    finished_movements = CoffeeMovement.query.filter(
        CoffeeMovement.drying_id == drying_record.id,
        CoffeeMovement.status == "Active",
        CoffeeMovement.movement_type.like("Finished Drying%"),
    ).all()
    dry_output = sum(float(m.weight or 0) for m in finished_movements)
    wet_consumed = sum(float(m.source_weight if m.source_weight is not None else m.weight or 0) for m in finished_movements)

    unfinished_weight = db.session.query(func.coalesce(func.sum(CoffeeStock.weight), 0.0)).filter(
        CoffeeStock.drying_id == drying_record.id,
        CoffeeStock.weight > 0.0001,
        ~CoffeeStock.stock_status.in_(["Finished Dry", "Stored"]),
    ).scalar() or 0.0

    drying_record.dry_weight = dry_output
    drying_record.outturn_percent = (
        dry_output / float(drying_record.input_weight) * 100
        if drying_record.input_weight else 0
    )
    drying_record.drying_loss = max(0, wet_consumed - dry_output)
    if float(unfinished_weight) <= 0.0001 and dry_output > 0:
        drying_record.drying_status = "Completed"
        drying_record.drying_loss = max(0, float(drying_record.input_weight or 0) - dry_output)
    elif dry_output > 0:
        drying_record.drying_status = "Partially Completed"
    else:
        drying_record.drying_status = "Drying"
    return dry_output, float(unfinished_weight)


@app.route("/drying/<int:id>/finish", methods=["GET", "POST"])
@permission_required("drying")
def finish_drying(id):
    ensure_initial_stock()
    row = Drying.query.get_or_404(id)
    if row.status == "Voided":
        flash("A voided drying record cannot be completed.")
        return redirect(url_for("drying"))

    source_stocks = CoffeeStock.query.join(Location).filter(
        CoffeeStock.drying_id == row.id,
        CoffeeStock.weight > 0.0001,
        Location.location_type != "Final Warehouse",
        ~CoffeeStock.stock_status.in_(["Finished Dry", "Stored"]),
    ).order_by(Location.station_id, Location.name).all()
    destinations = Location.query.join(Station).filter(
        Location.status == "Active",
        Station.status == "Active",
        Location.location_type.in_(["Temporary Storage", "Final Warehouse"]),
    ).order_by(Station.name, Location.location_type, Location.name).all()

    if request.method == "POST":
        source = CoffeeStock.query.get_or_404(int(request.form["source_stock_id"]))
        destination = Location.query.get_or_404(int(request.form["to_location_id"]))
        if source.drying_id != row.id or source.weight <= 0.0001:
            flash("Select an available coffee balance from this drying record.")
            return redirect(url_for("finish_drying", id=id))
        if source.location.location_type == "Final Warehouse":
            flash("This coffee is already in a final warehouse.")
            return redirect(url_for("finish_drying", id=id))
        if destination.status != "Active" or not destination.station or destination.station.status != "Active":
            flash("Select an active destination station and location.")
            return redirect(url_for("finish_drying", id=id))
        if destination.location_type not in {"Temporary Storage", "Final Warehouse"}:
            flash("Finished coffee can only be sent to temporary storage or a final warehouse.")
            return redirect(url_for("finish_drying", id=id))
        if source.location_id == destination.id:
            flash("Choose a different destination location.")
            return redirect(url_for("finish_drying", id=id))

        wet_weight = float(request.form.get("wet_weight") or 0)
        dry_weight = float(request.form.get("dry_weight") or 0)
        if wet_weight <= 0 or wet_weight > float(source.weight or 0) + 0.0001:
            flash(f"Wet weight being finished must be greater than zero and cannot exceed {source.weight:,.2f} kg.")
            return redirect(url_for("finish_drying", id=id))
        if dry_weight <= 0 or dry_weight > wet_weight + 0.0001:
            flash("Dry weight must be greater than zero and cannot exceed the wet weight being finished.")
            return redirect(url_for("finish_drying", id=id))

        movement_date = datetime.strptime(request.form["movement_date"], "%Y-%m-%d").date()
        moisture = float(request.form["moisture"]) if request.form.get("moisture") else source.moisture
        destination_stock = CoffeeStock.query.filter_by(
            drying_id=source.drying_id, location_id=destination.id
        ).first()
        old_destination_weight = float(destination_stock.weight or 0) if destination_stock else 0
        if not destination_stock:
            destination_stock = CoffeeStock(
                drying_id=source.drying_id,
                batch_id=source.batch_id,
                grade=source.grade,
                location_id=destination.id,
                weight=0,
                moisture=moisture,
            )
            db.session.add(destination_stock)
        new_total = old_destination_weight + dry_weight
        if moisture is not None:
            old_moisture = float(destination_stock.moisture if destination_stock.moisture is not None else moisture)
            destination_stock.moisture = (
                ((old_destination_weight * old_moisture) + (dry_weight * moisture)) / new_total
                if new_total else moisture
            )
        destination_stock.weight = new_total
        destination_stock.stock_status = "Stored" if destination.location_type == "Final Warehouse" else "Finished Dry"
        source.weight = max(0, float(source.weight or 0) - wet_weight)
        source.stock_status = stock_status_for_location(source.location.location_type)

        cross_station = source.location.station_id != destination.station_id
        movement_type = "Finished Drying - Station Transfer" if cross_station else "Finished Drying - Storage"
        movement = CoffeeMovement(
            movement_no=next_code(CoffeeMovement, "movement_no", "MOV", 6),
            drying_id=source.drying_id,
            batch_id=source.batch_id,
            grade=source.grade,
            from_location_id=source.location_id,
            to_location_id=destination.id,
            movement_date=movement_date,
            weight=dry_weight,
            source_weight=wet_weight,
            moisture=moisture,
            movement_type=movement_type,
            reason=request.form.get("remarks"),
            moved_by=request.form.get("stored_by") or request.form.get("dispatched_by"),
            created_by=session.get("username"),
        )
        db.session.add(movement)
        db.session.flush()

        transfer = None
        if cross_station:
            if not source.location.station_id or not destination.station_id:
                db.session.rollback()
                flash("Both the sending and receiving locations must belong to a station.")
                return redirect(url_for("finish_drying", id=id))
            transfer = StationTransfer(
                transfer_no=next_code(StationTransfer, "transfer_no", "TRF", 6),
                movement_id=movement.id,
                from_station_id=source.location.station_id,
                to_station_id=destination.station_id,
                number_of_bags=int(request.form["number_of_bags"]) if request.form.get("number_of_bags") else None,
                vehicle_no=request.form.get("vehicle_no"),
                driver_name=request.form.get("driver_name"),
                driver_phone=request.form.get("driver_phone"),
                dispatch_time=request.form.get("dispatch_time"),
                arrival_time=request.form.get("arrival_time"),
                dispatched_by=request.form.get("dispatched_by") or request.form.get("stored_by"),
                received_by=request.form.get("received_by"),
                authorized_by=request.form.get("authorized_by"),
            )
            db.session.add(transfer)

        warehouse_weight, unfinished_weight = refresh_drying_completion(row)
        if row.drying_status == "Completed":
            row.end_date = movement_date
        elif row.drying_status == "Partially Completed":
            row.end_date = None
        row.moisture = moisture if moisture is not None else row.moisture
        row.dried_by = request.form.get("stored_by") or row.dried_by
        row.batch.status = "Stored" if destination.location_type == "Final Warehouse" else "Temporary Storage"
        db.session.commit()
        log_action("CREATE", "Finish Drying", movement.id, movement.movement_no)
        flash(f"{dry_weight:,.2f} kg dry coffee stored from {wet_weight:,.2f} kg wet coffee at {destination.station.name} · {destination.name}.")
        if transfer:
            flash(f"Transfer {transfer.transfer_no} was created. You can print its moving form from Station Transfers.")
        else:
            flash(f"Movement {movement.movement_no} was saved. You can print its moving form from Storage & Inventory.")
        return redirect(url_for("drying"))

    current_total_weight = db.session.query(func.coalesce(func.sum(CoffeeStock.weight), 0.0)).filter(
        CoffeeStock.drying_id == row.id,
        CoffeeStock.weight > 0.0001,
    ).scalar() or 0.0
    current_outturn = (
        float(current_total_weight) / float(row.input_weight or 0) * 100
        if row.input_weight else 0
    )
    return render_template(
        "finish_drying.html",
        row=row,
        source_stocks=source_stocks,
        destinations=destinations,
        today=datetime.utcnow().date().isoformat(),
        current_total_weight=float(current_total_weight),
        current_outturn=current_outturn,
    )


@app.route("/drying/<int:id>/edit", methods=["GET", "POST"])
@permission_required("drying")
def drying_edit(id):
    row = Drying.query.get_or_404(id)
    if row.status == "Voided":
        flash("A voided drying record cannot be edited.")
        return redirect(url_for("drying"))

    source_weight = float(grade_source_weight(row.processing, row.grade) or 0)
    if request.method == "POST":
        input_weight = float(request.form.get("input_weight") or 0)
        dry_text = request.form.get("dry_weight")
        dry_weight = float(dry_text) if dry_text else None
        if input_weight <= 0 or input_weight > source_weight:
            flash(f"Input weight cannot exceed the sorted {row.grade} weight of {source_weight:,.2f} kg.")
            return redirect(url_for("drying_edit", id=id))
        if dry_weight is not None and (dry_weight < 0 or dry_weight > input_weight):
            flash("Dry weight cannot be negative or greater than input weight.")
            return redirect(url_for("drying_edit", id=id))

        start_date = datetime.strptime(request.form["start_date"], "%Y-%m-%d").date()
        end_text = request.form.get("end_date")
        end_date = datetime.strptime(end_text, "%Y-%m-%d").date() if end_text else None
        if end_date and end_date < start_date:
            flash("End date cannot be earlier than start date.")
            return redirect(url_for("drying_edit", id=id))

        row.start_date = start_date
        row.end_date = end_date
        row.input_weight = input_weight
        row.dry_weight = dry_weight
        row.drying_loss = input_weight - dry_weight if dry_weight is not None else 0
        row.outturn_percent = dry_weight / input_weight * 100 if dry_weight is not None else 0
        row.moisture = float(request.form["moisture"]) if request.form.get("moisture") else None
        row.drying_location = request.form.get("drying_location")
        row.dried_by = request.form.get("dried_by")
        row.drying_status = "Completed" if dry_weight is not None and end_date else "Drying"
        row.notes = request.form.get("notes")
        db.session.commit()
        log_action("UPDATE", "Drying", row.id, row.drying_no)
        flash("Drying record updated successfully.")
        return redirect(url_for("drying"))

    return render_template("drying_edit.html", row=row, source_weight=source_weight)

@app.route("/drying/<int:id>/void", methods=["POST"])
@permission_required("drying")
def drying_void(id):
    row = Drying.query.get_or_404(id)
    reason = (request.form.get("void_reason") or "").strip()
    if not reason:
        flash("Enter a reason before voiding the drying record.")
        return redirect(url_for("drying"))
    row.status = "Voided"
    row.void_reason = reason
    db.session.commit()
    log_action("VOID", "Drying", row.id, f"{row.drying_no}: {reason}")
    flash("Drying record voided. It remains in the audit history.")
    return redirect(url_for("drying"))

@app.route("/drying/<int:id>")
@permission_required("drying")
def drying_detail(id):
    return render_template("drying_detail.html", row=Drying.query.get_or_404(id))


def stock_status_for_location(location_type):
    return {
        "Drying Area": "Drying",
        "Temporary Storage": "Temporary Storage",
        "Final Warehouse": "Final Storage",
    }.get(location_type, "In Transit")


def ensure_initial_stock():
    """Create a starting inventory balance for existing active drying records.
    This adds records only and never changes purchase, processing or drying data.
    """
    changed = False
    active_drying = Drying.query.filter_by(status="Active").all()
    for row in active_drying:
        existing = CoffeeStock.query.filter_by(drying_id=row.id).first()
        movement = CoffeeMovement.query.filter_by(drying_id=row.id, status="Active").first()
        if existing or movement:
            continue
        location_name = (row.drying_location or "Unspecified Drying Area").strip()
        station_id = row.processing.station_id if row.processing and row.processing.station_id else None
        location_query = Location.query.filter(func.lower(Location.name) == location_name.lower())
        if station_id:
            location_query = location_query.filter(Location.station_id == station_id)
        location = location_query.first()
        if not location:
            fallback_station = db.session.get(Station, station_id) if station_id else Station.query.order_by(Station.id).first()
            location = Location(
                name=location_name,
                location_type="Drying Area",
                status="Active",
                station_id=fallback_station.id if fallback_station else None,
            )
            db.session.add(location)
            db.session.flush()
        starting_weight = float(row.dry_weight if row.drying_status == "Completed" and row.dry_weight is not None else row.input_weight or 0)
        if starting_weight <= 0:
            continue
        stock = CoffeeStock(
            drying_id=row.id,
            batch_id=row.batch_id,
            grade=row.grade,
            location_id=location.id,
            weight=starting_weight,
            moisture=row.moisture,
            stock_status="Drying" if row.drying_status != "Completed" else "Fully Dry",
        )
        db.session.add(stock)
        changed = True
    if changed:
        db.session.commit()


@app.route("/stations", methods=["GET", "POST"])
@permission_required("stations")
def stations():
    if request.method == "POST":
        code = (request.form.get("code") or "").strip().upper()
        name = (request.form.get("name") or "").strip()
        if not code or not name:
            flash("Enter both station code and station name.")
            return redirect(url_for("stations"))
        if Station.query.filter((func.lower(Station.code) == code.lower()) | (func.lower(Station.name) == name.lower())).first():
            flash("A station with this code or name already exists.")
            return redirect(url_for("stations"))
        row = Station(code=code, name=name, district=request.form.get("district"), notes=request.form.get("notes"))
        db.session.add(row)
        db.session.commit()
        log_action("CREATE", "Stations", row.id, f"{row.code} - {row.name}")
        flash("Station added successfully.")
        return redirect(url_for("stations"))
    rows = Station.query.order_by(Station.name).all()
    counts = dict(db.session.query(Location.station_id, func.count(Location.id)).group_by(Location.station_id).all())
    return render_template("stations.html", rows=rows, counts=counts)

@app.route("/stations/<int:id>/edit", methods=["GET", "POST"])
@permission_required("stations")
def station_edit(id):
    row = Station.query.get_or_404(id)
    if request.method == "POST":
        code = (request.form.get("code") or "").strip().upper()
        name = (request.form.get("name") or "").strip()
        district = (request.form.get("district") or "").strip() or None
        notes = (request.form.get("notes") or "").strip() or None

        if not code or not name:
            flash("Enter both station code and station name.")
            return render_template("station_edit.html", row=row)

        duplicate = Station.query.filter(
            Station.id != row.id,
            (func.lower(Station.code) == code.lower()) |
            (func.lower(Station.name) == name.lower())
        ).first()
        if duplicate:
            flash("Another station already uses this code or name.")
            return render_template("station_edit.html", row=row)

        old_label = f"{row.code} - {row.name}"
        row.code = code
        row.name = name
        row.district = district
        row.notes = notes
        db.session.commit()
        log_action("UPDATE", "Stations", row.id, f"{old_label} changed to {row.code} - {row.name}")
        flash("Station updated successfully. Existing locations, inventory and transfers remain linked to it.")
        return redirect(url_for("stations"))

    return render_template("station_edit.html", row=row)


@app.route("/stations/<int:id>/toggle", methods=["POST"])
@permission_required("stations")
def station_toggle(id):
    row = Station.query.get_or_404(id)
    row.status = "Inactive" if row.status == "Active" else "Active"
    db.session.commit()
    log_action("UPDATE", "Stations", row.id, f"Status changed to {row.status}")
    flash("Station status updated.")
    return redirect(url_for("stations"))

@app.route("/station-transfers", methods=["GET", "POST"])
@permission_required("transfers")
def station_transfers():
    ensure_initial_stock()
    if request.method == "POST":
        source_ids = request.form.getlist("source_stock_id[]")
        destination_ids = request.form.getlist("to_location_id[]")
        weights = request.form.getlist("weight[]")
        moistures = request.form.getlist("moisture[]")
        bags = request.form.getlist("number_of_bags[]")

        if not source_ids or not (len(source_ids) == len(destination_ids) == len(weights) == len(moistures) == len(bags)):
            flash("Add at least one complete coffee line to the transfer.")
            return redirect(url_for("station_transfers"))
        if len(set(source_ids)) != len(source_ids):
            flash("The same inventory balance cannot be selected twice on one transfer form.")
            return redirect(url_for("station_transfers"))

        prepared = []
        from_station_id = None
        to_station_id = None
        try:
            for index, source_id in enumerate(source_ids):
                source = db.session.get(CoffeeStock, int(source_id))
                destination = db.session.get(Location, int(destination_ids[index]))
                if not source or not destination:
                    raise ValueError(f"Coffee line {index + 1} contains an invalid stock or destination.")
                if not source.location.station_id or not destination.station_id:
                    raise ValueError(f"Coffee line {index + 1} must use locations linked to stations.")
                if source.location.station_id == destination.station_id:
                    raise ValueError(f"Coffee line {index + 1} must move to a different station.")
                if from_station_id is None:
                    from_station_id = source.location.station_id
                    to_station_id = destination.station_id
                elif source.location.station_id != from_station_id or destination.station_id != to_station_id:
                    raise ValueError("All coffee lines on one transfer form must move between the same sending and receiving stations.")

                weight = float(weights[index] or 0)
                available = float(source.weight or 0)
                if weight <= 0 or weight > available + 0.0001:
                    raise ValueError(f"Line {index + 1}: transfer weight must be above zero and cannot exceed {available:,.2f} kg.")
                moisture = float(moistures[index]) if moistures[index] else source.moisture
                bag_count = int(bags[index]) if bags[index] else None
                prepared.append((source, destination, weight, moisture, bag_count))

            document = StationTransferDocument(
                transfer_no=next_code(StationTransferDocument, "transfer_no", "TRF", 6),
                transfer_date=datetime.strptime(request.form["transfer_date"], "%Y-%m-%d").date(),
                from_station_id=from_station_id,
                to_station_id=to_station_id,
                vehicle_no=request.form.get("vehicle_no"),
                driver_name=request.form.get("driver_name"),
                driver_phone=request.form.get("driver_phone"),
                dispatch_time=request.form.get("dispatch_time"),
                arrival_time=request.form.get("arrival_time"),
                dispatched_by=request.form.get("dispatched_by"),
                received_by=request.form.get("received_by"),
                authorized_by=request.form.get("authorized_by"),
                remarks=request.form.get("remarks"),
                status="In Transit",
                created_by=session.get("username"),
            )
            db.session.add(document)
            db.session.flush()

            total_weight = 0
            for source, destination, weight, moisture, bag_count in prepared:
                # At dispatch, remove coffee from the sending location. The receiving
                # station adds the actual received weight only when it confirms receipt.
                source.weight = max(0, float(source.weight or 0) - weight)

                movement = CoffeeMovement(
                    movement_no=next_code(CoffeeMovement, "movement_no", "MOV", 6),
                    drying_id=source.drying_id, batch_id=source.batch_id, grade=source.grade,
                    from_location_id=source.location_id, to_location_id=destination.id,
                    movement_date=document.transfer_date, weight=weight, moisture=moisture,
                    movement_type="Station Transfer", reason=document.remarks,
                    moved_by=document.dispatched_by, created_by=session.get("username")
                )
                db.session.add(movement)
                db.session.flush()
                db.session.add(StationTransferItem(document_id=document.id, movement_id=movement.id, number_of_bags=bag_count))
                batch = db.session.get(Batch, source.batch_id)
                if batch:
                    batch.status = "Transferred to " + destination.station.name
                total_weight += weight

            db.session.commit()
            log_action("CREATE", "Station Transfer", document.id, f"{document.transfer_no}: {len(prepared)} lines, {total_weight:,.2f} kg")
            flash(f"{document.transfer_no} dispatched with {len(prepared)} coffee lines totalling {total_weight:,.2f} kg. It is awaiting receipt at {document.to_station.name}.")
            return redirect(url_for("station_transfer_document_print", id=document.id))
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            flash(str(exc))
            return redirect(url_for("station_transfers"))
        except Exception:
            db.session.rollback()
            app.logger.exception("Station transfer save failed")
            flash("The station transfer could not be saved. No inventory was changed. Please review the lines and try again.")
            return redirect(url_for("station_transfers"))

    stocks = CoffeeStock.query.join(Location).filter(CoffeeStock.weight > 0.0001, Location.station_id.isnot(None)).order_by(CoffeeStock.updated_at.desc()).all()
    destinations = Location.query.join(Station).filter(Location.status == "Active", Station.status == "Active").order_by(Station.name, Location.location_type, Location.name).all()
    documents = StationTransferDocument.query.order_by(StationTransferDocument.id.desc()).limit(200).all()
    legacy_rows = StationTransfer.query.order_by(StationTransfer.id.desc()).limit(100).all()
    return render_template(
        "station_transfers.html", stocks=stocks, destinations=destinations,
        documents=documents, legacy_rows=legacy_rows,
        next_transfer=next_code(StationTransferDocument, "transfer_no", "TRF", 6)
    )


@app.route("/station-transfers/<int:id>/receive", methods=["GET", "POST"])
@permission_required("transfers")
def legacy_station_transfer_receive(id):
    row = StationTransfer.query.get_or_404(id)
    if row.received_date or row.status == "Received":
        flash("This earlier transfer has already been received.")
        return redirect(url_for("station_transfers"))

    movement = row.movement
    destination_stock = CoffeeStock.query.filter_by(
        drying_id=movement.drying_id, location_id=movement.to_location_id
    ).first()

    if request.method == "POST":
        try:
            received_weight = float(request.form.get("received_weight") or 0)
            if received_weight < 0:
                raise ValueError("Received weight cannot be negative.")
            received_moisture = float(request.form["received_moisture"]) if request.form.get("received_moisture") else movement.moisture
            received_bags = int(request.form["received_bags"]) if request.form.get("received_bags") else None
            received_by = (request.form.get("received_by") or "").strip()
            if not received_by:
                raise ValueError("Enter the name of the person receiving the coffee.")
            received_date = datetime.strptime(request.form["received_date"], "%Y-%m-%d").date()

            dispatched_weight = float(movement.weight or 0)
            difference = received_weight - dispatched_weight

            # Earlier transfers were credited to destination inventory immediately.
            # Adjust only by the difference so the coffee is not counted twice.
            if not destination_stock:
                destination_stock = CoffeeStock(
                    drying_id=movement.drying_id,
                    batch_id=movement.batch_id,
                    grade=movement.grade,
                    location_id=movement.to_location_id,
                    weight=0,
                    moisture=received_moisture,
                    stock_status=stock_status_for_location(movement.to_location.location_type),
                )
                db.session.add(destination_stock)
                db.session.flush()

            revised_weight = float(destination_stock.weight or 0) + difference
            if revised_weight < -0.0001:
                raise ValueError(
                    "The received shortage is greater than the coffee currently available at the destination. "
                    "Some of this coffee may already have moved onward."
                )
            destination_stock.weight = max(0, revised_weight)
            if received_moisture is not None:
                destination_stock.moisture = received_moisture

            row.received_date = received_date
            row.received_weight = received_weight
            row.received_moisture = received_moisture
            row.received_bags = received_bags
            row.weight_difference = difference
            row.received_by = received_by
            row.receipt_notes = request.form.get("receipt_notes")
            row.arrival_time = request.form.get("arrival_time") or row.arrival_time
            row.status = "Received"
            db.session.commit()
            log_action("RECEIVE", "Station Transfer", row.id, f"{row.transfer_no}: sent {dispatched_weight:,.2f} kg, received {received_weight:,.2f} kg")
            flash(f"{row.transfer_no} received successfully. Difference: {difference:+,.2f} kg.")
            return redirect(url_for("station_transfer_print", id=row.id))
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            flash(str(exc))
        except Exception:
            db.session.rollback()
            app.logger.exception("Earlier station transfer receipt failed")
            flash("The earlier transfer could not be received. No inventory adjustment was saved.")

    return render_template("legacy_station_transfer_receive.html", row=row)


@app.route("/station-transfer-documents/<int:id>/receive", methods=["GET", "POST"])
@permission_required("transfers")
def station_transfer_document_receive(id):
    document = StationTransferDocument.query.get_or_404(id)
    if document.status != "In Transit":
        flash("This transfer has already been received or is not awaiting receipt.")
        return redirect(url_for("station_transfers"))

    if request.method == "POST":
        received_weights = request.form.getlist("received_weight[]")
        received_moistures = request.form.getlist("received_moisture[]")
        received_bags = request.form.getlist("received_bags[]")
        if not (len(received_weights) == len(document.items) == len(received_moistures) == len(received_bags)):
            flash("Enter receiving details for every coffee line.")
            return redirect(url_for("station_transfer_document_receive", id=id))
        try:
            prepared = []
            for index, item in enumerate(document.items):
                received_weight = float(received_weights[index] or 0)
                if received_weight < 0:
                    raise ValueError(f"Line {index + 1}: received weight cannot be negative.")
                received_moisture = float(received_moistures[index]) if received_moistures[index] else item.movement.moisture
                bag_count = int(received_bags[index]) if received_bags[index] else None
                prepared.append((item, received_weight, received_moisture, bag_count))

            for item, received_weight, received_moisture, bag_count in prepared:
                movement = item.movement
                destination = movement.to_location
                destination_stock = CoffeeStock.query.filter_by(
                    drying_id=movement.drying_id, location_id=destination.id
                ).first()
                old_weight = float(destination_stock.weight or 0) if destination_stock else 0
                if not destination_stock:
                    destination_stock = CoffeeStock(
                        drying_id=movement.drying_id, batch_id=movement.batch_id, grade=movement.grade,
                        location_id=destination.id, weight=0, moisture=received_moisture,
                        stock_status=stock_status_for_location(destination.location_type)
                    )
                    db.session.add(destination_stock)
                new_total = old_weight + received_weight
                if received_moisture is not None and received_weight > 0:
                    old_moisture = float(destination_stock.moisture if destination_stock.moisture is not None else received_moisture)
                    destination_stock.moisture = (((old_weight * old_moisture) + (received_weight * received_moisture)) / new_total) if new_total else received_moisture
                destination_stock.weight = new_total
                destination_stock.stock_status = stock_status_for_location(destination.location_type)
                item.received_weight = received_weight
                item.received_moisture = received_moisture
                item.received_bags = bag_count
                item.weight_difference = received_weight - float(movement.weight or 0)
                batch = movement.batch
                if batch:
                    batch.status = "Received at " + document.to_station.name

            document.received_date = datetime.strptime(request.form["received_date"], "%Y-%m-%d").date()
            document.arrival_time = request.form.get("arrival_time") or document.arrival_time
            document.received_by = (request.form.get("received_by") or "").strip()
            document.receipt_notes = request.form.get("receipt_notes")
            document.status = "Received"
            if not document.received_by:
                raise ValueError("Enter the name of the person receiving the coffee.")
            db.session.commit()
            total_sent = sum(float(x.movement.weight or 0) for x in document.items)
            total_received = sum(float(x.received_weight or 0) for x in document.items)
            log_action("RECEIVE", "Station Transfer", document.id, f"{document.transfer_no}: sent {total_sent:,.2f} kg, received {total_received:,.2f} kg")
            flash(f"{document.transfer_no} received successfully. Difference: {total_received - total_sent:,.2f} kg.")
            return redirect(url_for("station_transfer_document_print", id=document.id))
        except (ValueError, TypeError) as exc:
            db.session.rollback()
            flash(str(exc))
            return redirect(url_for("station_transfer_document_receive", id=id))
        except Exception:
            db.session.rollback()
            app.logger.exception("Station transfer receipt failed")
            flash("The transfer could not be received. No destination inventory was changed.")
            return redirect(url_for("station_transfer_document_receive", id=id))

    return render_template("station_transfer_receive.html", row=document)


@app.route("/station-transfer-documents/<int:id>/print")
@permission_required("transfers")
def station_transfer_document_print(id):
    row = StationTransferDocument.query.get_or_404(id)
    return render_template("station_transfer_document.html", row=row)


@app.route("/station-transfers/<int:id>/print")
@permission_required("transfers")
def station_transfer_print(id):
    row = StationTransfer.query.get_or_404(id)
    return render_template("station_transfer_note.html", row=row)


@app.route("/locations", methods=["GET", "POST"])
@permission_required("locations")
def locations():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        location_type = request.form.get("location_type")
        if not name or location_type not in {"Drying Area", "Temporary Storage", "Final Warehouse"}:
            flash("Enter a location name and select a valid location type.")
            return redirect(url_for("locations"))
        if Location.query.filter(func.lower(Location.name) == name.lower()).first():
            flash("A location with this name already exists.")
            return redirect(url_for("locations"))
        station_id = int(request.form.get("station_id") or 0)
        station = db.session.get(Station, station_id)
        if not station:
            flash("Select a valid station.")
            return redirect(url_for("locations"))
        row = Location(name=name, location_type=location_type, station_id=station.id, notes=request.form.get("notes"))
        db.session.add(row)
        db.session.commit()
        log_action("CREATE", "Locations", row.id, f"{row.name} - {row.location_type}")
        flash("Location added successfully.")
        return redirect(url_for("locations"))
    return render_template("locations.html", rows=Location.query.order_by(Location.station_id, Location.location_type, Location.name).all(), stations=Station.query.filter_by(status="Active").order_by(Station.name).all())


@app.route("/locations/<int:id>/toggle", methods=["POST"])
@permission_required("locations")
def location_toggle(id):
    row = Location.query.get_or_404(id)
    row.status = "Inactive" if row.status == "Active" else "Active"
    db.session.commit()
    log_action("UPDATE", "Locations", row.id, f"Status changed to {row.status}")
    flash("Location status updated.")
    return redirect(url_for("locations"))


@app.route("/inventory", methods=["GET", "POST"])
@permission_required("inventory")
def inventory():
    ensure_initial_stock()
    if request.method == "POST":
        source_id = int(request.form["source_stock_id"])
        destination_id = int(request.form["to_location_id"])
        source = CoffeeStock.query.get_or_404(source_id)
        destination = Location.query.get_or_404(destination_id)
        source_weight = float(request.form.get("source_weight") or 0)
        current_weight = float(request.form.get("current_weight") or 0)
        if source.weight <= 0:
            flash("The selected source has no available coffee.")
            return redirect(url_for("inventory"))
        if source.location_id == destination.id:
            flash("Choose a different destination.")
            return redirect(url_for("inventory"))
        if source_weight <= 0 or source_weight > source.weight + 0.0001:
            flash(f"Weight leaving the current location must be greater than zero and cannot exceed {source.weight:,.2f} kg.")
            return redirect(url_for("inventory"))
        if current_weight <= 0 or current_weight > source_weight + 0.0001:
            flash("The new/current weight must be greater than zero and cannot exceed the weight leaving the source.")
            return redirect(url_for("inventory"))

        moisture = float(request.form["moisture"]) if request.form.get("moisture") else source.moisture
        destination_stock = CoffeeStock.query.filter_by(
            drying_id=source.drying_id, location_id=destination.id
        ).first()
        old_destination_weight = float(destination_stock.weight or 0) if destination_stock else 0
        if not destination_stock:
            destination_stock = CoffeeStock(
                drying_id=source.drying_id,
                batch_id=source.batch_id,
                grade=source.grade,
                location_id=destination.id,
                weight=0,
                moisture=moisture,
            )
            db.session.add(destination_stock)
        new_total = old_destination_weight + current_weight
        if moisture is not None:
            old_m = float(destination_stock.moisture or moisture)
            destination_stock.moisture = ((old_destination_weight * old_m) + (current_weight * moisture)) / new_total if new_total else moisture
        destination_stock.weight = new_total
        destination_stock.stock_status = stock_status_for_location(destination.location_type)

        source.weight = max(0, float(source.weight or 0) - weight)
        source.stock_status = stock_status_for_location(source.location.location_type)

        movement_type = {
            "Drying Area": "Return to Drying",
            "Temporary Storage": "Temporary Storage",
            "Final Warehouse": "Final Storage",
        }.get(destination.location_type, "Transfer")
        movement = CoffeeMovement(
            movement_no=next_code(CoffeeMovement, "movement_no", "MOV", 6),
            drying_id=source.drying_id,
            batch_id=source.batch_id,
            grade=source.grade,
            from_location_id=source.location_id,
            to_location_id=destination.id,
            movement_date=datetime.strptime(request.form["movement_date"], "%Y-%m-%d").date(),
            weight=current_weight,
            source_weight=source_weight,
            moisture=moisture,
            movement_type=movement_type,
            reason=request.form.get("reason"),
            moved_by=request.form.get("moved_by"),
            created_by=session.get("username"),
        )
        db.session.add(movement)
        batch = db.session.get(Batch, source.batch_id)
        if batch:
            batch.status = movement_type
        db.session.commit()
        log_action("CREATE", "Inventory Movement", movement.id, movement.movement_no)
        movement_outturn = (current_weight / source_weight * 100) if source_weight else 0
        flash(
            f"Movement saved. {source_weight:,.2f} kg left the source and "
            f"{current_weight:,.2f} kg is now recorded at {destination.name} "
            f"({movement_outturn:.1f}% movement outturn)."
        )
        return redirect(url_for("inventory"))

    stocks = CoffeeStock.query.filter(CoffeeStock.weight > 0.0001).order_by(CoffeeStock.updated_at.desc()).all()
    locations_list = Location.query.filter_by(status="Active").order_by(Location.location_type, Location.name).all()
    movements = CoffeeMovement.query.order_by(CoffeeMovement.id.desc()).limit(200).all()
    grade_totals = {"Grade A": 0.0, "Grade B": 0.0, "Grade C": 0.0}
    location_totals = {}
    station_totals = {}
    for stock in stocks:
        grade_totals[stock.grade] = grade_totals.get(stock.grade, 0) + float(stock.weight or 0)
        location_totals.setdefault(stock.location.name, 0.0)
        location_totals[stock.location.name] += float(stock.weight or 0)
        station_name = stock.location.station.name if stock.location.station else "Unassigned"
        station_totals.setdefault(station_name, 0.0)
        station_totals[station_name] += float(stock.weight or 0)
    current_outturns = {}
    for stock in stocks:
        drying_total = db.session.query(func.coalesce(func.sum(CoffeeStock.weight), 0.0)).filter(
            CoffeeStock.drying_id == stock.drying_id,
            CoffeeStock.weight > 0.0001,
        ).scalar() or 0.0
        input_weight = float(stock.drying.input_weight or 0) if stock.drying else 0
        current_outturns[stock.drying_id] = (float(drying_total) / input_weight * 100) if input_weight else 0

    return render_template(
        "inventory.html",
        stocks=stocks,
        locations=locations_list,
        movements=movements,
        grade_totals=grade_totals,
        total_stock=sum(grade_totals.values()),
        location_totals=location_totals,
        station_totals=station_totals,
        next_movement=next_code(CoffeeMovement, "movement_no", "MOV", 6),
        current_outturns=current_outturns,
    )


@app.route("/inventory/movement/<int:id>/edit", methods=["GET", "POST"])
@permission_required("inventory")
def inventory_movement_edit(id):
    movement = CoffeeMovement.query.get_or_404(id)
    if movement.status == "Voided":
        flash("A voided movement cannot be edited.")
        return redirect(url_for("inventory"))

    destination_stock = CoffeeStock.query.filter_by(
        drying_id=movement.drying_id, location_id=movement.to_location_id
    ).first()
    linked_transfer = StationTransfer.query.filter_by(movement_id=movement.id).first()
    later_movement = CoffeeMovement.query.filter(
        CoffeeMovement.drying_id == movement.drying_id,
        CoffeeMovement.from_location_id == movement.to_location_id,
        CoffeeMovement.status == "Active",
        CoffeeMovement.id > movement.id,
    ).first()
    later_dispatch = None
    if destination_stock:
        later_dispatch = Dispatch.query.filter(
            Dispatch.stock_id == destination_stock.id,
            Dispatch.status == "Active",
            Dispatch.created_at > movement.created_at,
        ).first()

    protected_type = (movement.movement_type or "").startswith("Finished Drying")
    can_change_stock = not linked_transfer and not later_movement and not later_dispatch and not protected_type

    if request.method == "POST":
        try:
            movement_date = datetime.strptime(request.form["movement_date"], "%Y-%m-%d").date()
        except (KeyError, ValueError):
            flash("Enter a valid movement date.")
            return redirect(url_for("inventory_movement_edit", id=id))

        moisture = float(request.form["moisture"]) if request.form.get("moisture") else None
        reason = (request.form.get("reason") or "").strip()
        moved_by = (request.form.get("moved_by") or "").strip()

        # Metadata may always be corrected on an active movement.
        movement.movement_date = movement_date
        movement.moisture = moisture
        movement.reason = reason
        movement.moved_by = moved_by

        if can_change_stock:
            try:
                new_destination_id = int(request.form["to_location_id"])
                new_source_weight = float(request.form.get("source_weight") or 0)
                new_weight = float(request.form.get("weight") or 0)
            except (KeyError, TypeError, ValueError):
                flash("Enter a valid destination and movement weight.")
                return redirect(url_for("inventory_movement_edit", id=id))

            new_destination = Location.query.get_or_404(new_destination_id)
            if new_destination.id == movement.from_location_id:
                flash("The destination must be different from the source location.")
                return redirect(url_for("inventory_movement_edit", id=id))
            if new_source_weight <= 0:
                flash("Source weight must be greater than zero.")
                return redirect(url_for("inventory_movement_edit", id=id))
            if new_weight <= 0 or new_weight > new_source_weight + 0.0001:
                flash("The new/current destination weight must be greater than zero and cannot exceed the source weight.")
                return redirect(url_for("inventory_movement_edit", id=id))
            if not destination_stock or float(destination_stock.weight or 0) + 0.0001 < float(movement.weight or 0):
                flash("Weight or destination cannot be changed because the original destination no longer holds enough coffee to reverse this movement.")
                return redirect(url_for("inventory_movement_edit", id=id))

            source_stock = CoffeeStock.query.filter_by(
                drying_id=movement.drying_id, location_id=movement.from_location_id
            ).first()
            if not source_stock:
                source_stock = CoffeeStock(
                    drying_id=movement.drying_id,
                    batch_id=movement.batch_id,
                    grade=movement.grade,
                    location_id=movement.from_location_id,
                    weight=0,
                    moisture=movement.moisture,
                    stock_status=stock_status_for_location(movement.from_location.location_type),
                )
                db.session.add(source_stock)
                db.session.flush()

            # Reverse the original movement first.
            original_source_weight = float(movement.source_weight if movement.source_weight is not None else movement.weight or 0)
            destination_stock.weight = max(0, float(destination_stock.weight or 0) - float(movement.weight or 0))
            source_stock.weight = float(source_stock.weight or 0) + original_source_weight

            if new_source_weight > float(source_stock.weight or 0) + 0.0001:
                db.session.rollback()
                flash(f"The revised source weight cannot exceed the available source balance of {source_stock.weight:,.2f} kg.")
                return redirect(url_for("inventory_movement_edit", id=id))

            revised_destination_stock = CoffeeStock.query.filter_by(
                drying_id=movement.drying_id, location_id=new_destination.id
            ).first()
            old_revised_weight = float(revised_destination_stock.weight or 0) if revised_destination_stock else 0
            if not revised_destination_stock:
                revised_destination_stock = CoffeeStock(
                    drying_id=movement.drying_id,
                    batch_id=movement.batch_id,
                    grade=movement.grade,
                    location_id=new_destination.id,
                    weight=0,
                    moisture=moisture,
                    stock_status=stock_status_for_location(new_destination.location_type),
                )
                db.session.add(revised_destination_stock)

            new_total = old_revised_weight + new_weight
            if moisture is not None:
                old_m = float(revised_destination_stock.moisture if revised_destination_stock.moisture is not None else moisture)
                revised_destination_stock.moisture = ((old_revised_weight * old_m) + (new_weight * moisture)) / new_total if new_total else moisture
            revised_destination_stock.weight = new_total
            revised_destination_stock.stock_status = stock_status_for_location(new_destination.location_type)
            source_stock.weight = max(0, float(source_stock.weight or 0) - new_source_weight)
            source_stock.stock_status = stock_status_for_location(movement.from_location.location_type)

            movement.to_location_id = new_destination.id
            movement.source_weight = new_source_weight
            movement.weight = new_weight
            movement.movement_type = {
                "Drying Area": "Return to Drying",
                "Temporary Storage": "Temporary Storage",
                "Final Warehouse": "Final Storage",
            }.get(new_destination.location_type, "Transfer")

        db.session.commit()
        log_action("EDIT", "Inventory Movement", movement.id, movement.movement_no)
        if can_change_stock:
            flash("Movement and inventory balances updated successfully.")
        else:
            flash("Movement details updated. Weight and destination were protected because linked activity already exists.")
        return redirect(url_for("inventory"))

    locations_list = Location.query.filter_by(status="Active").order_by(
        Location.station_id, Location.location_type, Location.name
    ).all()
    return render_template(
        "movement_edit.html",
        movement=movement,
        locations=locations_list,
        can_change_stock=can_change_stock,
        linked_transfer=linked_transfer,
        later_movement=later_movement,
        later_dispatch=later_dispatch,
        protected_type=protected_type,
    )


@app.route("/inventory/movement/<int:id>/print")
@permission_required("inventory")
def inventory_movement_print(id):
    movement = CoffeeMovement.query.get_or_404(id)
    return render_template("moving_form.html", movement=movement, dispatch=None)


@app.route("/inventory/movement/<int:id>/void", methods=["POST"])
@permission_required("inventory")
def inventory_movement_void(id):
    movement = CoffeeMovement.query.get_or_404(id)
    if movement.status == "Voided":
        flash("This movement is already voided.")
        return redirect(url_for("inventory"))
    reason = (request.form.get("void_reason") or "").strip()
    if not reason:
        flash("Enter a reason before voiding the movement.")
        return redirect(url_for("inventory"))
    destination_stock = CoffeeStock.query.filter_by(
        drying_id=movement.drying_id, location_id=movement.to_location_id
    ).first()
    source_stock = CoffeeStock.query.filter_by(
        drying_id=movement.drying_id, location_id=movement.from_location_id
    ).first()
    if not destination_stock or destination_stock.weight + 0.0001 < movement.weight:
        flash("This movement cannot be reversed because some of that coffee has already moved onward.")
        return redirect(url_for("inventory"))
    if not source_stock:
        source_stock = CoffeeStock(
            drying_id=movement.drying_id, batch_id=movement.batch_id, grade=movement.grade,
            location_id=movement.from_location_id, weight=0,
            stock_status=stock_status_for_location(movement.from_location.location_type)
        )
        db.session.add(source_stock)
    original_source_weight = float(movement.source_weight if movement.source_weight is not None else movement.weight or 0)
    destination_stock.weight = max(0, destination_stock.weight - movement.weight)
    source_stock.weight += original_source_weight
    source_stock.moisture = movement.moisture
    movement.status = "Voided"
    movement.void_reason = reason
    db.session.commit()
    log_action("VOID", "Inventory Movement", movement.id, f"{movement.movement_no}: {reason}")
    flash("Movement reversed and marked as voided.")
    return redirect(url_for("inventory"))


@app.route("/inventory/batch/<int:batch_id>")
@permission_required("inventory")
def inventory_batch_history(batch_id):
    ensure_initial_stock()
    batch = Batch.query.get_or_404(batch_id)
    purchases = Purchase.query.filter_by(batch_id=batch_id).order_by(Purchase.purchase_date).all()
    process = Processing.query.filter_by(batch_id=batch_id).first()
    drying_rows = Drying.query.filter_by(batch_id=batch_id).order_by(Drying.start_date).all()
    stocks = CoffeeStock.query.filter_by(batch_id=batch_id).filter(CoffeeStock.weight > 0.0001).all()
    movements = CoffeeMovement.query.filter_by(batch_id=batch_id).order_by(CoffeeMovement.movement_date, CoffeeMovement.id).all()
    dispatches = Dispatch.query.filter_by(batch_id=batch_id).order_by(Dispatch.dispatch_date, Dispatch.id).all()
    return render_template("batch_history.html", batch=batch, purchases=purchases, process=process,
                           drying_rows=drying_rows, stocks=stocks, movements=movements, dispatches=dispatches)


def update_sale_status(sale):
    active_dispatched = db.session.query(func.coalesce(func.sum(Dispatch.weight), 0)).filter(
        Dispatch.sale_id == sale.id, Dispatch.status == "Active"
    ).scalar() or 0
    if sale.status == "Voided":
        return
    if sale.contracted_weight > 0 and active_dispatched + 0.0001 >= sale.contracted_weight:
        sale.status = "Completed"
    else:
        sale.status = "Open"


@app.route("/sales", methods=["GET", "POST"])
@permission_required("sales")
def sales():
    if request.method == "POST":
        contracted_weight = float(request.form.get("contracted_weight") or 0)
        price_per_kg = float(request.form.get("price_per_kg") or 0)
        if contracted_weight < 0 or price_per_kg < 0:
            flash("Weight and price cannot be negative.")
            return redirect(url_for("sales"))
        row = Sale(
            sale_no=next_code(Sale, "sale_no", "SAL", 6),
            sale_date=datetime.strptime(request.form["sale_date"], "%Y-%m-%d").date(),
            buyer_name=(request.form.get("buyer_name") or "").strip(),
            buyer_phone=request.form.get("buyer_phone"),
            destination=(request.form.get("destination") or "").strip(),
            contract_ref=request.form.get("contract_ref"),
            contracted_weight=contracted_weight,
            price_per_kg=price_per_kg,
            total_value=contracted_weight * price_per_kg,
            notes=request.form.get("notes"),
            created_by=session.get("username"),
        )
        if not row.buyer_name or not row.destination:
            flash("Enter the buyer and destination.")
            return redirect(url_for("sales"))
        db.session.add(row)
        db.session.commit()
        log_action("CREATE", "Sales", row.id, row.sale_no)
        flash("Sale created successfully. You can now record dispatches against it.")
        return redirect(url_for("sale_detail", id=row.id))
    rows = Sale.query.order_by(Sale.id.desc()).all()
    dispatched = dict(db.session.query(Dispatch.sale_id, func.coalesce(func.sum(Dispatch.weight), 0)).filter(
        Dispatch.status == "Active"
    ).group_by(Dispatch.sale_id).all())
    return render_template("sales.html", rows=rows, dispatched=dispatched, next_sale=next_code(Sale, "sale_no", "SAL", 6))


@app.route("/sales/<int:id>")
@permission_required("sales")
def sale_detail(id):
    ensure_initial_stock()
    sale = Sale.query.get_or_404(id)
    stocks = CoffeeStock.query.filter(CoffeeStock.weight > 0.0001).order_by(CoffeeStock.updated_at.desc()).all()
    dispatches = Dispatch.query.filter_by(sale_id=id).order_by(Dispatch.id.desc()).all()
    dispatched_weight = sum(float(d.weight or 0) for d in dispatches if d.status == "Active")
    remaining_weight = max(0, float(sale.contracted_weight or 0) - dispatched_weight)
    return render_template("sale_detail.html", sale=sale, stocks=stocks, dispatches=dispatches,
                           dispatched_weight=dispatched_weight, remaining_weight=remaining_weight,
                           next_dispatch=next_code(Dispatch, "dispatch_no", "DSP", 6))


@app.route("/sales/<int:id>/dispatch", methods=["POST"])
@permission_required("dispatch")
def sale_dispatch(id):
    sale = Sale.query.get_or_404(id)
    if sale.status == "Voided":
        flash("A voided sale cannot receive a dispatch.")
        return redirect(url_for("sales"))
    stock = CoffeeStock.query.get_or_404(int(request.form["stock_id"]))
    weight = float(request.form.get("weight") or 0)
    if weight <= 0 or weight > float(stock.weight or 0) + 0.0001:
        flash(f"Dispatch weight must be greater than zero and cannot exceed {stock.weight:,.2f} kg.")
        return redirect(url_for("sale_detail", id=id))
    dispatch = Dispatch(
        dispatch_no=next_code(Dispatch, "dispatch_no", "DSP", 6),
        sale_id=sale.id, stock_id=stock.id, batch_id=stock.batch_id, grade=stock.grade,
        from_location_id=stock.location_id,
        dispatch_date=datetime.strptime(request.form["dispatch_date"], "%Y-%m-%d").date(),
        weight=weight,
        number_of_bags=int(request.form["number_of_bags"]) if request.form.get("number_of_bags") else None,
        bag_size=float(request.form["bag_size"]) if request.form.get("bag_size") else None,
        moisture=float(request.form["moisture"]) if request.form.get("moisture") else stock.moisture,
        vehicle_no=request.form.get("vehicle_no"), driver_name=request.form.get("driver_name"),
        driver_phone=request.form.get("driver_phone"),
        destination=(request.form.get("destination") or sale.destination).strip(),
        reason=request.form.get("reason"), dispatched_by=request.form.get("dispatched_by"),
        created_by=session.get("username"),
    )
    stock.weight = max(0, float(stock.weight or 0) - weight)
    db.session.add(dispatch)
    update_sale_status(sale)
    if stock.batch:
        stock.batch.status = "Dispatched"
    db.session.commit()
    log_action("CREATE", "Dispatch", dispatch.id, dispatch.dispatch_no)
    flash("Dispatch saved. The moving form is ready to print.")
    return redirect(url_for("dispatch_print", id=dispatch.id))


@app.route("/dispatch/<int:id>/print")
@permission_required("dispatch")
def dispatch_print(id):
    dispatch = Dispatch.query.get_or_404(id)
    return render_template("moving_form.html", movement=None, dispatch=dispatch)


@app.route("/dispatch/<int:id>/void", methods=["POST"])
@permission_required("dispatch")
def dispatch_void(id):
    dispatch = Dispatch.query.get_or_404(id)
    if dispatch.status == "Voided":
        flash("This dispatch is already voided.")
        return redirect(url_for("sale_detail", id=dispatch.sale_id))
    reason = (request.form.get("void_reason") or "").strip()
    if not reason:
        flash("Enter a reason before voiding the dispatch.")
        return redirect(url_for("sale_detail", id=dispatch.sale_id))
    dispatch.stock.weight = float(dispatch.stock.weight or 0) + float(dispatch.weight or 0)
    dispatch.status = "Voided"
    dispatch.void_reason = reason
    update_sale_status(dispatch.sale)
    db.session.commit()
    log_action("VOID", "Dispatch", dispatch.id, f"{dispatch.dispatch_no}: {reason}")
    flash("Dispatch reversed and marked as voided. The stock has been returned to its source location.")
    return redirect(url_for("sale_detail", id=dispatch.sale_id))


@app.route("/sales/<int:id>/void", methods=["POST"])
@permission_required("sales")
def sale_void(id):
    sale = Sale.query.get_or_404(id)
    active_dispatch = Dispatch.query.filter_by(sale_id=id, status="Active").first()
    if active_dispatch:
        flash("Void the active dispatches before voiding this sale.")
        return redirect(url_for("sale_detail", id=id))
    reason = (request.form.get("void_reason") or "").strip()
    if not reason:
        flash("Enter a reason before voiding the sale.")
        return redirect(url_for("sale_detail", id=id))
    sale.status = "Voided"
    sale.void_reason = reason
    db.session.commit()
    log_action("VOID", "Sales", sale.id, f"{sale.sale_no}: {reason}")
    flash("Sale marked as voided.")
    return redirect(url_for("sales"))


@app.route("/casuals", methods=["GET","POST"])
@permission_required("casuals")
def casuals():
    if request.method == "POST":
        pay_frequency = request.form.get("pay_frequency", "Daily")
        if pay_frequency not in {"Daily", "Weekly", "Monthly"}:
            pay_frequency = "Daily"
        c = Casual(code=request.form["code"], name=request.form["name"], sex=request.form["sex"],
                   phone=request.form.get("phone"), pay_frequency=pay_frequency,
                   status=request.form.get("status","Active"))
        db.session.add(c); db.session.commit(); log_action("CREATE","Workforce",c.id, f"{c.name}; {pay_frequency}")
        return redirect(url_for("casuals"))
    return render_template("casuals.html", rows=Casual.query.order_by(Casual.id.desc()).all(),
                           next_code=next_code(Casual,"code","CAS",3))

@app.route("/casual-rates", methods=["GET","POST"])
@permission_required("rates")
def casual_rates():
    if request.method == "POST":
        casual = Casual.query.get_or_404(int(request.form["casual_id"]))
        pay_type = request.form.get("pay_type", casual.pay_frequency or "Daily")
        if pay_type not in {"Daily", "Weekly", "Monthly"}:
            pay_type = "Daily"
        r = CasualRate(
            casual_id=casual.id,
            effective_date=datetime.strptime(request.form["effective_date"], "%Y-%m-%d").date(),
            daily_rate=float(request.form["daily_rate"]),
            pay_type=pay_type,
            notes=request.form.get("notes")
        )
        casual.pay_frequency = pay_type
        db.session.add(r); db.session.commit(); log_action("CREATE","Pay Rates",r.id, f"{casual.name}; {pay_type}; UGX {r.daily_rate:,.0f}")
        return redirect(url_for("casual_rates"))
    return render_template("casual_rates.html", rows=CasualRate.query.order_by(CasualRate.effective_date.desc(), CasualRate.id.desc()).all(),
                           casuals=Casual.query.filter_by(status="Active").order_by(Casual.name).all())

@app.route("/casual-rate/<int:id>/edit", methods=["GET", "POST"])
@permission_required("rates")
def casual_rate_edit(id):
    row = CasualRate.query.get_or_404(id)
    if request.method == "POST":
        casual = Casual.query.get_or_404(int(request.form["casual_id"]))
        pay_type = request.form.get("pay_type", row.pay_type or casual.pay_frequency or "Daily")
        if pay_type not in {"Daily", "Weekly", "Monthly"}:
            pay_type = "Daily"

        effective_date = datetime.strptime(request.form["effective_date"], "%Y-%m-%d").date()
        amount = float(request.form["daily_rate"])
        if amount < 0:
            flash("The rate amount cannot be negative.")
            return redirect(url_for("casual_rate_edit", id=id))

        duplicate = CasualRate.query.filter(
            CasualRate.casual_id == casual.id,
            CasualRate.effective_date == effective_date,
            CasualRate.id != row.id,
        ).first()
        if duplicate:
            flash("That worker already has another rate entry with the same effective date. Edit that record or choose another date.")
            return redirect(url_for("casual_rate_edit", id=id))

        old = (
            f"Worker {row.casual.name}; Date {row.effective_date}; "
            f"Type {row.pay_type or 'Daily'}; Rate UGX {row.daily_rate:,.0f}; Notes {row.notes or '-'}"
        )
        row.casual_id = casual.id
        row.effective_date = effective_date
        row.pay_type = pay_type
        row.daily_rate = amount
        row.notes = request.form.get("notes")
        casual.pay_frequency = pay_type
        db.session.commit()

        new = (
            f"Worker {row.casual.name}; Date {row.effective_date}; "
            f"Type {row.pay_type}; Rate UGX {row.daily_rate:,.0f}; Notes {row.notes or '-'}"
        )
        log_action("EDIT", "Pay Rates", row.id, f"Before: {old} | After: {new}")
        flash("Rate history entry updated. Existing attendance and completed payments keep the rate values already stored on those records.")
        return redirect(url_for("casual_rates"))

    return render_template(
        "casual_rate_edit.html",
        row=row,
        casuals=Casual.query.order_by(Casual.name).all(),
    )

def find_existing_attendance(casual_id, work_date, exclude_id=None):
    """Find a non-voided attendance entry for one worker on one date."""
    query = Attendance.query.filter(
        Attendance.casual_id == casual_id,
        Attendance.work_date == work_date,
        Attendance.status != "Voided",
    )
    if exclude_id is not None:
        query = query.filter(Attendance.id != exclude_id)
    return query.first()


@app.route("/attendance", methods=["GET","POST"])
@permission_required("attendance")
def attendance():
    if request.method == "POST":
        d = datetime.strptime(request.form["work_date"], "%Y-%m-%d").date()
        cid = int(request.form["casual_id"])
        existing = find_existing_attendance(cid, d)
        if existing:
            flash(
                f"Attendance already exists for {existing.casual.name} on "
                f"{d.strftime('%d %b %Y')}. Edit the existing entry instead."
            )
            return redirect(url_for("attendance", worker_id=cid, date_from=d.isoformat(), date_to=d.isoformat()))
        casual = Casual.query.get_or_404(cid)
        rr = get_rate(cid, d, casual.pay_frequency)
        if not rr:
            flash("Add a rate for this worker before recording attendance.")
            return redirect(url_for("attendance"))
        work_type = request.form["work_type"]
        amount = attendance_amount(casual, rr, work_type)
        a = Attendance(
            work_date=d,
            casual_id=cid,
            work_done=request.form.get("work_done"),
            work_type=work_type,
            rate=rr.daily_rate,
            amount=amount,
        )
        db.session.add(a)
        db.session.commit()
        log_action("CREATE", "Attendance", a.id,
                   f"{a.casual.name}; {a.work_date}; {a.work_type}; UGX {a.amount:,.0f}")
        flash("Attendance saved.")
        return redirect(url_for("attendance"))

    query = Attendance.query
    worker_id = request.args.get("worker_id", type=int)
    status = request.args.get("status", "")
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    if worker_id:
        query = query.filter(Attendance.casual_id == worker_id)
    if status:
        query = query.filter(Attendance.status == status)
    if date_from:
        query = query.filter(Attendance.work_date >= datetime.strptime(date_from, "%Y-%m-%d").date())
    if date_to:
        query = query.filter(Attendance.work_date <= datetime.strptime(date_to, "%Y-%m-%d").date())
    rows = query.order_by(Attendance.work_date.desc(), Attendance.id.desc()).all()

    # Rolling monthly cards follow each worker's own first-attendance date.
    # Show several cycles per worker even when one cycle has no attendance,
    # so an older unpaid salary period is never hidden simply because a new
    # month has started.
    today = datetime.utcnow().date()

    card_rows = Attendance.query.filter(
        Attendance.status != "Voided"
    ).order_by(Attendance.work_date.asc(), Attendance.id.asc()).all()

    attendance_by_worker = {}
    anchors = {}
    workers_by_id = {}

    for row in card_rows:
        anchors.setdefault(row.casual_id, row.work_date)
        workers_by_id[row.casual_id] = row.casual
        attendance_by_worker.setdefault(row.casual_id, []).append(row)

    # Include active workers too. A worker needs at least one attendance entry
    # to establish their personal rolling-month anchor.
    for casual in Casual.query.order_by(Casual.name).all():
        workers_by_id.setdefault(casual.id, casual)

    monthly_card_groups = []

    for casual_id, anchor in anchors.items():
        casual = workers_by_id.get(casual_id)

        # Monthly payment cards are shown only for active workers.
        # Inactive workers keep all historical attendance/payment records,
        # but their cards are removed from the active workforce view.
        if not casual or casual.status != "Active":
            continue

        current_start, current_end = rolling_month_cycle(anchor, today)

        # Previous two cycles + the current cycle = three scrollable cards.
        cycle_starts = [
            add_months_safe(current_start, -2),
            add_months_safe(current_start, -1),
            current_start,
        ]

        worker_cards = []
        worker_attendance = attendance_by_worker.get(casual_id, [])

        for cycle_start in cycle_starts:
            cycle_end = add_months_safe(cycle_start, 1) - timedelta(days=1)

            cycle_entries = [
                row for row in worker_attendance
                if cycle_start <= row.work_date <= cycle_end
            ]

            cycle_dates = []
            date_entries = {}
            d = cycle_start
            while d <= cycle_end:
                cycle_dates.append(d)
                date_entries[d.isoformat()] = []
                d += timedelta(days=1)

            days = 0.0
            amount = 0.0
            unpaid_amount = 0.0
            unpaid_count = 0
            paid_attendance_count = 0

            for row in cycle_entries:
                date_entries[row.work_date.isoformat()].append(row)
                value = 1 if row.work_type == "Full Day" else 0.5
                days += value
                amount += float(row.amount or 0)
                if row.status == "Paid":
                    paid_attendance_count += 1
                else:
                    unpaid_count += 1
                    unpaid_amount += float(row.amount or 0)

            # A completed non-voided payment for this exact rolling period
            # is the clearest source of truth for salary settlement.
            payment = Payment.query.filter(
                Payment.casual_id == casual_id,
                Payment.status != "Voided",
                Payment.period_start == cycle_start,
                Payment.period_end == cycle_end,
            ).order_by(Payment.id.desc()).first()

            is_current = cycle_start <= today <= cycle_end
            is_paid = payment is not None

            if is_paid:
                card_status = "Paid"
            elif is_current:
                card_status = "Current"
            else:
                card_status = "Unpaid"

            worker_cards.append({
                "casual": casual,
                "start": cycle_start,
                "end": cycle_end,
                "month_label": f"{cycle_start.strftime('%d %b %Y')} – {cycle_end.strftime('%d %b %Y')}",
                "days": days,
                "amount": amount,
                "unpaid_amount": unpaid_amount,
                "paid": paid_attendance_count,
                "unpaid": unpaid_count,
                "cycle_dates": cycle_dates,
                "date_entries": date_entries,
                "payment": payment,
                "is_paid": is_paid,
                "is_current": is_current,
                "card_status": card_status,
            })

        monthly_card_groups.append({
            "casual": casual,
            "cards": worker_cards,
        })

    monthly_card_groups.sort(key=lambda x: x["casual"].name.lower())
    monthly_cards = [card for group in monthly_card_groups for card in group["cards"]]

    daily_date_text = request.args.get("daily_date", datetime.utcnow().date().isoformat())
    try:
        daily_date = datetime.strptime(daily_date_text, "%Y-%m-%d").date()
    except ValueError:
        daily_date = datetime.utcnow().date()
        daily_date_text = daily_date.isoformat()
    active_casuals = Casual.query.filter_by(status="Active").order_by(Casual.name).all()
    daily_existing = {
        row.casual_id: row
        for row in Attendance.query.filter(
            Attendance.work_date == daily_date,
            Attendance.status != "Voided",
        ).all()
    }

    return render_template(
        "attendance.html",
        rows=rows,
        monthly_cards=monthly_cards,
        monthly_card_groups=monthly_card_groups,
        casuals=active_casuals,
        all_casuals=Casual.query.order_by(Casual.name).all(),
        filters={"worker_id": worker_id, "status": status, "date_from": date_from, "date_to": date_to},
        daily_date=daily_date,
        daily_date_text=daily_date_text,
        daily_existing=daily_existing,
    )



@app.route("/attendance/daily", methods=["POST"])
@permission_required("attendance")
def attendance_daily_save():
    try:
        work_date = datetime.strptime(request.form["work_date"], "%Y-%m-%d").date()
    except (KeyError, ValueError):
        flash("Select a valid attendance date.")
        return redirect(url_for("attendance"))

    selected_ids = request.form.getlist("present_ids")
    saved = 0
    skipped = 0
    missing_rates = []
    for raw_id in selected_ids:
        try:
            casual_id = int(raw_id)
        except ValueError:
            continue
        casual = Casual.query.get(casual_id)
        if not casual or casual.status != "Active":
            continue
        if find_existing_attendance(casual_id, work_date):
            skipped += 1
            continue
        rate_row = get_rate(casual_id, work_date, casual.pay_frequency)
        if not rate_row:
            missing_rates.append(casual.name)
            continue
        work_type = request.form.get(f"work_type_{casual_id}", "Full Day")
        if work_type not in {"Full Day", "Half Day"}:
            work_type = "Full Day"
        amount = attendance_amount(casual, rate_row, work_type)
        entry = Attendance(
            work_date=work_date,
            casual_id=casual_id,
            work_done=(request.form.get(f"work_done_{casual_id}") or "").strip() or None,
            work_type=work_type,
            rate=rate_row.daily_rate,
            amount=amount,
        )
        db.session.add(entry)
        saved += 1

    if saved:
        db.session.commit()
        log_action(
            "CREATE",
            "Daily Attendance Register",
            details=f"{saved} attendance entries saved for {work_date}",
        )
    if saved:
        flash(f"{saved} attendance entr{'y' if saved == 1 else 'ies'} saved.")
    if skipped:
        flash(f"{skipped} existing entr{'y was' if skipped == 1 else 'ies were'} skipped to prevent duplicates.")
    if missing_rates:
        flash("No rate was found for: " + ", ".join(missing_rates) + ". Add their rates first.")
    if not selected_ids:
        flash("Select at least one worker before saving the daily register.")
    return redirect(url_for("attendance", daily_date=work_date.isoformat()))



def recalculate_payment(payment_ref):
    if not payment_ref:
        return
    payment = Payment.query.filter_by(payment_ref=payment_ref).first()
    if not payment or payment.status == "Voided":
        return
    paid_entries = Attendance.query.filter_by(payment_ref=payment_ref, status="Paid").all()
    payment.attendance_days = sum(1 if x.work_type == "Full Day" else 0.5 for x in paid_entries)
    if (payment.pay_type or "Daily") == "Daily":
        payment.gross_pay = sum(float(x.amount or 0) for x in paid_entries)
    payment.net_paid = max(0, payment.gross_pay - (payment.deduction or 0) - (payment.advance_deduction or 0))


@app.route("/attendance/<int:id>/edit", methods=["GET", "POST"])
@permission_required("attendance")
def attendance_edit(id):
    row = Attendance.query.get_or_404(id)
    if row.status == "Voided":
        flash("A voided attendance entry cannot be edited.")
        return redirect(url_for("attendance"))
    if request.method == "POST":
        old = f"{row.work_date}; {row.casual.name}; {row.work_type}; UGX {row.amount:,.0f}; {row.work_done or ''}"
        old_payment_ref = row.payment_ref
        work_date = datetime.strptime(request.form["work_date"], "%Y-%m-%d").date()
        casual_id = int(request.form["casual_id"])
        existing = find_existing_attendance(casual_id, work_date, exclude_id=row.id)
        if existing:
            flash(
                f"Attendance already exists for {existing.casual.name} on "
                f"{work_date.strftime('%d %b %Y')}. Edit that existing record instead."
            )
            return redirect(url_for("attendance_edit", id=id))
        casual = Casual.query.get_or_404(casual_id)
        rr = get_rate(casual_id, work_date, casual.pay_frequency)
        if not rr:
            flash("Add a rate for this worker before saving the correction.")
            return redirect(url_for("attendance_edit", id=id))
        row.work_date = work_date
        row.casual_id = casual_id
        row.work_done = request.form.get("work_done")
        row.work_type = request.form["work_type"]
        row.rate = rr.daily_rate
        row.amount = attendance_amount(casual, rr, row.work_type)
        recalculate_payment(old_payment_ref)
        db.session.commit()
        new = f"{row.work_date}; {row.casual.name}; {row.work_type}; UGX {row.amount:,.0f}; {row.work_done or ''}"
        log_action("EDIT", "Attendance", row.id, f"Before: {old} | After: {new}")
        flash("Attendance corrected. Any linked payment total was recalculated.")
        return redirect(url_for("attendance"))
    return render_template("attendance_edit.html", row=row,
                           casuals=Casual.query.order_by(Casual.name).all())


@app.route("/attendance/<int:id>/void", methods=["POST"])
@permission_required("attendance")
def attendance_void(id):
    row = Attendance.query.get_or_404(id)
    if row.status == "Voided":
        flash("This attendance entry is already voided.")
        return redirect(url_for("attendance"))
    reason = request.form.get("reason", "").strip()
    if not reason:
        flash("Enter a reason for voiding the attendance entry.")
        return redirect(url_for("attendance"))
    payment_ref = row.payment_ref
    row.status = "Voided"
    row.work_done = f"{row.work_done or ''} [VOID REASON: {reason}]".strip()
    recalculate_payment(payment_ref)
    db.session.commit()
    log_action("VOID", "Attendance", row.id, f"{row.casual.name}; {row.work_date}; {reason}")
    flash("Attendance entry voided and excluded from payroll totals.")
    return redirect(url_for("attendance"))


@app.route("/attendance/<int:id>/delete", methods=["POST"])
@permission_required("attendance")
def attendance_delete(id):
    if session.get("role") != "Admin":
        abort(403)
    row = Attendance.query.get_or_404(id)
    if row.status == "Paid" or row.payment_ref:
        flash("Paid attendance cannot be permanently deleted. Void it instead.")
        return redirect(url_for("attendance"))
    details = f"{row.casual.name}; {row.work_date}; {row.work_type}; UGX {row.amount:,.0f}"
    db.session.delete(row)
    db.session.commit()
    log_action("DELETE", "Attendance", id, details)
    flash("Unpaid attendance entry permanently deleted.")
    return redirect(url_for("attendance"))


@app.route("/casual/<int:id>/edit", methods=["GET", "POST"])
@permission_required("casuals")
def casual_edit(id):
    casual = Casual.query.get_or_404(id)
    if request.method == "POST":
        old = f"{casual.name}; {casual.pay_frequency}; {casual.status}"
        pay_frequency = request.form.get("pay_frequency", casual.pay_frequency or "Daily")
        if pay_frequency not in {"Daily", "Weekly", "Monthly"}:
            pay_frequency = "Daily"
        casual.name = request.form["name"].strip()
        casual.sex = request.form.get("sex")
        casual.phone = request.form.get("phone")
        casual.pay_frequency = pay_frequency
        casual.status = request.form.get("status", "Active")
        db.session.commit()
        log_action("EDIT", "Workforce", casual.id, f"Before: {old} | After: {casual.name}; {pay_frequency}; {casual.status}")
        flash("Worker details updated.")
        return redirect(url_for("casual_profile", id=id))
    return render_template("casual_edit.html", casual=casual)


@app.route("/casual/<int:id>")
@permission_required("casuals")
def casual_profile(id):
    casual = Casual.query.get_or_404(id)
    attendance_rows = Attendance.query.filter_by(casual_id=id).order_by(Attendance.work_date.desc()).all()
    payment_rows = Payment.query.filter_by(casual_id=id).order_by(Payment.payment_date.desc()).all()
    active_attendance = [x for x in attendance_rows if x.status != "Voided"]
    total_days = sum(1 if x.work_type == "Full Day" else 0.5 for x in active_attendance)
    total_earned = sum(x.amount for x in active_attendance)
    total_paid = sum(x.net_paid for x in payment_rows if x.status == "Paid")
    unpaid = sum(x.amount for x in active_attendance if x.status == "Unpaid")
    return render_template("casual_profile.html", casual=casual, attendance_rows=attendance_rows,
                           payment_rows=payment_rows, total_days=total_days,
                           total_earned=total_earned, total_paid=total_paid, unpaid=unpaid)


@app.route("/casual/<int:id>/status", methods=["POST"])
@permission_required("casuals")
def casual_status(id):
    casual = Casual.query.get_or_404(id)
    old = casual.status
    casual.status = "Inactive" if casual.status == "Active" else "Active"
    db.session.commit()
    log_action("EDIT", "Casuals", casual.id, f"Status: {old} → {casual.status}")
    flash(f"{casual.name} is now {casual.status}.")
    return redirect(url_for("casual_profile", id=id))



@app.route("/advances", methods=["GET", "POST"])
@permission_required("payments")
def advances():
    workers = Casual.query.filter_by(status="Active").order_by(Casual.name).all()
    today = datetime.utcnow().date()

    if request.method == "POST":
        casual = Casual.query.get_or_404(int(request.form["casual_id"]))
        if (casual.pay_frequency or "Daily") != "Monthly":
            flash("Salary advances are for monthly-paid workers.")
            return redirect(url_for("advances"))

        cycle_start = datetime.strptime(request.form["cycle_start"], "%Y-%m-%d").date()
        cycle_end = datetime.strptime(request.form["cycle_end"], "%Y-%m-%d").date()
        advance_date = datetime.strptime(request.form["advance_date"], "%Y-%m-%d").date()
        amount = float(request.form.get("amount") or 0)
        if amount <= 0:
            flash("Advance amount must be greater than zero.")
            return redirect(url_for("advances"))

        existing = SalaryAdvance.query.filter(
            SalaryAdvance.casual_id == casual.id,
            SalaryAdvance.cycle_start == cycle_start,
            SalaryAdvance.cycle_end == cycle_end,
            SalaryAdvance.status == "Active",
        ).first()
        if existing:
            flash("An active advance already exists for this worker's current monthly cycle.")
            return redirect(url_for("advances"))

        row = SalaryAdvance(
            advance_ref=next_code(SalaryAdvance, "advance_ref", "ADV", 6),
            casual_id=casual.id,
            cycle_start=cycle_start,
            cycle_end=cycle_end,
            advance_date=advance_date,
            amount=amount,
            notes=request.form.get("notes"),
        )
        db.session.add(row)
        db.session.commit()
        log_action("CREATE", "Salary Advances", row.id,
                   f"{row.advance_ref}; {casual.name}; UGX {row.amount:,.0f}")
        flash("Salary advance saved. It will be deducted automatically from the matching monthly salary.")
        return redirect(url_for("advances"))

    return render_template(
        "advances.html",
        workers=workers,
        rows=SalaryAdvance.query.order_by(SalaryAdvance.id.desc()).all(),
        today=today.isoformat(),
    )

@app.route("/advances/cycle/<int:casual_id>")
@permission_required("payments")
def advance_cycle(casual_id):
    casual = Casual.query.get_or_404(casual_id)
    due, cycle_start, cycle_end = worker_advance_due(casual)
    return {
        "pay_frequency": casual.pay_frequency or "Daily",
        "cycle_start": cycle_start.isoformat(),
        "cycle_end": cycle_end.isoformat(),
        "advance_due": due.isoformat(),
    }


@app.route("/advance/<int:id>/edit", methods=["GET", "POST"])
@permission_required("payments")
def advance_edit(id):
    row = SalaryAdvance.query.get_or_404(id)

    # Once an advance has been deducted from a completed salary payment,
    # keep the audit trail intact instead of silently changing that payment.
    if row.deducted_payment_id:
        flash("This advance has already been deducted from a salary payment. Void or correct the salary payment first before editing the advance.")
        return redirect(url_for("advances"))

    workers = Casual.query.filter_by(status="Active").order_by(Casual.name).all()

    if request.method == "POST":
        casual = Casual.query.get_or_404(int(request.form["casual_id"]))
        if (casual.pay_frequency or "Daily") != "Monthly":
            flash("Salary advances are for monthly-paid workers.")
            return redirect(url_for("advance_edit", id=row.id))

        cycle_start = datetime.strptime(request.form["cycle_start"], "%Y-%m-%d").date()
        cycle_end = datetime.strptime(request.form["cycle_end"], "%Y-%m-%d").date()
        advance_date = datetime.strptime(request.form["advance_date"], "%Y-%m-%d").date()
        amount = float(request.form.get("amount") or 0)

        if amount <= 0:
            flash("Advance amount must be greater than zero.")
            return redirect(url_for("advance_edit", id=row.id))

        duplicate = SalaryAdvance.query.filter(
            SalaryAdvance.id != row.id,
            SalaryAdvance.casual_id == casual.id,
            SalaryAdvance.cycle_start == cycle_start,
            SalaryAdvance.cycle_end == cycle_end,
            SalaryAdvance.status == "Active",
        ).first()
        if duplicate:
            flash("Another active advance already exists for this worker's selected monthly cycle.")
            return redirect(url_for("advance_edit", id=row.id))

        old_details = f"{row.casual.name}; {row.advance_date}; UGX {row.amount:,.0f}"
        row.casual_id = casual.id
        row.cycle_start = cycle_start
        row.cycle_end = cycle_end
        row.advance_date = advance_date
        row.amount = amount
        row.notes = request.form.get("notes")
        db.session.commit()

        log_action(
            "EDIT", "Salary Advances", row.id,
            f"{row.advance_ref}; from [{old_details}] to [{casual.name}; {advance_date}; UGX {amount:,.0f}]"
        )
        flash("Salary advance updated.")
        return redirect(url_for("advances"))

    return render_template("advance_edit.html", row=row, workers=workers)

@app.route("/advance/<int:id>/void", methods=["POST"])
@permission_required("payments")
def advance_void(id):
    row = SalaryAdvance.query.get_or_404(id)
    if row.deducted_payment_id:
        flash("This advance has already been deducted from a salary payment.")
        return redirect(url_for("advances"))
    row.status = "Voided"
    db.session.commit()
    log_action("VOID", "Salary Advances", row.id, request.form.get("reason") or "Voided")
    flash("Advance voided.")
    return redirect(url_for("advances"))


@app.route("/payments/calculate")
@permission_required("payments")
def payment_calculate():
    """Preview Daily, Weekly, or Monthly pay for a selected worker and period."""
    try:
        cid = request.args.get("casual_id", type=int)
        start_text = (request.args.get("period_start") or "").strip()
        end_text = (request.args.get("period_end") or "").strip()

        if not cid or not start_text or not end_text:
            return {"ok": False, "message": "Select a worker and both period dates."}, 400

        try:
            start = datetime.strptime(start_text, "%Y-%m-%d").date()
            end = datetime.strptime(end_text, "%Y-%m-%d").date()
        except ValueError:
            return {"ok": False, "message": "Enter valid dates."}, 400

        if end < start:
            return {"ok": False, "message": "The period end cannot be before the start."}, 400

        casual = db.session.get(Casual, cid)
        if not casual:
            return {"ok": False, "message": "The selected worker could not be found."}, 404

        pay_type = casual.pay_frequency or "Daily"
        rate_row = get_rate(cid, start, pay_type)
        if not rate_row:
            return {
                "ok": False,
                "message": f"Add a {pay_type.lower()} rate for this worker first."
            }, 400

        duplicate = Payment.query.filter(
            Payment.casual_id == cid,
            Payment.status != "Voided",
            Payment.period_start <= end,
            Payment.period_end >= start,
        ).first()
        if duplicate:
            return {
                "ok": False,
                "message": (
                    f"This period overlaps payment {duplicate.payment_ref}. "
                    "Edit or void that payment first."
                )
            }, 400

        entries = Attendance.query.filter(
            Attendance.casual_id == cid,
            Attendance.work_date >= start,
            Attendance.work_date <= end,
            Attendance.status == "Unpaid",
        ).order_by(Attendance.work_date).all()

        full_days = sum(1 for x in entries if x.work_type == "Full Day")
        half_days = sum(1 for x in entries if x.work_type == "Half Day")
        days_equivalent = full_days + half_days * 0.5
        units = payment_period_units(pay_type, start, end)

        if pay_type == "Daily":
            gross = sum(float(x.amount or 0) for x in entries)
            can_pay = bool(entries)
            explanation = "Calculated from unpaid attendance."
        else:
            gross = float(rate_row.daily_rate) * units
            can_pay = True
            explanation = (
                f"{units} {pay_type.lower()} pay period(s) × "
                f"UGX {rate_row.daily_rate:,.0f}. Attendance is shown for review."
            )

        # Calculate salary advances only after the worker and period are valid.
        advance_deduction = 0.0
        if pay_type == "Monthly":
            advances = SalaryAdvance.query.filter(
                SalaryAdvance.casual_id == cid,
                SalaryAdvance.status == "Active",
                SalaryAdvance.deducted_payment_id.is_(None),
                SalaryAdvance.cycle_start >= start,
                SalaryAdvance.cycle_end <= end,
            ).all()
            advance_deduction = sum(float(a.amount or 0) for a in advances)

        return {
            "ok": True,
            "pay_type": pay_type,
            "rate_applied": float(rate_row.daily_rate),
            "period_units": units,
            "entry_count": len(entries),
            "full_days": full_days,
            "half_days": half_days,
            "days_equivalent": days_equivalent,
            "gross_pay": gross,
            "advance_deduction": advance_deduction,
            "can_pay": can_pay,
            "explanation": explanation,
            "entries": [{
                "date": x.work_date.isoformat(),
                "work_type": x.work_type,
                "work_done": x.work_done or "-",
                "amount": float(x.amount or 0),
            } for x in entries],
        }

    except Exception:
        app.logger.exception("Payment preview calculation failed")
        return {
            "ok": False,
            "message": "The payment preview could not be calculated. Please check the worker, dates and rate, then try again."
        }, 500


@app.route("/payments", methods=["GET", "POST"])
@permission_required("payments")
def payments():
    if request.method == "POST":
        cid = int(request.form["casual_id"])
        casual = Casual.query.get_or_404(cid)
        pay_type = casual.pay_frequency or "Daily"
        start = datetime.strptime(request.form["period_start"], "%Y-%m-%d").date()
        end = datetime.strptime(request.form["period_end"], "%Y-%m-%d").date()
        if end < start:
            flash("The period end cannot be before the period start.")
            return redirect(url_for("payments"))
        duplicate = Payment.query.filter(
            Payment.casual_id == cid, Payment.status != "Voided",
            Payment.period_start <= end, Payment.period_end >= start,
        ).first()
        if duplicate:
            flash(f"The selected period overlaps payment {duplicate.payment_ref}.")
            return redirect(url_for("payments"))
        rate_row = get_rate(cid, start, pay_type)
        if not rate_row:
            flash(f"Add a {pay_type.lower()} rate for this worker first.")
            return redirect(url_for("payments"))
        entries = Attendance.query.filter(
            Attendance.casual_id == cid, Attendance.work_date >= start,
            Attendance.work_date <= end, Attendance.status == "Unpaid",
        ).all()
        attendance_days = sum(1 if x.work_type == "Full Day" else 0.5 for x in entries)
        if pay_type == "Daily":
            if not entries:
                flash("There is no unpaid attendance for this daily-paid worker in the selected period.")
                return redirect(url_for("payments"))
            gross = sum(float(x.amount or 0) for x in entries)
        else:
            gross = float(rate_row.daily_rate) * payment_period_units(pay_type, start, end)
        deduction = float(request.form.get("deduction") or 0)
        advance_deduction = 0.0
        advances_to_deduct = []
        if pay_type == "Monthly":
            advances_to_deduct = SalaryAdvance.query.filter(
                SalaryAdvance.casual_id == cid,
                SalaryAdvance.status == "Active",
                SalaryAdvance.deducted_payment_id.is_(None),
                SalaryAdvance.cycle_start >= start,
                SalaryAdvance.cycle_end <= end,
            ).all()
            advance_deduction = sum(float(a.amount or 0) for a in advances_to_deduct)

        p = Payment(
            payment_ref=next_code(Payment, "payment_ref", "PAY", 6), casual_id=cid,
            period_start=start, period_end=end, gross_pay=gross, deduction=deduction,
            advance_deduction=advance_deduction,
            net_paid=max(0, gross-deduction-advance_deduction),
            payment_date=datetime.strptime(request.form["payment_date"], "%Y-%m-%d").date(),
            method=request.form["method"], pay_type=pay_type,
            rate_applied=float(rate_row.daily_rate), attendance_days=attendance_days,
        )
        db.session.add(p)
        db.session.flush()
        for advance in advances_to_deduct:
            advance.deducted_payment_id = p.id
        for x in entries:
            x.status = "Paid"; x.payment_ref = p.payment_ref
        db.session.commit()
        log_action("CREATE", "Payroll", p.id, f"{p.payment_ref}; {p.casual.name}; {pay_type}; UGX {p.net_paid:,.0f}")
        flash("Payment saved. You can now print the receipt.")
        return redirect(url_for("payments"))
    return render_template(
        "payments.html", rows=Payment.query.order_by(Payment.id.desc()).all(),
        casuals=Casual.query.filter_by(status="Active").order_by(Casual.name).all(),
        prefill={"casual_id": request.args.get("casual_id", type=int),
                 "period_start": request.args.get("period_start", ""),
                 "period_end": request.args.get("period_end", "")},
    )


@app.route("/payment/<int:id>/edit", methods=["GET", "POST"])
@permission_required("payments")
def payment_edit(id):
    row = Payment.query.get_or_404(id)
    if row.status == "Voided":
        flash("A voided payment cannot be edited.")
        return redirect(url_for("payments"))
    if request.method == "POST":
        old = f"Date {row.payment_date}; Method {row.method}; Deduction {row.deduction}; Net {row.net_paid}"
        row.payment_date = datetime.strptime(request.form["payment_date"], "%Y-%m-%d").date()
        row.method = request.form["method"]
        row.deduction = float(request.form.get("deduction") or 0)
        recalculate_payment(row.payment_ref)
        db.session.commit()
        new = f"Date {row.payment_date}; Method {row.method}; Deduction {row.deduction}; Net {row.net_paid}"
        log_action("EDIT", "Payments", row.id, f"{row.payment_ref} | Before: {old} | After: {new}")
        flash("Payment details updated.")
        return redirect(url_for("payments"))
    return render_template("payment_edit.html", row=row)


@app.route("/payment/<int:id>/void", methods=["POST"])
@permission_required("payments")
def payment_void(id):
    row = Payment.query.get_or_404(id)
    if row.status == "Voided":
        flash("This payment is already voided.")
        return redirect(url_for("payments"))
    reason = request.form.get("reason", "").strip()
    if not reason:
        flash("Enter a reason for voiding the payment.")
        return redirect(url_for("payments"))
    linked = Attendance.query.filter_by(payment_ref=row.payment_ref, status="Paid").all()
    for entry in linked:
        entry.status = "Unpaid"
        entry.payment_ref = None
    row.status = "Voided"
    row.void_reason = reason
    for advance in SalaryAdvance.query.filter_by(deducted_payment_id=row.id).all():
        advance.deducted_payment_id = None
    db.session.commit()
    log_action("VOID", "Payments", row.id,
               f"{row.payment_ref}; {row.casual.name}; {reason}; {len(linked)} attendance entries released")
    flash("Payment voided. Its attendance entries are unpaid again.")
    return redirect(url_for("payments"))


@app.route("/payment-receipt/<int:id>")
@permission_required("payments")
def payment_receipt(id):
    row = Payment.query.get_or_404(id)
    attendance_entries = Attendance.query.filter_by(payment_ref=row.payment_ref).order_by(Attendance.work_date).all()
    full_days = sum(1 for entry in attendance_entries if entry.work_type == "Full Day")
    half_days = sum(1 for entry in attendance_entries if entry.work_type == "Half Day")
    days_equivalent = full_days + (half_days * 0.5)
    if not attendance_entries and row.attendance_days:
        days_equivalent = float(row.attendance_days)
    deducted_advances = SalaryAdvance.query.filter_by(deducted_payment_id=row.id).order_by(SalaryAdvance.advance_date).all()
    return render_template(
        "payment_receipt.html",
        row=row,
        attendance_entries=attendance_entries,
        full_days=full_days,
        half_days=half_days,
        days_equivalent=days_equivalent,
        deducted_advances=deducted_advances,
    )


@app.route("/audit")
@login_required
def audit_enhanced():
    if session.get("role") != "Admin":
        abort(403)
    query = AuditLog.query
    module = request.args.get("module", "").strip()
    action = request.args.get("action", "").strip()
    username = request.args.get("username", "").strip()
    if module:
        query = query.filter(AuditLog.module.ilike(f"%{module}%"))
    if action:
        query = query.filter(AuditLog.action == action)
    if username:
        query = query.filter(AuditLog.username.ilike(f"%{username}%"))
    rows = query.order_by(AuditLog.id.desc()).limit(1000).all()
    return render_template("audit.html", rows=rows,
                           filters={"module": module, "action": action, "username": username})




def _processed_report_filters():
    start_text = (request.args.get("start_date") or "").strip()
    end_text = (request.args.get("end_date") or "").strip()
    station_id = (request.args.get("station_id") or "").strip()
    batch_no = (request.args.get("batch_no") or "").strip()
    process_type = (request.args.get("process_type") or "").strip()
    return {
        "start_date": start_text,
        "end_date": end_text,
        "station_id": station_id,
        "batch_no": batch_no,
        "process_type": process_type,
    }


def _dry_output_for_record(drying_row):
    """Return the final dry weight for one drying record.

    The saved Drying.dry_weight is the primary source of truth because it is the
    final dry coffee weight recorded for that grade. Finish Drying movement totals
    are used only as a fallback for records where no final dry weight has yet been
    saved.
    """
    if drying_row.dry_weight is not None and float(drying_row.dry_weight or 0) > 0:
        return float(drying_row.dry_weight or 0)

    finished = db.session.query(func.coalesce(func.sum(CoffeeMovement.weight), 0.0)).filter(
        CoffeeMovement.drying_id == drying_row.id,
        CoffeeMovement.status == "Active",
        CoffeeMovement.movement_type.like("Finished Drying%"),
    ).scalar() or 0.0
    return float(finished or 0)


def build_processed_coffee_report(filters):
    query = Processing.query.filter(Processing.status == "Active")

    if filters.get("start_date"):
        try:
            query = query.filter(
                Processing.processing_date >= datetime.strptime(
                    filters["start_date"], "%Y-%m-%d"
                ).date()
            )
        except (ValueError, TypeError):
            pass

    if filters.get("end_date"):
        try:
            query = query.filter(
                Processing.processing_date <= datetime.strptime(
                    filters["end_date"], "%Y-%m-%d"
                ).date()
            )
        except (ValueError, TypeError):
            pass

    if filters.get("station_id"):
        try:
            query = query.filter(Processing.station_id == int(filters["station_id"]))
        except (ValueError, TypeError):
            pass

    # Batch number and process type both use Batch, so join it exactly once.
    # The previous implementation could join Batch twice when both filters
    # were selected, producing an ambiguous PostgreSQL query.
    needs_batch_join = bool(filters.get("batch_no") or filters.get("process_type"))
    if needs_batch_join:
        query = query.join(Batch, Processing.batch_id == Batch.id)

    if filters.get("batch_no"):
        batch_search = filters["batch_no"].strip().lower()
        if batch_search:
            query = query.filter(func.lower(Batch.batch_no).contains(batch_search))

    if filters.get("process_type"):
        query = query.filter(Batch.process_type == filters["process_type"])

    rows = []
    for p in query.order_by(Processing.processing_date.asc(), Processing.id.asc()).all():
        drying_rows = Drying.query.filter_by(processing_id=p.id, status="Active").order_by(Drying.id.asc()).all()
        grade_dry = {"Grade A": 0.0, "Grade B": 0.0, "Grade C": 0.0}
        grade_drying_input = {"Grade A": 0.0, "Grade B": 0.0, "Grade C": 0.0}
        final_moistures = []
        drying_statuses = []
        last_drying_date = None

        for d in drying_rows:
            grade_drying_input[d.grade] = grade_drying_input.get(d.grade, 0.0) + float(d.input_weight or 0)
            dry_output = _dry_output_for_record(d)
            grade_dry[d.grade] = grade_dry.get(d.grade, 0.0) + dry_output
            if d.moisture is not None:
                final_moistures.append(float(d.moisture))
            drying_statuses.append(d.drying_status)
            if d.end_date and (last_drying_date is None or d.end_date > last_drying_date):
                last_drying_date = d.end_date

        drying_input = sum(grade_drying_input.values())
        dry_total = sum(grade_dry.values())
        drying_loss = max(0.0, drying_input - dry_total)
        drying_outturn = (dry_total / drying_input * 100) if drying_input else 0.0
        overall_outturn = (dry_total / float(p.input_weight or 0) * 100) if p.input_weight else 0.0
        overall_loss = max(0.0, float(p.input_weight or 0) - dry_total)
        moisture = (sum(final_moistures) / len(final_moistures)) if final_moistures else None

        if drying_rows and all(s == "Completed" for s in drying_statuses):
            status = "Drying Completed"
        elif any(s == "Partially Completed" for s in drying_statuses):
            status = "Partially Completed"
        elif drying_rows:
            status = "Drying"
        else:
            status = "Processed - Not Yet Drying"

        rows.append({
            "processing_no": p.processing_no,
            "processing_date": p.processing_date,
            "station": p.station.name if p.station else "Not assigned",
            "batch_no": p.batch.batch_no,
            "process_type": p.batch.process_type,
            "initial_weight": float(p.input_weight or 0),
            "grade_a_sorted": float(p.grade_a_weight or 0),
            "grade_b_sorted": float(p.grade_b_weight or 0),
            "grade_c_sorted": float(p.grade_c_weight or 0),
            "sorted_total": float(p.total_sorted_weight or 0),
            "processing_loss": float(p.processing_loss or 0),
            "processing_outturn": float(p.outturn_percent or 0),
            "drying_input": drying_input,
            "grade_a_dry": grade_dry.get("Grade A", 0.0),
            "grade_b_dry": grade_dry.get("Grade B", 0.0),
            "grade_c_dry": grade_dry.get("Grade C", 0.0),
            "dry_total": dry_total,
            "drying_loss": drying_loss,
            "drying_outturn": drying_outturn,
            "overall_loss": overall_loss,
            "overall_outturn": overall_outturn,
            "final_moisture": moisture,
            "drying_completed_date": last_drying_date,
            "status": status,
        })

    total_initial = sum(r["initial_weight"] for r in rows)
    total_sorted = sum(r["sorted_total"] for r in rows)
    total_dry = sum(r["dry_total"] for r in rows)
    total_processing_loss = sum(r["processing_loss"] for r in rows)
    total_drying_loss = sum(r["drying_loss"] for r in rows)
    summary = {
        "records": len(rows),
        "initial_weight": total_initial,
        "sorted_weight": total_sorted,
        "dry_weight": total_dry,
        "processing_loss": total_processing_loss,
        "drying_loss": total_drying_loss,
        "overall_loss": max(0.0, total_initial - total_dry),
        "processing_outturn": (total_sorted / total_initial * 100) if total_initial else 0.0,
        "drying_outturn": (total_dry / total_sorted * 100) if total_sorted else 0.0,
        "overall_outturn": (total_dry / total_initial * 100) if total_initial else 0.0,
        "grade_a_wet": sum(r["grade_a_sorted"] for r in rows),
        "grade_b_wet": sum(r["grade_b_sorted"] for r in rows),
        "grade_c_wet": sum(r["grade_c_sorted"] for r in rows),
        "grade_a_dry": sum(r["grade_a_dry"] for r in rows),
        "grade_b_dry": sum(r["grade_b_dry"] for r in rows),
        "grade_c_dry": sum(r["grade_c_dry"] for r in rows),
    }
    return rows, summary


@app.route("/reports/processing")
@permission_required("reports")
def processing_reports():
    filters = _processed_report_filters()
    rows, summary = build_processed_coffee_report(filters)
    return render_template(
        "processing_reports.html",
        rows=rows,
        summary=summary,
        filters=filters,
        stations=Station.query.order_by(Station.name).all(),
        process_types=[
            r[0] for r in db.session.query(Batch.process_type)
            .filter(Batch.process_type.isnot(None))
            .distinct()
            .order_by(Batch.process_type)
            .all()
            if r[0]
        ],
    )


@app.route("/reports/processing/excel")
@permission_required("reports")
def processing_reports_excel():
    filters = _processed_report_filters()
    rows, summary = build_processed_coffee_report(filters)

    output = io.BytesIO()
    wb = xlsxwriter.Workbook(output, {"in_memory": True})
    ws = wb.add_worksheet("Processed Coffee")
    summary_ws = wb.add_worksheet("Summary")

    title_fmt = wb.add_format({"bold": True, "font_size": 16, "align": "center", "valign": "vcenter"})
    header_fmt = wb.add_format({"bold": True, "bg_color": "#173F35", "font_color": "#FFFFFF", "border": 1, "text_wrap": True, "align": "center"})
    number_fmt = wb.add_format({"num_format": "#,##0.00", "border": 1})
    pct_fmt = wb.add_format({"num_format": "0.00%", "border": 1})
    text_fmt = wb.add_format({"border": 1})
    date_fmt = wb.add_format({"num_format": "dd-mmm-yyyy", "border": 1})
    kpi_label = wb.add_format({"bold": True, "bg_color": "#E8F1EE", "border": 1})
    kpi_value = wb.add_format({"bold": True, "num_format": "#,##0.00", "border": 1})

    headers = [
        "Processing No", "Processing Date", "Station", "Batch", "Process",
        "Initial kg", "Grade A Wet kg", "Grade B Wet kg", "Grade C Wet kg",
        "Total Sorted kg", "Processing Loss kg", "Processing Outturn %", "Drying Input kg",
        "Grade A Dry kg", "Grade B Dry kg", "Grade C Dry kg", "Total Dry kg",
        "Drying Loss kg", "Drying Outturn %", "Overall Loss kg", "Overall Outturn %",
        "Final Moisture %", "Drying Completed", "Status"
    ]
    ws.merge_range(0, 0, 0, len(headers)-1, "STANCOFF COMPANY LIMITED – PROCESSED COFFEE REPORT", title_fmt)
    for c, h in enumerate(headers):
        ws.write(2, c, h, header_fmt)

    for r_idx, r in enumerate(rows, start=3):
        values = [
            r["processing_no"], r["processing_date"], r["station"], r["batch_no"], r["process_type"],
            r["initial_weight"], r["grade_a_sorted"], r["grade_b_sorted"], r["grade_c_sorted"],
            r["sorted_total"], r["processing_loss"], r["processing_outturn"] / 100,
            r["drying_input"], r["grade_a_dry"], r["grade_b_dry"], r["grade_c_dry"], r["dry_total"],
            r["drying_loss"], r["drying_outturn"] / 100, r["overall_loss"], r["overall_outturn"] / 100,
            (r["final_moisture"] / 100 if r["final_moisture"] is not None else None),
            r["drying_completed_date"], r["status"]
        ]
        for c, value in enumerate(values):
            if c in {1, 22} and value:
                ws.write_datetime(r_idx, c, datetime.combine(value, datetime.min.time()), date_fmt)
            elif c in {11, 18, 20, 21} and value is not None:
                ws.write_number(r_idx, c, float(value), pct_fmt)
            elif c in {5,6,7,8,9,10,12,13,14,15,16,17,19}:
                ws.write_number(r_idx, c, float(value or 0), number_fmt)
            else:
                ws.write(r_idx, c, value if value is not None else "", text_fmt)

    ws.freeze_panes(3, 5)
    ws.autofilter(2, 0, max(2, 2+len(rows)), len(headers)-1)
    ws.set_column(0, 0, 16)
    ws.set_column(1, 1, 14)
    ws.set_column(2, 4, 18)
    ws.set_column(5, 21, 15)
    ws.set_column(22, 23, 18)

    summary_ws.merge_range("A1:D1", "STANCOFF COMPANY LIMITED – PROCESSING SUMMARY", title_fmt)
    summary_rows = [
        ("Records", summary["records"]),
        ("Total Initial Weight (kg)", summary["initial_weight"]),
        ("Total Sorted Weight (kg)", summary["sorted_weight"]),
        ("Total Dry Weight (kg)", summary["dry_weight"]),
        ("Processing Loss (kg)", summary["processing_loss"]),
        ("Drying Loss (kg)", summary["drying_loss"]),
        ("Overall Loss (kg)", summary["overall_loss"]),
        ("Processing Outturn (%)", summary["processing_outturn"]),
        ("Drying Outturn (%)", summary["drying_outturn"]),
        ("Overall Dry Outturn (%)", summary["overall_outturn"]),
        ("Grade A Wet (kg)", summary["grade_a_wet"]),
        ("Grade B Wet (kg)", summary["grade_b_wet"]),
        ("Grade C Wet (kg)", summary["grade_c_wet"]),
        ("Grade A Dry (kg)", summary["grade_a_dry"]),
        ("Grade B Dry (kg)", summary["grade_b_dry"]),
        ("Grade C Dry (kg)", summary["grade_c_dry"]),
    ]
    for i, (label, value) in enumerate(summary_rows, start=2):
        summary_ws.write(i, 0, label, kpi_label)
        if "Outturn" in label:
            summary_ws.write_number(i, 1, float(value)/100, wb.add_format({"bold": True, "num_format": "0.00%", "border": 1}))
        else:
            summary_ws.write_number(i, 1, float(value), kpi_value)
    summary_ws.set_column("A:A", 30)
    summary_ws.set_column("B:B", 18)
    wb.close()
    output.seek(0)

    filename = f"Stancoff_Processed_Coffee_Report_{datetime.utcnow().date().isoformat()}.xlsx"
    return send_file(output, as_attachment=True, download_name=filename,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def draw_stancoff_report_letterhead(canvas, doc):
    """Draw the shared SVG artwork as native PDF vector paths."""
    import xml.etree.ElementTree as ET
    artwork = ET.parse(os.path.join(os.path.dirname(__file__), "static", "stancoff-letterhead-logo.svg")).getroot()
    width, height = doc.pagesize
    def logo(x, y, w, faded=False):
        scale = w / 510.0
        canvas.saveState()
        canvas.translate(x, y + 390 * scale)
        canvas.scale(scale, -scale)
        canvas.translate(-125, -112)
        for element in artwork:
            color = colors.HexColor(element.attrib["fill"])
            if faded:
                color = colors.Color(*(0.90 + 0.10 * v for v in (color.red, color.green, color.blue)))
            canvas.setFillColor(color)
            p = canvas.beginPath()
            for contour in element.attrib["d"].split("Z"):
                if not contour.strip():
                    continue
                points = [tuple(map(float, pair.split(","))) for pair in contour.strip().lstrip("M").split()]
                p.moveTo(*points[0])
                for point in points[1:]:
                    p.lineTo(*point)
                p.close()
            canvas.drawPath(p, stroke=0, fill=1, fillMode=0)
        canvas.restoreState()
    logo(width - 120, height - 83, 94)
    logo((width - 220) / 2, (height - 168) / 2, 220, True)
    canvas.saveState()
    canvas.setFillColor(colors.HexColor("#15803d"))
    canvas.setFont("Helvetica-Bold", 8)
    canvas.drawString(22, 29, "Plot 26A Upper Kololo Terrace, P.O.Box 122452 Kampala Uganda")
    canvas.drawString(22, 18, "Tel: +256 701 872751  |  www.stancofflimited.com")
    canvas.drawRightString(width - 22, 18, f"Page {doc.page}")
    canvas.restoreState()


@app.route("/reports/processing/pdf")
@permission_required("reports")
def processing_reports_pdf():
    filters = _processed_report_filters()
    rows, summary = build_processed_coffee_report(filters)
    output = io.BytesIO()
    doc = SimpleDocTemplate(output, pagesize=landscape(A4), rightMargin=22, leftMargin=22, topMargin=92, bottomMargin=42)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("ReportTitle", parent=styles["Title"], fontSize=16, leading=19, alignment=TA_CENTER, textColor=colors.HexColor("#173F35"))
    small = ParagraphStyle("Small", parent=styles["BodyText"], fontSize=7, leading=9)
    story = [Paragraph("STANCOFF COMPANY LIMITED", title_style), Paragraph("Processed Coffee Report", title_style), Spacer(1, 10)]

    filter_parts = []
    if filters.get("start_date"): filter_parts.append(f"From: {filters['start_date']}")
    if filters.get("end_date"): filter_parts.append(f"To: {filters['end_date']}")
    if filters.get("station_id"):
        s = db.session.get(Station, int(filters["station_id"]))
        if s: filter_parts.append(f"Station: {s.name}")
    if filters.get("batch_no"): filter_parts.append(f"Batch: {filters['batch_no']}")
    if filters.get("process_type"): filter_parts.append(f"Process: {filters['process_type']}")
    story.append(Paragraph(" | ".join(filter_parts) if filter_parts else "All processed coffee", styles["BodyText"]))
    story.append(Spacer(1, 8))

    summary_data = [
        ["Initial kg", "Sorted kg", "Dry kg", "Process Outturn", "Dry Outturn", "Overall Outturn", "Overall Loss kg"],
        [f"{summary['initial_weight']:,.2f}", f"{summary['sorted_weight']:,.2f}", f"{summary['dry_weight']:,.2f}",
         f"{summary['processing_outturn']:.2f}%", f"{summary['drying_outturn']:.2f}%", f"{summary['overall_outturn']:.2f}%", f"{summary['overall_loss']:,.2f}"]
    ]
    st = Table(summary_data, repeatRows=1, colWidths=[95]*7)
    st.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#173F35")), ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"), ("ALIGN", (0,0), (-1,-1), "CENTER"),
        ("GRID", (0,0), (-1,-1), 0.4, colors.HexColor("#B8C7C1")), ("FONTSIZE", (0,0), (-1,-1), 8),
        ("BACKGROUND", (0,1), (-1,1), colors.HexColor("#F1F6F4")), ("BOTTOMPADDING", (0,0), (-1,-1), 6), ("TOPPADDING", (0,0), (-1,-1), 6)
    ]))
    story.extend([st, Spacer(1, 12)])

    headers = ["Date","Station","Batch","Process","Initial","A Wet","B Wet","C Wet","Sorted","Proc %","A Dry","B Dry","C Dry","Dry Total","Dry %","Overall %","Status"]
    data = [headers]
    for r in rows:
        data.append([
            r["processing_date"].strftime("%d-%b-%Y"), Paragraph(r["station"], small), r["batch_no"], r["process_type"],
            f"{r['initial_weight']:,.1f}", f"{r['grade_a_sorted']:,.1f}", f"{r['grade_b_sorted']:,.1f}", f"{r['grade_c_sorted']:,.1f}",
            f"{r['sorted_total']:,.1f}", f"{r['processing_outturn']:.1f}%",
            f"{r['grade_a_dry']:,.1f}", f"{r['grade_b_dry']:,.1f}", f"{r['grade_c_dry']:,.1f}",
            f"{r['dry_total']:,.1f}", f"{r['drying_outturn']:.1f}%", f"{r['overall_outturn']:.1f}%", Paragraph(r["status"], small)
        ])
    if not rows:
        data.append(["No records found"] + [""]*(len(headers)-1))

    widths = [45,62,43,48,42,38,38,38,42,38,38,38,38,45,38,40,67]
    table = Table(data, repeatRows=1, colWidths=widths)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#173F35")), ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"), ("FONTSIZE", (0,0), (-1,-1), 6.6),
        ("GRID", (0,0), (-1,-1), 0.3, colors.HexColor("#C7D3CE")), ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("ALIGN", (4,1), (15,-1), "RIGHT"), ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#F7FAF8")]),
        ("TOPPADDING", (0,0), (-1,-1), 4), ("BOTTOMPADDING", (0,0), (-1,-1), 4)
    ]))
    story.append(table)
    story.append(Spacer(1, 8))
    story.append(Paragraph(f"Generated on {datetime.utcnow().strftime('%d %b %Y %H:%M')} UTC", small))
    doc.build(story, onFirstPage=draw_stancoff_report_letterhead, onLaterPages=draw_stancoff_report_letterhead)
    output.seek(0)
    filename = f"Stancoff_Processed_Coffee_Report_{datetime.utcnow().date().isoformat()}.pdf"
    return send_file(output, as_attachment=True, download_name=filename, mimetype="application/pdf")



# ---------------------------------------------------------------------------
# Mothers Harvest Suppliers - Version 8.1 routes
# These routes live only under /mhs and never call Stancoff operational models.
# ---------------------------------------------------------------------------

def _mhs_company():
    company = Company.query.filter(func.lower(Company.code) == "mhs").first()
    if not company:
        company = Company.query.filter(
            func.lower(Company.name) == "mothers harvest suppliers"
        ).first()
    return company


def ensure_mhs_foundation():
    """Safely create/complete the Mothers Harvest company workspace."""
    company = _mhs_company()
    if not company:
        company = Company(
            code="MHS",
            name="Mothers Harvest Suppliers",
            slug="mothers-harvest-suppliers",
            business_type="Commercial coffee trading and processing",
            status="Active",
            is_legacy_stancoff=False,
        )
        db.session.add(company)
        db.session.flush()

    # Make the coffee module available without changing any Stancoff module.
    module = CompanyModule.query.filter_by(
        company_id=company.id, module_key="coffee_operations"
    ).first()
    if not module:
        db.session.add(CompanyModule(
            company_id=company.id,
            module_key="coffee_operations",
            label="Coffee Operations",
            enabled=True,
            module_kind="Configured",
        ))

    defaults = {
        "dry_parchment_ready_moisture": "13.5",
        "drugar_ready_moisture": "13.5",
    }
    for key, value in defaults.items():
        row = MHSSetting.query.filter_by(company_id=company.id, setting_key=key).first()
        if not row:
            db.session.add(MHSSetting(
                company_id=company.id,
                setting_key=key,
                setting_value=value,
            ))

    # Existing system administrators always receive access to the MHS company.
    for system_admin in SystemAdmin.query.all():
        membership = CompanyUser.query.filter_by(
            company_id=company.id, user_id=system_admin.user_id
        ).first()
        if not membership:
            db.session.add(CompanyUser(
                company_id=company.id,
                user_id=system_admin.user_id,
                role="Admin",
                status="Active",
            ))
    db.session.commit()

    # Version 8.4: safely backfill already-completed MHS production into the
    # new isolated inventory tables. Existing production data is not changed.
    try:
        _mhs_seed_existing_completed_production_inventory(company)
    except NameError:
        # Function definitions are resolved by the time normal requests run;
        # this guard protects unusual import-time execution.
        pass

    return company


def _company_has_commercial_coffee(company):
    """Return True when a non-legacy company uses the shared Commercial Coffee ERP."""
    if not company or company.is_legacy_stancoff or company.status != "Active":
        return False
    return CompanyModule.query.filter_by(
        company_id=company.id, module_key="coffee_operations", enabled=True
    ).first() is not None


def _ensure_commercial_company_defaults(company):
    """Add only missing defaults for a commercial-coffee company; never reset data."""
    defaults = {
        "dry_parchment_ready_moisture": "13.5",
        "drugar_ready_moisture": "13.5",
    }
    changed = False
    for key, value in defaults.items():
        row = MHSSetting.query.filter_by(company_id=company.id, setting_key=key).first()
        if not row:
            db.session.add(MHSSetting(
                company_id=company.id, setting_key=key, setting_value=value
            ))
            changed = True
    if changed:
        db.session.commit()
    try:
        _mhs_seed_existing_completed_production_inventory(company)
    except NameError:
        pass


def _require_mhs():
    # Historical function name retained so all existing /mhs routes remain stable.
    # The workspace is now reusable by any non-legacy company with Coffee Operations enabled.
    company = current_company()
    if not _company_has_commercial_coffee(company):
        abort(403)
    _ensure_commercial_company_defaults(company)
    return company


def _mhs_can_receive():
    return session.get("role") in {"Admin", "Manager", "Receiving Clerk"}


def _mhs_can_quality():
    return session.get("role") in {"Admin", "Manager", "Quality / Analysis"}


def _mhs_can_produce():
    return session.get("role") in {"Admin", "Manager", "Production Supervisor"}


def _mhs_can_store():
    return session.get("role") in {"Admin", "Manager", "Storekeeper"}


# Backward-compatible alias used by the existing supplier/purchase screens.
def _mhs_can_edit():
    return _mhs_can_receive()


def _mhs_admin():
    if session.get("role") != "Admin" and not user_is_super_admin():
        abort(403)


def _mhs_setting_float(company_id, key, default):
    row = MHSSetting.query.filter_by(company_id=company_id, setting_key=key).first()
    try:
        return float(row.setting_value) if row else float(default)
    except (TypeError, ValueError):
        return float(default)


def _mhs_next_code(model, company_id, field_name, prefix, width=4):
    company = db.session.get(Company, company_id)
    if company and (company.code or "").upper() != "MHS" and prefix.startswith("MHS"):
        prefix = (company.code or "COM").upper() + prefix[3:]
    rows = model.query.filter_by(company_id=company_id).all()
    highest = 0
    pattern = re.compile(r"^" + re.escape(prefix) + r"(\d+)$")
    for row in rows:
        value = getattr(row, field_name, "") or ""
        match = pattern.match(value)
        if match:
            highest = max(highest, int(match.group(1)))
    return f"{prefix}{highest + 1:0{width}d}"


def _mhs_purchase_readiness(company_id, coffee_type, moisture):
    dry_parchment_limit = _mhs_setting_float(
        company_id, "dry_parchment_ready_moisture", 13.5
    )
    drugar_limit = _mhs_setting_float(
        company_id, "drugar_ready_moisture", 13.5
    )

    if coffee_type in {"Parchment Cherries", "Wet Parchment"}:
        return True, "Needs Drying"

    if coffee_type == "Dry Parchment":
        if moisture is not None and moisture >= dry_parchment_limit:
            return True, "Needs Drying"
        return False, "Ready for Analysis"

    if coffee_type == "DRUGAR FAQ":
        if moisture is not None and moisture >= drugar_limit:
            return True, "Needs Drying"
        return False, "Ready for Analysis"

    # FAQ is already hulled coffee. It can be bought directly, analysed, and
    # sent to grading / gravity / color sorting / full production, but never hulling.
    if coffee_type == "FAQ":
        return False, "Ready for Analysis"

    return False, "Processed / Ready"


@app.route("/mhs")
@login_required
def mhs_dashboard():
    company = _require_mhs()

    # ------------------------------------------------------------------
    # Version 8.5 management dashboard filters
    # ------------------------------------------------------------------
    today = datetime.utcnow().date()
    period = (request.args.get("period") or "month").strip()
    lot_id = request.args.get("lot_id", type=int)
    supplier_id = request.args.get("supplier_id", type=int)
    coffee_type = (request.args.get("coffee_type") or "").strip()
    station = (request.args.get("station") or "").strip()

    start_date = None
    end_date = today
    if period == "today":
        start_date = today
    elif period == "week":
        start_date = today - timedelta(days=today.weekday())
    elif period == "month":
        start_date = today.replace(day=1)
    elif period == "year":
        start_date = today.replace(month=1, day=1)
    elif period == "all":
        start_date = None
        end_date = None
    elif period == "custom":
        try:
            start_date = datetime.strptime(request.args.get("start_date") or "", "%Y-%m-%d").date()
        except (TypeError, ValueError):
            start_date = None
        try:
            end_date = datetime.strptime(request.args.get("end_date") or "", "%Y-%m-%d").date()
        except (TypeError, ValueError):
            end_date = today

    suppliers_list = MHSSupplier.query.filter_by(
        company_id=company.id, status="Active"
    ).order_by(MHSSupplier.name).all()
    lots_list = MHSLot.query.filter_by(
        company_id=company.id, status="Active"
    ).order_by(MHSLot.lot_no.desc()).all()

    coffee_types = [
        r[0] for r in db.session.query(MHSPurchase.coffee_type).filter(
            MHSPurchase.company_id == company.id,
            MHSPurchase.status == "Active",
        ).distinct().order_by(MHSPurchase.coffee_type).all()
        if r[0]
    ]
    stations = [
        r[0] for r in db.session.query(MHSInventoryStock.station).filter(
            MHSInventoryStock.company_id == company.id,
            MHSInventoryStock.status == "Active",
            MHSInventoryStock.station.isnot(None),
        ).distinct().order_by(MHSInventoryStock.station).all()
        if r[0]
    ]

    # Supplier filtering can span the whole operational chain through lots.
    supplier_lot_ids = None
    if supplier_id:
        supplier_lot_ids = {
            r[0] for r in db.session.query(MHSPurchase.lot_id).filter(
                MHSPurchase.company_id == company.id,
                MHSPurchase.status == "Active",
                MHSPurchase.supplier_id == supplier_id,
            ).all()
        }

    def lot_allowed(target_lot_id):
        if lot_id and target_lot_id != lot_id:
            return False
        if supplier_lot_ids is not None and target_lot_id not in supplier_lot_ids:
            return False
        return True

    def date_allowed(value):
        if value is None:
            return True
        if start_date and value < start_date:
            return False
        if end_date and value > end_date:
            return False
        return True

    # ------------------------------------------------------------------
    # Purchasing metrics
    # ------------------------------------------------------------------
    purchase_rows = MHSPurchase.query.filter_by(
        company_id=company.id, status="Active"
    ).all()
    filtered_purchases = [
        p for p in purchase_rows
        if lot_allowed(p.lot_id)
        and date_allowed(p.purchase_date)
        and (not supplier_id or p.supplier_id == supplier_id)
        and (not coffee_type or p.coffee_type == coffee_type)
    ]

    purchased_kg = sum(float(p.weight or 0) for p in filtered_purchases)
    purchase_value = sum(float(p.total_amount or 0) for p in filtered_purchases)
    avg_cost = purchase_value / purchased_kg if purchased_kg else 0
    purchase_count = len(filtered_purchases)

    supplier_stats = {}
    coffee_stats = {}
    for p in filtered_purchases:
        sid = p.supplier_id
        stat = supplier_stats.setdefault(sid, {
            "name": p.supplier.name if p.supplier else "Unknown",
            "deliveries": 0, "weight": 0.0, "value": 0.0
        })
        stat["deliveries"] += 1
        stat["weight"] += float(p.weight or 0)
        stat["value"] += float(p.total_amount or 0)
        coffee_stats[p.coffee_type] = coffee_stats.get(p.coffee_type, 0) + float(p.weight or 0)

    # Attach quality averages to supplier performance using analyses from the
    # supplier's purchased lots that fall inside the active dashboard period.
    all_dashboard_analyses = MHSAnalysis.query.filter_by(
        company_id=company.id, status="Active"
    ).all()
    for sid, stat in supplier_stats.items():
        supplier_lots_for_stats = {
            p.lot_id for p in filtered_purchases if p.supplier_id == sid
        }
        quality_rows = [
            a for a in all_dashboard_analyses
            if a.lot_id in supplier_lots_for_stats and date_allowed(a.analysis_date)
        ]
        general_q = [float(a.general_outturn) for a in quality_rows if a.general_outturn is not None]
        net_q = [float(a.net_outturn) for a in quality_rows if a.net_outturn is not None]
        stat["avg_general_ot"] = sum(general_q) / len(general_q) if general_q else None
        stat["avg_net_ot"] = sum(net_q) / len(net_q) if net_q else None

    top_suppliers = sorted(supplier_stats.values(), key=lambda x: x["weight"], reverse=True)[:10]
    for s in top_suppliers:
        s["avg_cost"] = s["value"] / s["weight"] if s["weight"] else 0
        s["share"] = s["weight"] / purchased_kg * 100 if purchased_kg else 0

    coffee_mix = sorted(coffee_stats.items(), key=lambda x: x[1], reverse=True)
    max_supplier_weight = max([s["weight"] for s in top_suppliers], default=0)
    max_coffee_weight = max([x[1] for x in coffee_mix], default=0)

    # ------------------------------------------------------------------
    # Quality metrics
    # ------------------------------------------------------------------
    analyses = MHSAnalysis.query.filter_by(
        company_id=company.id, status="Active"
    ).all()
    filtered_analyses = []
    for a in analyses:
        if not lot_allowed(a.lot_id) or not date_allowed(a.analysis_date):
            continue
        if coffee_type and (not a.lot or a.lot.coffee_type != coffee_type):
            continue
        filtered_analyses.append(a)

    moisture_values = [float(a.moisture) for a in filtered_analyses if a.moisture is not None]
    general_values = [float(a.general_outturn) for a in filtered_analyses if a.general_outturn is not None]
    net_values = [float(a.net_outturn) for a in filtered_analyses if a.net_outturn is not None]
    defect_pct_values = [
        float(a.general_outturn or 0) - float(a.net_outturn or 0)
        for a in filtered_analyses if a.general_outturn is not None and a.net_outturn is not None
    ]
    avg_moisture = sum(moisture_values) / len(moisture_values) if moisture_values else None
    avg_general_ot = sum(general_values) / len(general_values) if general_values else None
    avg_net_ot = sum(net_values) / len(net_values) if net_values else None
    avg_defects_pct = sum(defect_pct_values) / len(defect_pct_values) if defect_pct_values else None

    # ------------------------------------------------------------------
    # Processing metrics
    # ------------------------------------------------------------------
    productions = MHSProduction.query.filter_by(company_id=company.id).all()
    filtered_productions = []
    for p in productions:
        if not lot_allowed(p.lot_id) or not date_allowed(p.production_date):
            continue
        if coffee_type and p.source_coffee_type != coffee_type:
            continue
        filtered_productions.append(p)

    completed_productions = [p for p in filtered_productions if p.status == "Completed"]
    open_productions = [p for p in filtered_productions if p.status == "Open"]
    production_input = sum(float(p.actual_input_weight or 0) for p in completed_productions)
    production_output = sum(float(p.total_clean_output or 0) for p in completed_productions)
    expected_output = sum(float(p.expected_clean_weight or 0) for p in completed_productions)
    processing_loss = sum(float(p.processing_loss or 0) for p in completed_productions)
    byproducts = sum(float(p.total_byproducts or 0) for p in completed_productions)
    dust = sum(float(p.dust or 0) for p in completed_productions)
    stones = sum(float(p.stones or 0) for p in completed_productions)
    rabble = sum(float(p.rabble or 0) for p in completed_productions)
    avg_actual_ot = (
        sum(float(p.actual_outturn or 0) for p in completed_productions) / len(completed_productions)
        if completed_productions else None
    )
    output_variance = production_output - expected_output

    # ------------------------------------------------------------------
    # Current live inventory. Date does not alter a current balance.
    # Batch, supplier, coffee and station filters still apply.
    # ------------------------------------------------------------------
    stocks = MHSInventoryStock.query.filter_by(
        company_id=company.id, status="Active"
    ).all()
    filtered_stocks = []
    for s in stocks:
        if float(s.current_weight or 0) <= 0 or not lot_allowed(s.lot_id):
            continue
        if station and (s.station or "") != station:
            continue
        if coffee_type:
            lot = MHSLot.query.filter_by(id=s.lot_id, company_id=company.id).first()
            if lot and lot.coffee_type != coffee_type and coffee_type.lower() not in (s.product or "").lower():
                continue
        filtered_stocks.append(s)

    inventory_kg = sum(float(s.current_weight or 0) for s in filtered_stocks)
    inventory_by_product = {}
    inventory_by_location = {}
    for s in filtered_stocks:
        inventory_by_product[s.product] = inventory_by_product.get(s.product, 0) + float(s.current_weight or 0)
        loc = f"{s.station or 'Unassigned'} / {s.warehouse or 'Unassigned'}"
        inventory_by_location[loc] = inventory_by_location.get(loc, 0) + float(s.current_weight or 0)
    inventory_products = sorted(inventory_by_product.items(), key=lambda x: x[1], reverse=True)
    inventory_locations = sorted(inventory_by_location.items(), key=lambda x: x[1], reverse=True)
    max_inventory_weight = max([x[1] for x in inventory_products], default=0)

    # ------------------------------------------------------------------
    # Operational alerts / selected batch chain
    # ------------------------------------------------------------------
    relevant_lots = [l for l in lots_list if lot_allowed(l.id) and (not coffee_type or l.coffee_type == coffee_type)]
    needs_drying = sum(1 for l in relevant_lots if l.readiness == "Needs Drying")
    awaiting_analysis = sum(
        1 for l in relevant_lots
        if l.readiness not in {"Needs Drying", "Drying", "In Production", "In Inventory"}
        and not _mhs_latest_analysis(company.id, l.id)
    )
    ready_for_production = sum(
        1 for l in relevant_lots
        if _mhs_latest_analysis(company.id, l.id)
        and l.readiness not in {"Needs Drying", "Drying", "In Production", "Produced / Awaiting Inventory", "In Inventory"}
    )
    unassigned_stock = sum(
        float(s.current_weight or 0) for s in filtered_stocks
        if not s.station or not s.warehouse
    )

    selected_lot = None
    batch_chain = None
    if lot_id:
        selected_lot = MHSLot.query.filter_by(id=lot_id, company_id=company.id).first()
        if selected_lot:
            lot_purchases = [p for p in purchase_rows if p.lot_id == lot_id]
            lot_drying = MHSDrying.query.filter_by(company_id=company.id, lot_id=lot_id).order_by(MHSDrying.id.desc()).first()
            lot_analysis = MHSAnalysis.query.filter_by(company_id=company.id, lot_id=lot_id, status="Active").order_by(MHSAnalysis.id.desc()).first()
            lot_production = MHSProduction.query.filter_by(company_id=company.id, lot_id=lot_id).order_by(MHSProduction.id.desc()).first()
            lot_stock = sum(
                float(s.current_weight or 0) for s in stocks
                if s.lot_id == lot_id and float(s.current_weight or 0) > 0
            )
            batch_chain = {
                "purchase_weight": sum(float(p.weight or 0) for p in lot_purchases),
                "dry_weight": float(lot_drying.dry_weight or 0) if lot_drying else None,
                "general_ot": float(lot_analysis.general_outturn) if lot_analysis and lot_analysis.general_outturn is not None else None,
                "net_ot": float(lot_analysis.net_outturn) if lot_analysis and lot_analysis.net_outturn is not None else None,
                "production_input": float(lot_production.actual_input_weight or 0) if lot_production else None,
                "expected_output": float(lot_production.expected_clean_weight or 0) if lot_production else None,
                "actual_output": float(lot_production.total_clean_output or 0) if lot_production and lot_production.status == "Completed" else None,
                "dust": float(lot_production.dust or 0) if lot_production else 0,
                "stones": float(lot_production.stones or 0) if lot_production else 0,
                "rabble": float(lot_production.rabble or 0) if lot_production else 0,
                "processing_loss": float(lot_production.processing_loss or 0) if lot_production else 0,
                "inventory": lot_stock,
            }

    recent = sorted(filtered_purchases, key=lambda p: (p.purchase_date, p.id), reverse=True)[:8]

    return render_template(
        "mhs_dashboard.html",
        company=company,
        period=period,
        start_date=start_date,
        end_date=end_date,
        selected_lot_id=lot_id,
        selected_supplier_id=supplier_id,
        selected_coffee_type=coffee_type,
        selected_station=station,
        suppliers_list=suppliers_list,
        lots_list=lots_list,
        coffee_types=coffee_types,
        stations=stations,
        purchased_kg=purchased_kg,
        purchase_value=purchase_value,
        avg_cost=avg_cost,
        purchase_count=purchase_count,
        top_suppliers=top_suppliers,
        coffee_mix=coffee_mix,
        max_supplier_weight=max_supplier_weight,
        max_coffee_weight=max_coffee_weight,
        avg_moisture=avg_moisture,
        avg_general_ot=avg_general_ot,
        avg_net_ot=avg_net_ot,
        avg_defects_pct=avg_defects_pct,
        production_input=production_input,
        production_output=production_output,
        expected_output=expected_output,
        output_variance=output_variance,
        processing_loss=processing_loss,
        byproducts=byproducts,
        dust=dust,
        stones=stones,
        rabble=rabble,
        avg_actual_ot=avg_actual_ot,
        open_production_count=len(open_productions),
        inventory_kg=inventory_kg,
        inventory_products=inventory_products,
        inventory_locations=inventory_locations,
        max_inventory_weight=max_inventory_weight,
        needs_drying=needs_drying,
        awaiting_analysis=awaiting_analysis,
        ready_for_production=ready_for_production,
        unassigned_stock=unassigned_stock,
        selected_lot=selected_lot,
        batch_chain=batch_chain,
        recent=recent,
    )


@app.route("/mhs/suppliers", methods=["GET", "POST"])
@login_required
def mhs_suppliers():
    company = _require_mhs()
    if request.method == "POST":
        if not _mhs_can_edit():
            abort(403)
        name = (request.form.get("name") or "").strip()
        if not name:
            flash("Supplier name is required.")
            return redirect(url_for("mhs_suppliers"))
        code = _mhs_next_code(MHSSupplier, company.id, "code", "MHS-S", 4)
        supplier = MHSSupplier(
            company_id=company.id,
            code=code,
            name=name,
            phone=(request.form.get("phone") or "").strip() or None,
            location=(request.form.get("location") or "").strip() or None,
            notes=(request.form.get("notes") or "").strip() or None,
            status="Active",
        )
        db.session.add(supplier)
        db.session.commit()
        log_action("CREATE", "MHS Suppliers", supplier.id, f"{supplier.code} - {supplier.name}")
        flash(f"Supplier {supplier.code} added.")
        return redirect(url_for("mhs_suppliers"))

    rows = MHSSupplier.query.filter_by(company_id=company.id).order_by(MHSSupplier.id.desc()).all()
    next_code = _mhs_next_code(MHSSupplier, company.id, "code", "MHS-S", 4)
    return render_template("mhs_suppliers.html", rows=rows, next_code=next_code)


@app.route("/mhs/suppliers/<int:id>/edit", methods=["GET", "POST"])
@login_required
def mhs_supplier_edit(id):
    company = _require_mhs()
    if not _mhs_can_edit():
        abort(403)
    row = MHSSupplier.query.filter_by(id=id, company_id=company.id).first_or_404()
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        if not name:
            flash("Supplier name is required.")
            return redirect(url_for("mhs_supplier_edit", id=id))
        row.name = name
        row.phone = (request.form.get("phone") or "").strip() or None
        row.location = (request.form.get("location") or "").strip() or None
        row.notes = (request.form.get("notes") or "").strip() or None
        row.status = request.form.get("status") if request.form.get("status") in {"Active", "Inactive"} else "Active"
        db.session.commit()
        log_action("EDIT", "MHS Suppliers", row.id, row.code)
        flash("Supplier updated.")
        return redirect(url_for("mhs_suppliers"))
    return render_template("mhs_supplier_edit.html", row=row)


@app.route("/mhs/suppliers/<int:id>/delete", methods=["POST"])
@login_required
def mhs_supplier_delete(id):
    company = _require_mhs()
    _mhs_admin()
    row = MHSSupplier.query.filter_by(id=id, company_id=company.id).first_or_404()
    if MHSPurchase.query.filter_by(company_id=company.id, supplier_id=row.id, status="Active").first():
        flash("This supplier has purchases and cannot be deleted.")
        return redirect(url_for("mhs_suppliers"))
    db.session.delete(row)
    db.session.commit()
    log_action("DELETE", "MHS Suppliers", id, "Unused supplier deleted")
    flash("Supplier deleted.")
    return redirect(url_for("mhs_suppliers"))


@app.route("/mhs/purchases", methods=["GET", "POST"])
@login_required
def mhs_purchases():
    company = _require_mhs()
    if request.method == "POST":
        if not _mhs_can_edit():
            abort(403)
        try:
            supplier_id = int(request.form.get("supplier_id") or 0)
            weight = float(request.form.get("weight") or 0)
            price = float(request.form.get("price_per_kg") or 0)
            moisture_raw = (request.form.get("moisture") or "").strip()
            moisture = float(moisture_raw) if moisture_raw else None
            purchase_date = datetime.strptime(request.form.get("purchase_date"), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            flash("Check the date, weight, moisture and price values.")
            return redirect(url_for("mhs_purchases"))

        supplier = MHSSupplier.query.filter_by(
            id=supplier_id, company_id=company.id, status="Active"
        ).first()
        coffee_type = (request.form.get("coffee_type") or "").strip()
        if not supplier:
            flash("Select an active supplier for this company.")
            return redirect(url_for("mhs_purchases"))
        if coffee_type not in MHS_PURCHASE_TYPES:
            flash("Select a valid coffee type.")
            return redirect(url_for("mhs_purchases"))
        if weight <= 0 or price < 0:
            flash("Weight must be above zero and price cannot be negative.")
            return redirect(url_for("mhs_purchases"))
        if moisture is not None and (moisture < 0 or moisture > 100):
            flash("Moisture must be between 0 and 100%.")
            return redirect(url_for("mhs_purchases"))

        purchase_no = _mhs_next_code(MHSPurchase, company.id, "purchase_no", "MHS-PUR", 4)
        lot_no = _mhs_next_code(MHSLot, company.id, "lot_no", "MHS", 4)
        needs_drying, readiness = _mhs_purchase_readiness(company.id, coffee_type, moisture)
        source_location = (request.form.get("source_location") or "").strip() or None

        lot = MHSLot(
            company_id=company.id,
            lot_no=lot_no,
            coffee_type=coffee_type,
            coffee_state=coffee_type,
            current_weight=weight,
            current_moisture=moisture,
            source_location=source_location,
            readiness=readiness,
            status="Active",
        )
        db.session.add(lot)
        db.session.flush()

        purchase = MHSPurchase(
            company_id=company.id,
            purchase_no=purchase_no,
            purchase_date=purchase_date,
            supplier_id=supplier.id,
            lot_id=lot.id,
            coffee_type=coffee_type,
            weight=weight,
            moisture=moisture,
            price_per_kg=price,
            total_amount=weight * price,
            source_location=source_location,
            needs_drying=needs_drying,
            status="Active",
            notes=(request.form.get("notes") or "").strip() or None,
            created_by=session.get("user_id"),
        )
        db.session.add(purchase)
        db.session.commit()
        log_action("CREATE", "MHS Purchases", purchase.id, f"{purchase.purchase_no} / {lot.lot_no}")
        flash(f"Purchase {purchase.purchase_no} saved. Lot {lot.lot_no} created automatically.")
        return redirect(url_for("mhs_purchases"))

    rows = MHSPurchase.query.filter_by(company_id=company.id, status="Active").order_by(
        MHSPurchase.purchase_date.desc(), MHSPurchase.id.desc()
    ).all()
    suppliers = MHSSupplier.query.filter_by(company_id=company.id, status="Active").order_by(MHSSupplier.name).all()
    return render_template(
        "mhs_purchases.html",
        rows=rows,
        suppliers=suppliers,
        purchase_types=MHS_PURCHASE_TYPES,
        today=datetime.utcnow().date().isoformat(),
    )


@app.route("/mhs/purchases/<int:id>/edit", methods=["GET", "POST"])
@login_required
def mhs_purchase_edit(id):
    company = _require_mhs()
    if not _mhs_can_edit():
        abort(403)
    row = MHSPurchase.query.filter_by(id=id, company_id=company.id, status="Active").first_or_404()
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first_or_404()
    if _mhs_downstream_exists_for_lot(company.id, lot.id):
        flash("This purchase already has drying or analysis records. Edit/delete those downstream records first.")
        return redirect(url_for("mhs_purchases"))
    if request.method == "POST":
        try:
            supplier_id = int(request.form.get("supplier_id") or 0)
            weight = float(request.form.get("weight") or 0)
            price = float(request.form.get("price_per_kg") or 0)
            moisture_raw = (request.form.get("moisture") or "").strip()
            moisture = float(moisture_raw) if moisture_raw else None
            purchase_date = datetime.strptime(request.form.get("purchase_date"), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            flash("Check the date, weight, moisture and price values.")
            return redirect(url_for("mhs_purchase_edit", id=id))
        supplier = MHSSupplier.query.filter_by(id=supplier_id, company_id=company.id, status="Active").first()
        coffee_type = (request.form.get("coffee_type") or "").strip()
        if not supplier or coffee_type not in MHS_PURCHASE_TYPES or weight <= 0 or price < 0:
            flash("Check supplier, coffee type, weight and price.")
            return redirect(url_for("mhs_purchase_edit", id=id))
        if moisture is not None and (moisture < 0 or moisture > 100):
            flash("Moisture must be between 0 and 100%.")
            return redirect(url_for("mhs_purchase_edit", id=id))

        needs_drying, readiness = _mhs_purchase_readiness(company.id, coffee_type, moisture)
        source_location = (request.form.get("source_location") or "").strip() or None
        row.purchase_date = purchase_date
        row.supplier_id = supplier.id
        row.coffee_type = coffee_type
        row.weight = weight
        row.moisture = moisture
        row.price_per_kg = price
        row.total_amount = weight * price
        row.source_location = source_location
        row.needs_drying = needs_drying
        row.notes = (request.form.get("notes") or "").strip() or None
        lot.coffee_type = coffee_type
        lot.coffee_state = coffee_type
        lot.current_weight = weight
        lot.current_moisture = moisture
        lot.source_location = source_location
        lot.readiness = readiness
        db.session.commit()
        log_action("EDIT", "MHS Purchases", row.id, row.purchase_no)
        flash("Purchase and its source lot updated.")
        return redirect(url_for("mhs_purchases"))

    suppliers = MHSSupplier.query.filter_by(company_id=company.id, status="Active").order_by(MHSSupplier.name).all()
    return render_template(
        "mhs_purchase_edit.html",
        row=row,
        suppliers=suppliers,
        purchase_types=MHS_PURCHASE_TYPES,
    )


@app.route("/mhs/purchases/<int:id>/delete", methods=["POST"])
@login_required
def mhs_purchase_delete(id):
    company = _require_mhs()
    _mhs_admin()
    row = MHSPurchase.query.filter_by(id=id, company_id=company.id, status="Active").first_or_404()
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first()
    if lot and _mhs_downstream_exists_for_lot(company.id, lot.id):
        flash("This purchase has drying or analysis records. Delete those downstream records first.")
        return redirect(url_for("mhs_purchases"))
    purchase_no = row.purchase_no
    lot_no = lot.lot_no if lot else ""
    db.session.delete(row)
    if lot:
        db.session.delete(lot)
    db.session.commit()
    log_action("DELETE", "MHS Purchases", id, f"{purchase_no} / {lot_no}")
    flash("Unused trial purchase and its source lot deleted.")
    return redirect(url_for("mhs_purchases"))


@app.route("/mhs/lots")
@login_required
def mhs_lots():
    company = _require_mhs()
    rows = MHSLot.query.filter_by(company_id=company.id).order_by(MHSLot.id.desc()).all()
    return render_template("mhs_lots.html", rows=rows)


@app.route("/mhs/settings", methods=["GET", "POST"])
@login_required
def mhs_settings():
    company = _require_mhs()
    if request.method == "POST":
        _mhs_admin()
        values = {
            "dry_parchment_ready_moisture": request.form.get("dry_parchment_ready_moisture"),
            "drugar_ready_moisture": request.form.get("drugar_ready_moisture"),
        }
        try:
            parsed = {k: float(v) for k, v in values.items()}
        except (TypeError, ValueError):
            flash("Enter valid moisture percentages.")
            return redirect(url_for("mhs_settings"))
        if any(v <= 0 or v > 30 for v in parsed.values()):
            flash("Processing moisture thresholds must be above 0 and not more than 30%.")
            return redirect(url_for("mhs_settings"))
        for key, value in parsed.items():
            row = MHSSetting.query.filter_by(company_id=company.id, setting_key=key).first()
            if not row:
                row = MHSSetting(company_id=company.id, setting_key=key, setting_value=str(value))
                db.session.add(row)
            else:
                row.setting_value = str(value)
        db.session.commit()
        log_action("EDIT", "MHS Settings", company.id, "Updated moisture thresholds")
        flash("Moisture rules updated.")
        return redirect(url_for("mhs_settings"))

    return render_template(
        "mhs_settings.html",
        dry_parchment=_mhs_setting_float(company.id, "dry_parchment_ready_moisture", 13.5),
        drugar=_mhs_setting_float(company.id, "drugar_ready_moisture", 13.5),
    )


# ---------------------------------------------------------------------------
# Mothers Harvest Suppliers - Version 8.2 Drying & Analysis
# ---------------------------------------------------------------------------

def _mhs_downstream_exists_for_lot(company_id, lot_id):
    return (
        MHSDrying.query.filter_by(company_id=company_id, lot_id=lot_id).first()
        or MHSAnalysis.query.filter_by(company_id=company_id, lot_id=lot_id, status="Active").first()
        or MHSProduction.query.filter_by(company_id=company_id, lot_id=lot_id).first()
        or MHSProductionLot.query.filter_by(company_id=company_id, lot_id=lot_id).first()
    )


def _mhs_refresh_lot_readiness(company, lot):
    if lot.coffee_type in {"Parchment Cherries", "Wet Parchment"}:
        # Once a drying record is completed the lot becomes Dry Parchment.
        lot.readiness = "Needs Drying"
        return
    needs_drying, readiness = _mhs_purchase_readiness(
        company.id, lot.coffee_type, lot.current_moisture
    )
    lot.readiness = readiness


@app.route("/mhs/drying", methods=["GET", "POST"])
@login_required
def mhs_drying():
    company = _require_mhs()
    if request.method == "POST":
        if not _mhs_can_edit():
            abort(403)
        try:
            lot_id = int(request.form.get("lot_id") or 0)
            start_date = datetime.strptime(request.form.get("start_date"), "%Y-%m-%d").date()
            input_weight = float(request.form.get("input_weight") or 0)
            start_mc_raw = (request.form.get("start_moisture") or "").strip()
            start_mc = float(start_mc_raw) if start_mc_raw else None
        except (TypeError, ValueError):
            flash("Check the lot, date, input weight and moisture.")
            return redirect(url_for("mhs_drying"))

        lot = MHSLot.query.filter_by(id=lot_id, company_id=company.id, status="Active").first()
        if not lot:
            flash("Select a valid lot for this company.")
            return redirect(url_for("mhs_drying"))
        if input_weight <= 0 or input_weight > float(lot.current_weight or 0) + 0.0001:
            flash("Drying input must be above zero and cannot exceed the lot's current weight.")
            return redirect(url_for("mhs_drying"))
        if MHSDrying.query.filter_by(company_id=company.id, lot_id=lot.id, status="Drying").first():
            flash("This lot already has an open drying record.")
            return redirect(url_for("mhs_drying"))

        row = MHSDrying(
            company_id=company.id,
            drying_no=_mhs_next_code(MHSDrying, company.id, "drying_no", "MHS-DRY", 4),
            lot_id=lot.id,
            start_date=start_date,
            input_weight=input_weight,
            start_moisture=start_mc if start_mc is not None else lot.current_moisture,
            location=(request.form.get("location") or "").strip() or None,
            supervisor=(request.form.get("supervisor") or "").strip() or None,
            notes=(request.form.get("notes") or "").strip() or None,
            status="Drying",
            created_by=session.get("user_id"),
        )
        lot.readiness = "Drying"
        db.session.add(row)
        db.session.commit()
        log_action("CREATE", "MHS Drying", row.id, f"{row.drying_no} / {lot.lot_no}")
        flash(f"Drying record {row.drying_no} started.")
        return redirect(url_for("mhs_drying"))

    rows = MHSDrying.query.filter_by(company_id=company.id).order_by(MHSDrying.id.desc()).all()
    lots = MHSLot.query.filter(
        MHSLot.company_id == company.id,
        MHSLot.status == "Active",
        MHSLot.readiness.in_(["Needs Drying", "Drying"]),
    ).order_by(MHSLot.lot_no).all()
    return render_template(
        "mhs_drying.html", rows=rows, lots=lots,
        today=datetime.utcnow().date().isoformat()
    )


@app.route("/mhs/drying/<int:id>/edit", methods=["GET", "POST"])
@login_required
def mhs_drying_edit(id):
    company = _require_mhs()
    if not _mhs_can_edit():
        abort(403)
    row = MHSDrying.query.filter_by(id=id, company_id=company.id).first_or_404()
    if request.method == "POST":
        try:
            row.start_date = datetime.strptime(request.form.get("start_date"), "%Y-%m-%d").date()
            input_weight = float(request.form.get("input_weight") or 0)
            start_mc_raw = (request.form.get("start_moisture") or "").strip()
            start_mc = float(start_mc_raw) if start_mc_raw else None
        except (TypeError, ValueError):
            flash("Check the date, weight and moisture.")
            return redirect(url_for("mhs_drying_edit", id=id))
        if input_weight <= 0:
            flash("Input weight must be above zero.")
            return redirect(url_for("mhs_drying_edit", id=id))
        row.input_weight = input_weight
        row.start_moisture = start_mc
        row.location = (request.form.get("location") or "").strip() or None
        row.supervisor = (request.form.get("supervisor") or "").strip() or None
        row.notes = (request.form.get("notes") or "").strip() or None
        db.session.commit()
        log_action("EDIT", "MHS Drying", row.id, row.drying_no)
        flash("Drying record updated.")
        return redirect(url_for("mhs_drying"))
    return render_template("mhs_drying_edit.html", row=row)


@app.route("/mhs/drying/<int:id>/finish", methods=["GET", "POST"])
@login_required
def mhs_drying_finish(id):
    company = _require_mhs()
    if not _mhs_can_edit():
        abort(403)
    row = MHSDrying.query.filter_by(id=id, company_id=company.id).first_or_404()
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first_or_404()
    if row.status == "Completed":
        flash("This drying record is already completed.")
        return redirect(url_for("mhs_drying"))

    if request.method == "POST":
        try:
            end_date = datetime.strptime(request.form.get("end_date"), "%Y-%m-%d").date()
            dry_weight = float(request.form.get("dry_weight") or 0)
            final_moisture = float(request.form.get("final_moisture") or 0)
        except (TypeError, ValueError):
            flash("Check the finish date, dry weight and final moisture.")
            return redirect(url_for("mhs_drying_finish", id=id))
        if dry_weight <= 0 or dry_weight > row.input_weight + 0.0001:
            flash("Actual dry weight must be above zero and cannot exceed drying input.")
            return redirect(url_for("mhs_drying_finish", id=id))
        if final_moisture <= 0 or final_moisture > 30:
            flash("Enter a valid final moisture percentage.")
            return redirect(url_for("mhs_drying_finish", id=id))

        row.end_date = end_date
        row.dry_weight = dry_weight
        row.final_moisture = final_moisture
        row.drying_loss = max(0, row.input_weight - dry_weight)
        row.outturn = (dry_weight / row.input_weight * 100) if row.input_weight else 0
        row.status = "Completed"

        # Phase 8.2 uses one source lot per drying record. Completion replaces
        # the drying input with actual dry output; no Stancoff inventory is used.
        original_lot_weight = float(lot.current_weight or 0)
        lot.current_weight = max(0, original_lot_weight - row.input_weight) + dry_weight
        lot.current_moisture = final_moisture
        if lot.coffee_type in {"Parchment Cherries", "Wet Parchment", "Dry Parchment"}:
            lot.coffee_type = "Dry Parchment"
            lot.coffee_state = "Dry Parchment"
        needs_drying, readiness = _mhs_purchase_readiness(
            company.id, lot.coffee_type, final_moisture
        )
        lot.readiness = readiness

        db.session.commit()
        log_action("FINISH", "MHS Drying", row.id, f"{row.drying_no} / {lot.lot_no}")
        flash(f"{row.drying_no} completed. Actual dry weight is now {dry_weight:,.2f} kg.")
        return redirect(url_for("mhs_drying"))

    return render_template(
        "mhs_drying_finish.html", row=row, lot=lot,
        today=datetime.utcnow().date().isoformat()
    )


@app.route("/mhs/drying/<int:id>/delete", methods=["POST"])
@login_required
def mhs_drying_delete(id):
    company = _require_mhs()
    _mhs_admin()
    row = MHSDrying.query.filter_by(id=id, company_id=company.id).first_or_404()
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first()
    if MHSProduction.query.filter_by(company_id=company.id, lot_id=row.lot_id).first():
        flash("This lot already has production records. Delete production first before deleting drying.")
        return redirect(url_for("mhs_drying"))
    if MHSAnalysis.query.filter_by(company_id=company.id, lot_id=row.lot_id, status="Active").first():
        flash("Delete the linked analysis first before deleting this drying record.")
        return redirect(url_for("mhs_drying"))

    if lot:
        if row.status == "Completed" and row.dry_weight is not None:
            # Reverse the completion mass change safely.
            lot.current_weight = max(0, float(lot.current_weight or 0) - float(row.dry_weight or 0)) + float(row.input_weight or 0)
            lot.current_moisture = row.start_moisture
            # Restore the purchase state where available.
            purchase = MHSPurchase.query.filter_by(company_id=company.id, lot_id=lot.id, status="Active").first()
            if purchase:
                lot.coffee_type = purchase.coffee_type
                lot.coffee_state = purchase.coffee_type
                lot.current_moisture = purchase.moisture
                _, readiness = _mhs_purchase_readiness(company.id, purchase.coffee_type, purchase.moisture)
                lot.readiness = readiness
            else:
                _mhs_refresh_lot_readiness(company, lot)
        elif row.status == "Drying":
            _, readiness = _mhs_purchase_readiness(company.id, lot.coffee_type, lot.current_moisture)
            lot.readiness = readiness

    drying_no = row.drying_no
    db.session.delete(row)
    db.session.commit()
    log_action("DELETE", "MHS Drying", id, drying_no)
    flash("Drying record deleted and the lot was restored.")
    return redirect(url_for("mhs_drying"))


def _mhs_analysis_values(form, lot):
    """
    Parchment workflow (8.4.1):
      Sample size -> moisture -> General Outturn -> Net Outturn.
      Defects % = General Outturn - Net Outturn.
    The equivalent hulled/sound/defect gram weights are derived automatically
    so older reports/data relationships remain compatible.

    Other coffee types retain the detailed physical-defect workflow.
    """
    try:
        sample = float(form.get("sample_size") or 0)
    except ValueError:
        raise ValueError("Sample size must be a valid number.")

    moisture_raw = (form.get("moisture") or "").strip()
    try:
        moisture = float(moisture_raw) if moisture_raw else None
    except ValueError:
        raise ValueError("Moisture must be a valid number.")

    if sample <= 0:
        raise ValueError("Sample size must be above zero.")

    parchment = lot.coffee_type in {"Parchment Cherries", "Wet Parchment", "Dry Parchment"}
    defect_fields = [
        "blacks", "partly_blacks", "insect_damaged", "ut200", "diseased",
        "chalky_whites", "faded", "withered", "broken_pulp_nipped", "pods",
        "foreign_matter",
    ]

    if parchment:
        try:
            general = float(form.get("general_outturn") or 0)
            net = float(form.get("net_outturn") or 0)
        except ValueError:
            raise ValueError("General Outturn and Net Outturn must be valid numbers.")

        if general <= 0 or general > 100:
            raise ValueError("General Outturn must be above 0% and not exceed 100%.")
        if net < 0 or net > general:
            raise ValueError("Net Outturn cannot be negative or higher than General Outturn.")

        # User's required rule: defects are the reduction from general to net.
        defects_percent = general - net
        hulled = sample * general / 100
        sound = sample * net / 100
        defects_weight = sample * defects_percent / 100

        # Detailed physical defects/grade percentages are intentionally not
        # required for parchment in this simplified analysis format.
        defects = {key: 0.0 for key in defect_fields}
        aa = ab = cpb = wugar = None
    else:
        defects = {}
        for key in defect_fields:
            try:
                defects[key] = float(form.get(key) or 0)
            except ValueError:
                raise ValueError("All defect weights must be valid numbers.")
            if defects[key] < 0:
                raise ValueError("Defect weights cannot be negative.")

        defects_weight_raw = (form.get("defects_weight") or "").strip()
        try:
            defects_weight = float(defects_weight_raw) if defects_weight_raw else sum(defects.values())
        except ValueError:
            raise ValueError("Total defects must be a valid number.")
        if defects_weight < 0 or defects_weight > sample:
            raise ValueError("Defects cannot be negative or exceed sample size.")

        sound = sample - defects_weight
        hulled = None
        general = None
        net = sound / sample * 100
        aa = ab = cpb = wugar = None

    return {
        "sample_size": sample,
        "moisture": moisture,
        "defects_weight": defects_weight,
        "sound_weight": sound,
        "hulled_sample_weight": hulled,
        "general_outturn": general,
        "net_outturn": net,
        "aa_percent": aa,
        "ab_percent": ab,
        "cpb_percent": cpb,
        "wugar_percent": wugar,
        **defects,
    }


def _mhs_purchase_volume_for_lot(company_id, lot_id):
    """Total active purchased weight represented by an MHS lot."""
    return float(
        db.session.query(func.coalesce(func.sum(MHSPurchase.weight), 0)).filter(
            MHSPurchase.company_id == company_id,
            MHSPurchase.lot_id == lot_id,
            MHSPurchase.status == "Active",
        ).scalar() or 0
    )


def _mhs_lot_is_analysis_eligible(company_id, lot):
    """Return True only for purchased coffee that has not yet entered production.

    Purchased FAQ / processed coffee is intentionally eligible for its first analysis.
    Internally produced FAQ/graded/intermediate coffee inherits source analysis and is
    not offered again. Once any purchased lot enters production (single or combined),
    it is removed from the new-analysis selector.
    """
    if not lot or lot.company_id != company_id or lot.status != "Active":
        return False
    if float(lot.current_weight or 0) <= 0:
        return False
    if lot.readiness in {"Needs Drying", "Drying", "In Production", "Consumed in Production"}:
        return False

    purchased = MHSPurchase.query.filter_by(
        company_id=company_id, lot_id=lot.id, status="Active"
    ).first()
    if not purchased:
        return False

    direct_production = MHSProduction.query.filter_by(
        company_id=company_id, lot_id=lot.id
    ).first()
    if direct_production:
        return False

    combined_source = MHSProductionLot.query.filter_by(
        company_id=company_id, lot_id=lot.id
    ).first()
    if combined_source:
        return False

    return True


@app.route("/mhs/analysis", methods=["GET", "POST"])
@login_required
def mhs_analysis():
    company = _require_mhs()
    if request.method == "POST":
        if not _mhs_can_quality():
            abort(403)
        try:
            lot_id = int(request.form.get("lot_id") or 0)
            analysis_date = datetime.strptime(request.form.get("analysis_date"), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            flash("Select a lot and valid analysis date.")
            return redirect(url_for("mhs_analysis"))
        lot = MHSLot.query.filter_by(id=lot_id, company_id=company.id, status="Active").first()
        if not lot:
            flash("Select a valid lot for this company.")
            return redirect(url_for("mhs_analysis"))
        if not _mhs_lot_is_analysis_eligible(company.id, lot):
            flash("This lot is not available for a new analysis. Only purchased coffee that has not yet entered production can be selected; purchased FAQ/processed coffee remains eligible before its first production.")
            return redirect(url_for("mhs_analysis"))
        try:
            values = _mhs_analysis_values(request.form, lot)
        except ValueError as exc:
            flash(str(exc))
            return redirect(url_for("mhs_analysis"))

        row = MHSAnalysis(
            company_id=company.id,
            analysis_no=_mhs_next_code(MHSAnalysis, company.id, "analysis_no", "MHS-AN", 4),
            lot_id=lot.id,
            analysis_date=analysis_date,
            color=(request.form.get("color") or "").strip() or None,
            smell=(request.form.get("smell") or "").strip() or None,
            remarks=(request.form.get("remarks") or "").strip() or None,
            analysed_by=(request.form.get("analysed_by") or "").strip() or None,
            created_by=session.get("user_id"),
            **values,
        )
        db.session.add(row)
        lot.readiness = "Analysed"
        db.session.commit()
        log_action("CREATE", "MHS Analysis", row.id, f"{row.analysis_no} / {lot.lot_no}")
        flash(f"Analysis {row.analysis_no} saved.")
        return redirect(url_for("mhs_analysis"))

    rows = MHSAnalysis.query.filter_by(company_id=company.id, status="Active").order_by(MHSAnalysis.id.desc()).all()
    for analysis_row in rows:
        analysis_row.purchase_volume = _mhs_purchase_volume_for_lot(company.id, analysis_row.lot_id)

    candidate_lots = MHSLot.query.filter(
        MHSLot.company_id == company.id,
        MHSLot.status == "Active",
        MHSLot.current_weight > 0,
    ).order_by(MHSLot.lot_no).all()
    lots = [lot for lot in candidate_lots if _mhs_lot_is_analysis_eligible(company.id, lot)]
    for analysis_lot in lots:
        analysis_lot.purchase_volume = _mhs_purchase_volume_for_lot(company.id, analysis_lot.id)

    return render_template(
        "mhs_analysis.html", rows=rows, lots=lots,
        today=datetime.utcnow().date().isoformat()
    )


@app.route("/mhs/analysis/<int:id>/edit", methods=["GET", "POST"])
@login_required
def mhs_analysis_edit(id):
    company = _require_mhs()
    if not _mhs_can_quality():
        abort(403)
    row = MHSAnalysis.query.filter_by(id=id, company_id=company.id, status="Active").first_or_404()
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first_or_404()
    if request.method == "POST":
        try:
            row.analysis_date = datetime.strptime(request.form.get("analysis_date"), "%Y-%m-%d").date()
            values = _mhs_analysis_values(request.form, lot)
        except (TypeError, ValueError) as exc:
            flash(str(exc))
            return redirect(url_for("mhs_analysis_edit", id=id))
        for key, value in values.items():
            setattr(row, key, value)
        row.color = (request.form.get("color") or "").strip() or None
        row.smell = (request.form.get("smell") or "").strip() or None
        row.remarks = (request.form.get("remarks") or "").strip() or None
        row.analysed_by = (request.form.get("analysed_by") or "").strip() or None
        for production in MHSProduction.query.filter_by(company_id=company.id, analysis_id=row.id).all():
            expectations = _mhs_production_expectations(lot, row, float(production.actual_input_weight or 0), production.process_type)
            for key, value in expectations.items():
                setattr(production, key, value)
        db.session.commit()
        log_action("EDIT", "MHS Analysis", row.id, row.analysis_no)
        flash("Analysis updated.")
        return redirect(url_for("mhs_analysis"))
    purchase_volume = _mhs_purchase_volume_for_lot(company.id, lot.id)
    return render_template("mhs_analysis_edit.html", row=row, lot=lot, purchase_volume=purchase_volume)


@app.route("/mhs/analysis/<int:id>/delete", methods=["POST"])
@login_required
def mhs_analysis_delete(id):
    company = _require_mhs()
    _mhs_admin()
    row = MHSAnalysis.query.filter_by(id=id, company_id=company.id, status="Active").first_or_404()
    direct_production = MHSProduction.query.filter_by(company_id=company.id, analysis_id=row.id).first()
    combined_production_link = MHSProductionLot.query.filter_by(
        company_id=company.id, analysis_id=row.id
    ).first()
    if direct_production or combined_production_link:
        flash("This analysis is already linked to production and cannot be deleted. Edit it instead.")
        return redirect(url_for("mhs_analysis"))
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first()
    analysis_no = row.analysis_no
    db.session.delete(row)
    if lot:
        other = MHSAnalysis.query.filter(
            MHSAnalysis.company_id == company.id,
            MHSAnalysis.lot_id == lot.id,
            MHSAnalysis.id != id,
            MHSAnalysis.status == "Active",
        ).first()
        if not other:
            _, readiness = _mhs_purchase_readiness(company.id, lot.coffee_type, lot.current_moisture)
            lot.readiness = readiness
    db.session.commit()
    log_action("DELETE", "MHS Analysis", id, analysis_no)
    flash("Analysis deleted.")
    return redirect(url_for("mhs_analysis"))


@app.route("/mhs/analysis/<int:id>/print")
@login_required
def mhs_analysis_print(id):
    company = _require_mhs()
    row = MHSAnalysis.query.filter_by(id=id, company_id=company.id, status="Active").first_or_404()
    expected = {}
    if row.lot and row.lot.current_weight:
        net_kg = float(row.lot.current_weight) * float(row.net_outturn or 0) / 100
        expected["net_kg"] = net_kg
        expected["aa_kg"] = net_kg * float(row.aa_percent or 0) / 100
        expected["ab_kg"] = net_kg * float(row.ab_percent or 0) / 100
        expected["cpb_kg"] = net_kg * float(row.cpb_percent or 0) / 100
        expected["wugar_kg"] = net_kg * float(row.wugar_percent or 0) / 100
    purchase_volume = _mhs_purchase_volume_for_lot(company.id, row.lot_id)
    return render_template(
        "mhs_analysis_print.html",
        row=row,
        expected=expected,
        company=company,
        purchase_volume=purchase_volume,
    )


# ---------------------------------------------------------------------------
# Mothers Harvest Suppliers - Version 8.3 Production
# ---------------------------------------------------------------------------


def _mhs_refresh_lot_from_inventory(company_id, lot_id):
    lot = MHSLot.query.filter_by(id=lot_id, company_id=company_id, status="Active").first()
    if not lot:
        return
    total = db.session.query(func.coalesce(func.sum(MHSInventoryStock.current_weight), 0)).filter(
        MHSInventoryStock.company_id == company_id,
        MHSInventoryStock.lot_id == lot_id,
        MHSInventoryStock.status == "Active",
        MHSInventoryStock.current_weight > 0,
    ).scalar() or 0
    lot.current_weight = float(total)


def _mhs_production_output_map(row):
    """Return only the physically existing clean outputs from a completed production."""
    outputs = []
    if row.source_coffee_type == "DRUGAR FAQ":
        if row.process_type == "Hulling Only" and float(row.hulled_output or 0) > 0:
            outputs.append(("Hulled DRUGAR", float(row.hulled_output)))
        elif row.process_type == "Gravity Table Only" and float(row.gravity_clean_weight or 0) > 0:
            outputs.append(("Gravity Clean DRUGAR", float(row.gravity_clean_weight)))
        elif row.process_type == "Color Sorting Only" and float(row.color_sorted_weight or 0) > 0:
            outputs.append(("Color Sorted DRUGAR", float(row.color_sorted_weight)))
        elif float(row.drugar_clean_weight or 0) > 0:
            outputs.append(("DRUGAR FAQ", float(row.drugar_clean_weight)))
    else:
        if row.process_type == "Hulling Only" and float(row.hulled_output or 0) > 0:
            outputs.append(("FAQ", float(row.hulled_output)))
        elif row.process_type == "Gravity Table Only" and float(row.gravity_clean_weight or 0) > 0:
            outputs.append(("Gravity Clean", float(row.gravity_clean_weight)))
        elif row.process_type == "Color Sorting Only" and float(row.color_sorted_weight or 0) > 0:
            outputs.append(("Color Sorted Coffee", float(row.color_sorted_weight)))
        else:
            for product, value in [
                ("AA", row.aa_weight), ("AB", row.ab_weight),
                ("CPB", row.cpb_weight), ("WUGAR", row.wugar_weight),
            ]:
                if float(value or 0) > 0:
                    outputs.append((product, float(value)))
    # Full Production clean coffee is terminal. Blacks and Triage are separate
    # reject inventory and may later be selected for Repass.
    if row.process_type == "Full Production":
        if float(row.blacks or 0) > 0:
            outputs.append(("Blacks", float(row.blacks)))
        if float(row.triage or 0) > 0:
            outputs.append(("Triage", float(row.triage)))
    return outputs


def _mhs_consume_prior_inventory_for_production(company_id, row, lot, source_items):
    """Reduce prior live inventory by the quantity deliberately selected for production.

    The factory reweigh is kept separately on row.actual_input_weight, so any scale/handling
    variance remains visible instead of silently changing the source inventory deduction.
    """
    if source_items:
        requirements = []
        for item in source_items:
            selected = float(item.selected_weight if item.selected_weight is not None else item.source_weight or 0)
            requirements.append((item.lot_id, selected))
    else:
        # Legacy/single full-lot records created before partial production support.
        requirements = [(lot.id, float(row.expected_input_weight or row.source_lot_weight or 0))]

    for source_lot_id, required in requirements:
        remaining = max(0.0, required)
        stocks = MHSInventoryStock.query.filter(
            MHSInventoryStock.company_id == company_id,
            MHSInventoryStock.lot_id == source_lot_id,
            MHSInventoryStock.current_weight > 0,
            MHSInventoryStock.status.in_(["Active", "Repass Queue"]),
        ).order_by(MHSInventoryStock.id).all()
        for stock in stocks:
            if stock.product in {"Blacks", "Triage"} or remaining <= 0:
                continue
            available = float(stock.current_weight or 0)
            take = min(available, remaining)
            stock.current_weight = max(0.0, available - take)
            remaining -= take
            if stock.current_weight <= 0.000001:
                stock.current_weight = 0
                stock.status = "Consumed in Production"


def _mhs_restore_prior_inventory_after_deleted_production(company_id, row, source_items):
    """Restore source inventory consumed by a completed linked-source production when safely deleted."""
    if row.status != "Completed" or not source_items:
        return
    for item in source_items:
        selected = float(item.selected_weight if item.selected_weight is not None else item.source_weight or 0)
        if selected <= 0:
            continue
        stock = (MHSInventoryStock.query
                 .filter(MHSInventoryStock.company_id == company_id,
                         MHSInventoryStock.lot_id == item.lot_id,
                         MHSInventoryStock.production_id != row.id)
                 .order_by(MHSInventoryStock.id.desc()).first())
        if stock and stock.product not in {"Blacks", "Triage"}:
            stock.current_weight = float(stock.current_weight or 0) + selected
            stock.status = "Active"


def _mhs_production_inventory_has_movement(company_id, production_id):
    stock_ids = [
        s.id for s in MHSInventoryStock.query.filter_by(
            company_id=company_id, production_id=production_id
        ).all()
    ]
    if not stock_ids:
        return False
    return MHSInventoryMovement.query.filter(
        MHSInventoryMovement.company_id == company_id,
        MHSInventoryMovement.status == "Active",
        (
            MHSInventoryMovement.source_stock_id.in_(stock_ids)
            | MHSInventoryMovement.destination_stock_id.in_(stock_ids)
        ),
    ).first() is not None


def _mhs_sync_production_inventory(company, row, lot):
    """
    Make inventory equal the latest actual production output.
    Production output is the new authoritative weight going forward.
    Existing production-origin stock can be resynchronised only before it has moved.
    """
    if row.status != "Completed":
        return
    if _mhs_production_inventory_has_movement(company.id, row.id):
        raise ValueError(
            "This production has already been moved in inventory. Reverse/correct the movement first before editing production output."
        )

    outputs = _mhs_production_output_map(row)
    existing = MHSInventoryStock.query.filter_by(
        company_id=company.id, production_id=row.id
    ).order_by(MHSInventoryStock.id).all()

    by_product = {}
    for stock in existing:
        by_product.setdefault(stock.product, []).append(stock)

    used = set()
    for product, weight in outputs:
        candidates = by_product.get(product, [])
        stock = next((s for s in candidates if s.id not in used), None)
        if not stock:
            stock = MHSInventoryStock(
                company_id=company.id,
                stock_no=_mhs_next_code(MHSInventoryStock, company.id, "stock_no", "MHS-STK", 5),
                lot_id=lot.id,
                production_id=row.id,
                product=product,
                current_weight=weight,
                moisture=lot.current_moisture,
                station=row.destination_station or "Unassigned",
                warehouse=row.destination_warehouse or "Unassigned",
                status="Active",
            )
            db.session.add(stock)
            db.session.flush()
        else:
            stock.current_weight = weight
            stock.station = row.destination_station or stock.station or "Unassigned"
            stock.warehouse = row.destination_warehouse or stock.warehouse or "Unassigned"
            stock.status = "Active"
        used.add(stock.id)

    for stock in existing:
        if stock.id not in used:
            stock.current_weight = 0
            stock.status = "Superseded"

    lot.readiness = "Final / In Inventory" if row.process_type in {"Full Production", "Color Sorting Only"} else "Ready for Further Processing"
    _mhs_refresh_lot_from_inventory(company.id, lot.id)


def _mhs_inventory_location_label(stock):
    return f"{stock.station or 'Unassigned'} / {stock.warehouse or 'Unassigned'}"


def _mhs_seed_existing_completed_production_inventory(company):
    """One-time-safe backfill: completed productions without stock become inventory."""
    completed = MHSProduction.query.filter_by(company_id=company.id, status="Completed").all()
    for row in completed:
        existing = MHSInventoryStock.query.filter_by(
            company_id=company.id, production_id=row.id
        ).first()
        if existing:
            continue
        lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id, status="Active").first()
        if lot:
            _mhs_sync_production_inventory(company, row, lot)
    db.session.commit()


def _mhs_latest_analysis(company_id, lot_id):
    return MHSAnalysis.query.filter_by(
        company_id=company_id, lot_id=lot_id, status="Active"
    ).order_by(MHSAnalysis.analysis_date.desc(), MHSAnalysis.id.desc()).first()


def _mhs_lot_in_open_production(company_id, lot_id):
    if MHSProduction.query.filter_by(company_id=company_id, lot_id=lot_id, status="Open").first():
        return True
    return bool(
        MHSProductionLot.query
        .join(MHSProduction, MHSProductionLot.production_id == MHSProduction.id)
        .filter(
            MHSProductionLot.company_id == company_id,
            MHSProductionLot.lot_id == lot_id,
            MHSProduction.status == "Open",
        ).first()
    )


def _mhs_production_source_items(company_id, production_id):
    return (
        MHSProductionLot.query
        .filter_by(company_id=company_id, production_id=production_id)
        .order_by(MHSProductionLot.id)
        .all()
    )


def _mhs_analysis_profile_for_lot(company_id, lot, analysis=None, _seen=None):
    """Return effective General/Net OT for a lot, inheriting source analyses for combined outputs."""
    if not lot:
        return {"general": 0.0, "net": 0.0, "analysis_no": None}
    if analysis is None:
        analysis = _mhs_latest_analysis(company_id, lot.id)
    if analysis:
        return {
            "general": float(analysis.general_outturn or 0),
            "net": float(analysis.net_outturn or 0),
            "analysis_no": analysis.analysis_no,
        }

    # A combined/intermediate lot may not have a new analysis of its own. Inherit the
    # weighted source analysis from the production record that created this lot.
    _seen = set(_seen or set())
    if lot.id in _seen:
        return {"general": 0.0, "net": 0.0, "analysis_no": None}
    _seen.add(lot.id)
    parent = (MHSProduction.query
              .filter_by(company_id=company_id, lot_id=lot.id)
              .order_by(MHSProduction.id.desc()).first())
    if not parent:
        return {"general": 0.0, "net": 0.0, "analysis_no": None}
    items = _mhs_production_source_items(company_id, parent.id)
    if not items:
        return {"general": 0.0, "net": 0.0, "analysis_no": None}

    total = 0.0
    general_sum = 0.0
    net_sum = 0.0
    general_weight = 0.0
    net_weight = 0.0
    for item in items:
        src = MHSLot.query.filter_by(id=item.lot_id, company_id=company_id).first()
        if not src:
            continue
        src_analysis = (MHSAnalysis.query.filter_by(id=item.analysis_id, company_id=company_id).first()
                        if item.analysis_id else None)
        profile = _mhs_analysis_profile_for_lot(company_id, src, src_analysis, _seen.copy())
        weight = float(item.allocated_input_weight or item.source_weight or 0)
        if weight <= 0:
            continue
        total += weight
        if profile["general"] > 0:
            general_sum += profile["general"] * weight
            general_weight += weight
        if profile["net"] > 0:
            net_sum += profile["net"] * weight
            net_weight += weight
    return {
        "general": general_sum / general_weight if general_weight else 0.0,
        "net": net_sum / net_weight if net_weight else 0.0,
        "analysis_no": "Inherited weighted analysis" if (general_weight or net_weight) else None,
    }


def _mhs_stage_expected_outturn(lot, profile, process_type):
    """Expected yield for the CURRENT stage, avoiding a second hulling deduction."""
    parchment = lot.coffee_type in {"Parchment Cherries", "Wet Parchment", "Dry Parchment"}
    general = float((profile or {}).get("general") or 0)
    net = float((profile or {}).get("net") or 0)
    if parchment:
        if process_type == "Hulling Only":
            return general
        return net

    # FAQ/graded/gravity-table coffee is already hulled. General OT has already
    # happened, so the remaining clean expectation is Net OT relative to General OT.
    if general > 0 and net > 0:
        return (net / general) * 100.0
    # Purchased FAQ may be analysed directly as hulled coffee and therefore have only
    # a net percentage. In that case its net percentage is already the stage yield.
    if net > 0:
        return net
    return 100.0


def _mhs_combined_expectations(source_pairs, actual_input, process_type):
    """Weighted expected result for a multi-lot load using each lot's current stage."""
    total_source = sum(float(weight or 0) for _, _, weight in source_pairs)
    result = {
        "expected_net_outturn": None,
        "expected_clean_weight": 0.0,
        "expected_aa_weight": None,
        "expected_ab_weight": None,
        "expected_cpb_weight": None,
        "expected_wugar_weight": None,
    }
    allocations = []
    if total_source <= 0 or actual_input <= 0:
        return result, allocations

    for lot, analysis, source_weight in source_pairs:
        source_weight = float(source_weight or 0)
        allocated = actual_input * source_weight / total_source
        allocations.append((lot.id, allocated))
        profile = _mhs_analysis_profile_for_lot(lot.company_id, lot, analysis)
        stage_ot = _mhs_stage_expected_outturn(lot, profile, process_type)
        result["expected_clean_weight"] += allocated * stage_ot / 100.0

    result["expected_net_outturn"] = (
        result["expected_clean_weight"] / actual_input * 100 if actual_input else None
    )
    return result, allocations

def _mhs_recalculate_combined_expectations(company_id, row, actual_input, process_type):
    items = _mhs_production_source_items(company_id, row.id)
    source_pairs = []
    for item in items:
        lot = MHSLot.query.filter_by(id=item.lot_id, company_id=company_id).first()
        analysis = MHSAnalysis.query.filter_by(id=item.analysis_id, company_id=company_id).first() if item.analysis_id else None
        if lot:
            source_pairs.append((lot, analysis, float(item.selected_weight if item.selected_weight is not None else item.source_weight or 0)))
    expectations, allocations = _mhs_combined_expectations(source_pairs, actual_input, process_type)
    allocation_map = dict(allocations)
    for item in items:
        item.allocated_input_weight = float(allocation_map.get(item.lot_id, 0))
    return expectations


def _mhs_restore_combined_source_lots(company_id, row):
    for item in _mhs_production_source_items(company_id, row.id):
        lot = MHSLot.query.filter_by(id=item.lot_id, company_id=company_id).first()
        if not lot:
            continue
        lot.current_weight = float(item.source_weight or 0)
        lot.current_moisture = item.source_moisture
        lot.coffee_type = item.source_coffee_type
        lot.coffee_state = item.source_coffee_state
        lot.readiness = item.source_readiness
        lot.status = "Active"


def _mhs_mark_combined_sources_consumed(company_id, row):
    # Source balances are reduced when production is opened. On completion we only
    # finalise readiness: a partial source remains available; a fully used source is consumed.
    for item in _mhs_production_source_items(company_id, row.id):
        lot = MHSLot.query.filter_by(id=item.lot_id, company_id=company_id).first()
        if lot:
            if float(lot.current_weight or 0) > 0.000001:
                lot.readiness = item.source_readiness or "Ready for Production"
                lot.status = "Active"
            else:
                lot.current_weight = 0
                lot.readiness = "Consumed in Production"


def _mhs_production_source_label(company_id, row):
    items = _mhs_production_source_items(company_id, row.id)
    if not items:
        return row.lot.lot_no if row.lot else "—"
    labels = [item.lot.lot_no for item in items if item.lot]
    return " + ".join(labels) if labels else (row.lot.lot_no if row.lot else "—")


def _mhs_production_expectations(lot, analysis, actual_input, process_type=None):
    """Expected output based on the coffee's CURRENT production stage."""
    result = {
        "expected_net_outturn": None,
        "expected_clean_weight": None,
        "expected_aa_weight": None,
        "expected_ab_weight": None,
        "expected_cpb_weight": None,
        "expected_wugar_weight": None,
    }
    profile = _mhs_analysis_profile_for_lot(lot.company_id, lot, analysis)
    stage_ot = _mhs_stage_expected_outturn(lot, profile, process_type)
    clean = actual_input * stage_ot / 100 if stage_ot else 0
    result["expected_net_outturn"] = stage_ot
    result["expected_clean_weight"] = clean

    # Grade expectations remain available only where the direct analysis contains them.
    parchment = lot.coffee_type in {"Parchment Cherries", "Wet Parchment", "Dry Parchment"}
    if parchment and process_type == "Full Production" and analysis and analysis.aa_percent is not None:
        result["expected_aa_weight"] = clean * float(analysis.aa_percent or 0) / 100
        result["expected_ab_weight"] = clean * float(analysis.ab_percent or 0) / 100
        result["expected_cpb_weight"] = clean * float(analysis.cpb_percent or 0) / 100
        result["expected_wugar_weight"] = clean * float(analysis.wugar_percent or 0) / 100
    return result


def _mhs_production_analysis_summary(company_id, row, source_items):
    """Weighted General/Net analysis and current-stage expectation for reports."""
    pairs = []
    if source_items:
        for item in source_items:
            lot = MHSLot.query.filter_by(id=item.lot_id, company_id=company_id).first()
            if not lot:
                continue
            analysis = (MHSAnalysis.query.filter_by(id=item.analysis_id, company_id=company_id).first()
                        if item.analysis_id else None)
            weight = float(item.allocated_input_weight or item.source_weight or 0)
            pairs.append((lot, analysis, weight))
    elif row.lot:
        analysis = (MHSAnalysis.query.filter_by(id=row.analysis_id, company_id=company_id).first()
                    if row.analysis_id else None)
        pairs.append((row.lot, analysis, float(row.actual_input_weight or 0)))

    total = sum(w for _, _, w in pairs if w > 0)
    gen_sum = net_sum = gen_w = net_w = 0.0
    expected_kg = 0.0
    for lot, analysis, weight in pairs:
        if weight <= 0:
            continue
        profile = _mhs_analysis_profile_for_lot(company_id, lot, analysis)
        if profile["general"] > 0:
            gen_sum += profile["general"] * weight; gen_w += weight
        if profile["net"] > 0:
            net_sum += profile["net"] * weight; net_w += weight
        expected_kg += weight * _mhs_stage_expected_outturn(lot, profile, row.process_type) / 100.0
    # Scale source-weight expectation to the physically confirmed production input.
    expected_stage_ot = expected_kg / total * 100 if total else float(row.expected_net_outturn or 0)
    expected_clean = float(row.actual_input_weight or 0) * expected_stage_ot / 100.0
    return {
        "weighted_general": gen_sum / gen_w if gen_w else None,
        "weighted_net": net_sum / net_w if net_w else None,
        "stage_outturn": expected_stage_ot,
        "expected_clean": expected_clean,
        "basis": "General Outturn (hulling)" if row.process_type == "Hulling Only" else "Net / post-hulling expectation",
    }

def _mhs_read_production_outputs(form):
    fields = [
        "hulled_output", "aa_weight", "ab_weight", "cpb_weight", "wugar_weight",
        "drugar_clean_weight", "gravity_clean_weight", "color_sorted_weight",
        "blacks", "triage", "broken", "pods", "dust", "stones", "rabble", "foreign_matter", "other_byproducts",
    ]
    values = {}
    for key in fields:
        raw = (form.get(key) or "").strip()
        try:
            value = float(raw) if raw else 0.0
        except ValueError:
            raise ValueError("All production weights must be valid numbers.")
        if value < 0:
            raise ValueError("Production weights cannot be negative.")
        values[key] = value
    return values


def _mhs_calculate_production(row, values):
    process_type = row.process_type
    if row.source_coffee_type == "DRUGAR FAQ":
        if process_type == "Hulling Only":
            clean = values["hulled_output"]
        elif process_type == "Gravity Table Only":
            clean = values["gravity_clean_weight"]
        elif process_type == "Color Sorting Only":
            clean = values["color_sorted_weight"]
        else:
            clean = values["drugar_clean_weight"]
    else:
        if process_type == "Hulling Only":
            clean = values["hulled_output"]
        elif process_type == "Grading Only":
            clean = values["aa_weight"] + values["ab_weight"] + values["cpb_weight"] + values["wugar_weight"]
        elif process_type == "Gravity Table Only":
            clean = values["gravity_clean_weight"]
        elif process_type == "Color Sorting Only":
            clean = values["color_sorted_weight"]
        else:
            clean = values["aa_weight"] + values["ab_weight"] + values["cpb_weight"] + values["wugar_weight"]

    if clean <= 0:
        raise ValueError("Enter the actual clean/grade output before completing production.")

    byproducts = (
        values["blacks"] + values["triage"] + values["broken"] + values["pods"] +
        values["dust"] + values["stones"] + values["rabble"] +
        values["foreign_matter"] + values["other_byproducts"]
    )
    total_accounted = clean + byproducts
    loss = float(row.actual_input_weight or 0) - total_accounted
    if loss < -0.01:
        raise ValueError(
            f"Outputs exceed production input by {abs(loss):,.2f} kg. Check the weights."
        )
    loss = max(0, loss)
    outturn = (clean / row.actual_input_weight * 100) if row.actual_input_weight else 0
    mass_balance = (total_accounted + loss) / row.actual_input_weight * 100 if row.actual_input_weight else 0
    return clean, byproducts, loss, outturn, mass_balance


def _mhs_apply_completed_production_to_lot(row, lot):
    lot.current_weight = float(row.total_clean_output or 0)
    if row.source_coffee_type == "DRUGAR FAQ":
        lot.coffee_type = "DRUGAR FAQ"
        lot.coffee_state = "Processed DRUGAR"
    elif row.process_type == "Hulling Only":
        lot.coffee_type = "FAQ"
        lot.coffee_state = "FAQ / Awaiting Further Processing"
    elif row.process_type == "Grading Only":
        lot.coffee_type = "Processed Coffee"
        lot.coffee_state = "Graded / Awaiting Further Processing"
    elif row.process_type == "Gravity Table Only":
        lot.coffee_type = "Processed Coffee"
        lot.coffee_state = "Gravity Tabled / Awaiting Color Sorting"
    elif row.process_type == "Color Sorting Only":
        lot.coffee_type = "Processed Coffee"
        lot.coffee_state = "Color Sorted / Final"
    else:
        lot.coffee_type = "Processed Coffee"
        lot.coffee_state = "Fully Processed"
    lot.readiness = "Produced / Awaiting Inventory"


@app.route("/mhs/production", methods=["GET", "POST"])
@login_required
def mhs_production():
    company = _require_mhs()
    if request.method == "POST":
        if not _mhs_can_produce():
            abort(403)

        raw_lot_ids = request.form.getlist("lot_ids")
        if not raw_lot_ids and request.form.get("lot_id"):
            raw_lot_ids = [request.form.get("lot_id")]
        try:
            lot_ids = []
            for raw in raw_lot_ids:
                value = int(raw)
                if value not in lot_ids:
                    lot_ids.append(value)
            production_date = datetime.strptime(request.form.get("production_date"), "%Y-%m-%d").date()
            actual_input = float(request.form.get("actual_input_weight") or 0)
        except (TypeError, ValueError):
            flash("Select one or more lots and enter a valid production date and reweighed input.")
            return redirect(url_for("mhs_production"))

        if not lot_ids:
            flash("Select at least one analysed lot for production.")
            return redirect(url_for("mhs_production"))
        if actual_input <= 0:
            flash("The confirmed production input must be above zero.")
            return redirect(url_for("mhs_production"))

        process_type = (request.form.get("process_type") or "").strip()
        if process_type not in MHS_PROCESS_TYPES:
            flash("Select a valid production process.")
            return redirect(url_for("mhs_production"))

        source_lots = []
        source_pairs = []
        for lot_id in lot_ids:
            lot = MHSLot.query.filter_by(id=lot_id, company_id=company.id, status="Active").first()
            if not lot:
                flash("One of the selected lots is no longer available.")
                return redirect(url_for("mhs_production"))
            if lot.readiness in {"Needs Drying", "Drying", "In Production", "Consumed in Production"}:
                flash(f"{lot.lot_no} is not ready for production.")
                return redirect(url_for("mhs_production"))
            analysis = _mhs_latest_analysis(company.id, lot.id)
            intermediate_states = {"Hulled / Awaiting Grading", "FAQ / Awaiting Further Processing", "Post-Hulling / Combined for Further Processing", "Graded / Awaiting Further Processing", "Gravity Tabled / Awaiting Color Sorting"}
            if not analysis and lot.coffee_state not in intermediate_states:
                flash(f"{lot.lot_no} must have an analysis before first production. Intermediate hulled/graded coffee can continue using its latest physical weight.")
                return redirect(url_for("mhs_production"))
            if lot.coffee_state in {"Fully Processed", "Color Sorted / Final"}:
                flash(f"{lot.lot_no} is final clean coffee and cannot be sent for normal processing again.")
                return redirect(url_for("mhs_production"))
            if _mhs_lot_in_open_production(company.id, lot.id):
                flash(f"{lot.lot_no} already belongs to an open production record.")
                return redirect(url_for("mhs_production"))
            available_weight = float(lot.current_weight or 0)
            production_mode = (request.form.get("production_mode") or "full").strip().lower()
            raw_selected = request.form.get(f"lot_quantity_{lot.id}")
            try:
                # Full Lot is authoritative: use the complete currently available balance.
                # Partial Production uses the operator-entered quantity for each source lot.
                selected_weight = available_weight if production_mode != "partial" else (float(raw_selected) if raw_selected not in (None, "") else available_weight)
            except (TypeError, ValueError):
                flash(f"Enter a valid quantity to process for {lot.lot_no}.")
                return redirect(url_for("mhs_production"))
            if selected_weight <= 0 or selected_weight > available_weight + 0.000001:
                flash(f"Quantity to process for {lot.lot_no} must be above zero and cannot exceed {available_weight:,.2f} kg available.")
                return redirect(url_for("mhs_production"))
            source_lots.append(lot)
            source_pairs.append((lot, analysis, selected_weight))

        if any(float(lot.current_weight or 0) <= 0 for lot in source_lots):
            flash("Every selected lot must have an available weight above zero.")
            return redirect(url_for("mhs_production"))

        # Version 8.8 compatibility rule: parchment is isolated from all post-hulling states.
        # Parchment lots may be combined with parchment lots. Any non-parchment states may
        # be combined together for a suitable downstream process.
        parchment_types = {"Parchment Cherries", "Wet Parchment", "Dry Parchment"}
        has_parchment = any(lot.coffee_type in parchment_types for lot in source_lots)
        has_non_parchment = any(lot.coffee_type not in parchment_types for lot in source_lots)
        if has_parchment and has_non_parchment:
            flash("Parchment cannot be processed together with FAQ or any other post-hulling coffee state.")
            return redirect(url_for("mhs_production"))
        if has_non_parchment and process_type == "Hulling Only":
            flash("Hulling Only is for parchment. FAQ and other post-hulling coffee must use a downstream process.")
            return redirect(url_for("mhs_production"))

        # Expected intake is the amount deliberately selected from storage, not the
        # whole available lot. The factory reweigh is compared against this selected amount.
        expected = sum(float(weight or 0) for _, _, weight in source_pairs)
        difference = actual_input - expected
        diff_pct = (difference / expected * 100) if expected else 0
        reason = (request.form.get("difference_reason") or "").strip() or None
        if abs(diff_pct) >= 1 and not reason:
            flash("The reweighed input differs from the combined system weight by 1% or more. Enter the reason for the difference.")
            return redirect(url_for("mhs_production"))

        is_partial = any(
            float(selected or 0) < float(lot.current_weight or 0) - 0.000001
            for lot, _, selected in source_pairs
        )
        # Partial single-lot runs use the traceable output-lot path too, so the unused
        # source balance remains intact while production output gets its own lot.
        is_combined = len(source_lots) > 1 or is_partial
        if not is_combined:
            lot = source_lots[0]
            analysis = source_pairs[0][1]
            expectations = _mhs_production_expectations(lot, analysis, actual_input, process_type)
            row = MHSProduction(
                company_id=company.id,
                production_no=_mhs_next_code(MHSProduction, company.id, "production_no", "PRO", 6),
                lot_id=lot.id,
                production_date=production_date,
                process_type=process_type,
                expected_input_weight=expected,
                actual_input_weight=actual_input,
                source_lot_weight=expected,
                source_coffee_type=lot.coffee_type or "FAQ",
                source_coffee_state=lot.coffee_state or "FAQ / Awaiting Further Processing",
                source_readiness=lot.readiness or "Ready for Further Processing",
                input_difference=difference,
                input_difference_percent=diff_pct,
                difference_reason=reason,
                analysis_id=analysis.id if analysis else None,
                destination_station=(request.form.get("destination_station") or "").strip() or None,
                destination_warehouse=(request.form.get("destination_warehouse") or "").strip() or None,
                operator=(request.form.get("operator") or "").strip() or None,
                notes=(request.form.get("notes") or "").strip() or None,
                status="Open",
                created_by=session.get("user_id"),
                **expectations,
            )
            db.session.add(row)
            lot.readiness = "In Production"
            try:
                db.session.commit()
            except Exception as exc:
                db.session.rollback()
                app.logger.exception("MHS single-lot production failed while committing")
                detail = str(getattr(exc, "orig", exc)).replace("\n", " ")[:500]
                flash(f"Production could not be opened. Stage: single-lot commit. {type(exc).__name__}: {detail}")
                return redirect(url_for("mhs_production"))
            log_action("CREATE", "MHS Production", row.id, f"{row.production_no} / {lot.lot_no}")
            flash(f"{row.production_no} opened with confirmed factory input of {actual_input:,.2f} kg.")
            return redirect(url_for("mhs_production_finish", id=row.id))

        # Multiple source lots become one traceable combined production lot.
        # Parchment remains parchment; mixed post-hulling inputs are normalised to FAQ/
        # post-hulling for the production record while every original source state is
        # retained in MHSProductionLot for traceability.
        parchment_types = {"Parchment Cherries", "Wet Parchment", "Dry Parchment"}
        if all(lot.coffee_type in parchment_types for lot in source_lots):
            common_type = source_lots[0].coffee_type
            common_state = "Parchment / Combined for Hulling"
        else:
            common_type = "FAQ"
            common_state = "Post-Hulling / Combined for Further Processing"
        total_source_weight = expected
        selected_by_lot = {lot.id: float(weight or 0) for lot, _, weight in source_pairs}
        weighted_moisture_weight = sum(
            selected_by_lot.get(lot.id, 0.0)
            for lot in source_lots if lot.current_moisture is not None
        )
        combined_moisture = None
        if weighted_moisture_weight:
            combined_moisture = sum(
                selected_by_lot.get(lot.id, 0.0) * float(lot.current_moisture or 0)
                for lot in source_lots if lot.current_moisture is not None
            ) / weighted_moisture_weight

        source_names = " + ".join(lot.lot_no for lot in source_lots)
        combined_lot = MHSLot(
            company_id=company.id,
            lot_no=_mhs_next_code(MHSLot, company.id, "lot_no", "MHS", 4),
            coffee_type=common_type,
            coffee_state=common_state,
            current_weight=actual_input,
            current_moisture=combined_moisture,
            source_location=f"Combined production: {source_names}"[:160],
            readiness="In Production",
            status="Active",
        )
        db.session.add(combined_lot)
        try:
            db.session.flush()
        except Exception as exc:
            db.session.rollback()
            app.logger.exception("MHS production failed at combined output lot creation")
            detail = str(getattr(exc, "orig", exc)).replace("\n", " ")[:500]
            flash(f"Production could not be opened. Stage: combined output lot. {type(exc).__name__}: {detail}")
            return redirect(url_for("mhs_production"))

        expectations, allocations = _mhs_combined_expectations(source_pairs, actual_input, process_type)
        row = MHSProduction(
            company_id=company.id,
            production_no=_mhs_next_code(MHSProduction, company.id, "production_no", "PRO", 6),
            lot_id=combined_lot.id,
            production_date=production_date,
            process_type=process_type,
            expected_input_weight=expected,
            actual_input_weight=actual_input,
            source_lot_weight=expected,
            source_coffee_type=common_type,
            source_coffee_state=common_state,
            source_readiness="Combined Production",
            input_difference=difference,
            input_difference_percent=diff_pct,
            difference_reason=reason,
            analysis_id=None,
            destination_station=(request.form.get("destination_station") or "").strip() or None,
            destination_warehouse=(request.form.get("destination_warehouse") or "").strip() or None,
            operator=(request.form.get("operator") or "").strip() or None,
            notes=(request.form.get("notes") or "").strip() or None,
            status="Open",
            created_by=session.get("user_id"),
            **expectations,
        )
        db.session.add(row)
        try:
            db.session.flush()
        except Exception as exc:
            db.session.rollback()
            app.logger.exception("MHS production failed at production header creation")
            detail = str(getattr(exc, "orig", exc)).replace("\n", " ")[:500]
            flash(f"Production could not be opened. Stage: production header. {type(exc).__name__}: {detail}")
            return redirect(url_for("mhs_production"))

        allocation_map = dict(allocations)
        for lot, analysis, selected_weight in source_pairs:
            original_available = float(lot.current_weight or 0)
            db.session.add(MHSProductionLot(
                company_id=company.id,
                production_id=row.id,
                lot_id=lot.id,
                analysis_id=analysis.id if analysis else None,
                source_weight=original_available,
                selected_weight=float(selected_weight or 0),
                allocated_input_weight=float(allocation_map.get(lot.id, 0)),
                source_moisture=lot.current_moisture,
                source_coffee_type=lot.coffee_type,
                source_coffee_state=lot.coffee_state,
                source_readiness=lot.readiness,
            ))
            lot.current_weight = max(0.0, original_available - float(selected_weight or 0))
            lot.readiness = "In Production"

        try:
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            app.logger.exception("MHS production failed while linking source lots / committing")
            detail = str(getattr(exc, "orig", exc)).replace("\n", " ")[:500]
            flash(f"Production could not be opened. Stage: source-lot links/commit. {type(exc).__name__}: {detail}")
            return redirect(url_for("mhs_production"))
        log_action("CREATE", "MHS Combined Production", row.id, f"{row.production_no} / {source_names} -> {combined_lot.lot_no}")
        flash(
            f"{row.production_no} opened from {len(source_lots)} lots. "
            f"Selected for production: {expected:,.2f} kg; factory input: {actual_input:,.2f} kg; output lot: {combined_lot.lot_no}."
        )
        return redirect(url_for("mhs_production_finish", id=row.id))

    rows = MHSProduction.query.filter_by(company_id=company.id).order_by(MHSProduction.id.desc()).all()
    for production_row in rows:
        production_row.source_lots_display = _mhs_production_source_label(company.id, production_row)
        production_row.source_count = len(_mhs_production_source_items(company.id, production_row.id)) or 1

    lots = []
    for lot in MHSLot.query.filter_by(company_id=company.id, status="Active").order_by(MHSLot.lot_no).all():
        if (
            (_mhs_latest_analysis(company.id, lot.id) or lot.coffee_state in {"Hulled / Awaiting Grading", "FAQ / Awaiting Further Processing", "Post-Hulling / Combined for Further Processing", "Graded / Awaiting Further Processing", "Gravity Tabled / Awaiting Color Sorting"})
            and lot.coffee_state not in {"Fully Processed", "Color Sorted / Final"}
            and lot.readiness not in {"Needs Drying", "Drying", "In Production", "Consumed in Production"}
            and not _mhs_lot_in_open_production(company.id, lot.id)
        ):
            lots.append(lot)
    return render_template(
        "mhs_production.html",
        rows=rows,
        lots=lots,
        process_types=MHS_PROCESS_TYPES,
        today=datetime.utcnow().date().isoformat(),
    )


@app.route("/mhs/production/<int:id>/edit", methods=["GET", "POST"])
@login_required
def mhs_production_edit(id):
    company = _require_mhs()
    if not _mhs_can_produce():
        abort(403)
    row = MHSProduction.query.filter_by(id=id, company_id=company.id).first_or_404()
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first_or_404()
    source_items = _mhs_production_source_items(company.id, row.id)
    is_combined = bool(source_items)

    if request.method == "POST":
        if row.status == "Completed":
            # Put the output lot back into its pre-completion production state before recalculating.
            if is_combined:
                lot.current_weight = float(row.actual_input_weight or 0)
                lot.coffee_type = row.source_coffee_type
                lot.coffee_state = row.source_coffee_state
                lot.readiness = "In Production"
            else:
                lot.current_weight = row.source_lot_weight
                lot.coffee_type = row.source_coffee_type
                lot.coffee_state = row.source_coffee_state
                lot.readiness = row.source_readiness

        try:
            actual_input = float(request.form.get("actual_input_weight") or 0)
            production_date = datetime.strptime(request.form.get("production_date"), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            flash("Check the production date and input weight.")
            return redirect(url_for("mhs_production_edit", id=id))
        if actual_input <= 0:
            flash("Production input must be above zero.")
            return redirect(url_for("mhs_production_edit", id=id))

        process_type = (request.form.get("process_type") or "").strip()
        if process_type not in MHS_PROCESS_TYPES:
            flash("Select a valid process type.")
            return redirect(url_for("mhs_production_edit", id=id))

        difference = actual_input - float(row.expected_input_weight or 0)
        diff_pct = difference / row.expected_input_weight * 100 if row.expected_input_weight else 0
        reason = (request.form.get("difference_reason") or "").strip() or None
        if abs(diff_pct) >= 1 and not reason:
            flash("A 1% or greater input difference requires a reason.")
            return redirect(url_for("mhs_production_edit", id=id))

        row.production_date = production_date
        row.process_type = process_type
        row.actual_input_weight = actual_input
        row.input_difference = difference
        row.input_difference_percent = diff_pct
        row.difference_reason = reason
        row.destination_station = (request.form.get("destination_station") or "").strip() or None
        row.destination_warehouse = (request.form.get("destination_warehouse") or "").strip() or None
        row.operator = (request.form.get("operator") or "").strip() or None
        row.notes = (request.form.get("notes") or "").strip() or None

        if is_combined:
            expectations = _mhs_recalculate_combined_expectations(
                company.id, row, actual_input, process_type
            )
        else:
            analysis = row.analysis or _mhs_latest_analysis(company.id, lot.id)
            expectations = _mhs_production_expectations(lot, analysis, actual_input, process_type)
        for key, value in expectations.items():
            setattr(row, key, value)

        if row.status == "Completed":
            try:
                values = _mhs_read_production_outputs(request.form)
                clean, byproducts, loss, outturn, mass_balance = _mhs_calculate_production(row, values)
            except ValueError as exc:
                flash(str(exc))
                return redirect(url_for("mhs_production_edit", id=id))
            for key, value in values.items():
                setattr(row, key, value)
            row.total_clean_output = clean
            row.total_byproducts = byproducts
            row.processing_loss = loss
            row.actual_outturn = outturn
            row.mass_balance_percent = mass_balance
            _mhs_apply_completed_production_to_lot(row, lot)
            if is_combined:
                _mhs_mark_combined_sources_consumed(company.id, row)
            try:
                _mhs_sync_production_inventory(company, row, lot)
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc))
                return redirect(url_for("mhs_production_edit", id=id))
        else:
            lot.current_weight = actual_input if is_combined else lot.current_weight
            lot.readiness = "In Production"

        db.session.commit()
        log_action("EDIT", "MHS Production", row.id, row.production_no)
        flash("Production record updated.")
        return redirect(url_for("mhs_production"))

    return render_template(
        "mhs_production_edit.html",
        row=row,
        lot=lot,
        source_items=source_items,
        is_combined=is_combined,
        process_types=MHS_PROCESS_TYPES,
    )


@app.route("/mhs/production/<int:id>/finish", methods=["GET", "POST"])
@login_required
def mhs_production_finish(id):
    company = _require_mhs()
    if not _mhs_can_produce():
        abort(403)
    row = MHSProduction.query.filter_by(id=id, company_id=company.id).first_or_404()
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first_or_404()
    source_items = _mhs_production_source_items(company.id, row.id)
    is_combined = bool(source_items)

    if row.status == "Completed":
        flash("This production record is already completed. Use Edit to correct it.")
        return redirect(url_for("mhs_production"))

    if request.method == "POST":
        try:
            values = _mhs_read_production_outputs(request.form)
            clean, byproducts, loss, outturn, mass_balance = _mhs_calculate_production(row, values)
        except ValueError as exc:
            flash(str(exc))
            return redirect(url_for("mhs_production_finish", id=id))

        for key, value in values.items():
            setattr(row, key, value)
        row.total_clean_output = clean
        row.total_byproducts = byproducts
        row.processing_loss = loss
        row.actual_outturn = outturn
        row.mass_balance_percent = mass_balance
        row.destination_station = (request.form.get("destination_station") or row.destination_station or "").strip() or None
        row.destination_warehouse = (request.form.get("destination_warehouse") or row.destination_warehouse or "").strip() or None
        row.notes = (request.form.get("notes") or row.notes or "").strip() or None
        row.status = "Completed"

        _mhs_apply_completed_production_to_lot(row, lot)
        if is_combined:
            _mhs_mark_combined_sources_consumed(company.id, row)
        _mhs_consume_prior_inventory_for_production(company.id, row, lot, source_items)
        _mhs_sync_production_inventory(company, row, lot)
        if row.process_type == "Full Production":
            dispositions = {
                "Blacks": (request.form.get("blacks_disposition") or "Inventory").strip(),
                "Triage": (request.form.get("triage_disposition") or "Inventory").strip(),
            }
            for product, disposition in dispositions.items():
                stock = MHSInventoryStock.query.filter_by(company_id=company.id, production_id=row.id, product=product).first()
                if stock and stock.current_weight > 0:
                    stock.status = "Repass Queue" if disposition == "Repass" else "Active"
        db.session.commit()

        source_label = _mhs_production_source_label(company.id, row)
        log_action("FINISH", "MHS Production", row.id, f"{row.production_no} / {source_label}")
        flash(f"{row.production_no} completed. Clean output: {clean:,.2f} kg; processing loss: {loss:,.2f} kg.")
        return redirect(url_for("mhs_production"))

    return render_template(
        "mhs_production_finish.html",
        row=row,
        lot=lot,
        source_items=source_items,
        is_combined=is_combined,
    )


@app.route("/mhs/production/<int:id>/delete", methods=["POST"])
@login_required
def mhs_production_delete(id):
    company = _require_mhs()
    _mhs_admin()
    row = MHSProduction.query.filter_by(id=id, company_id=company.id).first_or_404()
    lot = MHSLot.query.filter_by(id=row.lot_id, company_id=company.id).first()
    source_items = _mhs_production_source_items(company.id, row.id)
    is_combined = bool(source_items)
    production_no = row.production_no

    if _mhs_production_inventory_has_movement(company.id, row.id):
        flash("This production already has inventory movements and cannot be deleted. Correct or reverse the movement first.")
        return redirect(url_for("mhs_production"))

    for stock in MHSInventoryStock.query.filter_by(company_id=company.id, production_id=row.id).all():
        if MHSInventoryAdjustment.query.filter_by(company_id=company.id, stock_id=stock.id, status="Active").first():
            flash("This production stock has inventory adjustments and cannot be deleted until they are corrected.")
            return redirect(url_for("mhs_production"))

    _mhs_restore_prior_inventory_after_deleted_production(company.id, row, source_items)
    for stock in MHSInventoryStock.query.filter_by(company_id=company.id, production_id=row.id).all():
        db.session.delete(stock)

    if is_combined:
        source_names = [item.lot.lot_no for item in source_items if item.lot]
        _mhs_restore_combined_source_lots(company.id, row)
        for item in source_items:
            db.session.delete(item)
        # Keep the generated output lot only as a cancelled traceability shell.
        if lot:
            lot.current_weight = 0
            lot.readiness = "Cancelled Combined Production"
            lot.status = "Cancelled"
        restore_message = f"{len(source_names)} source lots restored"
    else:
        if lot:
            lot.current_weight = row.source_lot_weight
            lot.coffee_type = row.source_coffee_type
            lot.coffee_state = row.source_coffee_state
            lot.readiness = row.source_readiness
        restore_message = "the source lot restored"

    db.session.delete(row)
    db.session.commit()
    log_action("DELETE", "MHS Production", id, production_no)
    flash(f"{production_no} deleted and {restore_message}.")
    return redirect(url_for("mhs_production"))


@app.route("/mhs/production/<int:id>/report")
@login_required
def mhs_production_report(id):
    company = _require_mhs()
    row = MHSProduction.query.filter_by(id=id, company_id=company.id).first_or_404()
    source_items = _mhs_production_source_items(company.id, row.id)
    analysis_summary = _mhs_production_analysis_summary(company.id, row, source_items)
    return render_template(
        "mhs_production_report.html",
        row=row,
        company=company,
        source_items=source_items,
        is_combined=bool(source_items),
        analysis_summary=analysis_summary,
    )




@app.route("/mhs/repass", methods=["GET", "POST"])
@login_required
def mhs_repass():
    company = _require_mhs()
    if not _mhs_can_produce():
        abort(403)
    eligible = MHSInventoryStock.query.filter(
        MHSInventoryStock.company_id == company.id,
        MHSInventoryStock.product.in_(["Blacks", "Triage"]),
        MHSInventoryStock.current_weight > 0,
        MHSInventoryStock.status.in_(["Active", "Repass Queue"]),
    ).order_by(MHSInventoryStock.product, MHSInventoryStock.stock_no).all()
    if request.method == "POST":
        try:
            ids = list(dict.fromkeys(int(x) for x in request.form.getlist("stock_ids")))
            actual_input = float(request.form.get("actual_input_weight") or 0)
            recovered = float(request.form.get("repassed_weight") or 0)
            blacks = float(request.form.get("blacks") or 0)
            triage = float(request.form.get("triage") or 0)
        except (TypeError, ValueError):
            flash("Select reject stock and enter valid repass weights.")
            return redirect(url_for("mhs_repass"))
        stocks = [x for x in eligible if x.id in ids]
        if not stocks or len(stocks) != len(ids):
            flash("Select one or more available Blacks/Triage stocks.")
            return redirect(url_for("mhs_repass"))
        available = sum(float(x.current_weight or 0) for x in stocks)
        if actual_input <= 0 or actual_input > available + 0.01:
            flash(f"Actual repass input must be above zero and cannot exceed the selected {available:,.2f} kg.")
            return redirect(url_for("mhs_repass"))
        if min(recovered, blacks, triage) < 0 or recovered <= 0:
            flash("Enter the recovered Repassed Coffee weight; reject weights cannot be negative.")
            return redirect(url_for("mhs_repass"))
        if recovered + blacks + triage > actual_input + 0.01:
            flash("Repassed coffee plus remaining rejects cannot exceed the actual repass input.")
            return redirect(url_for("mhs_repass"))
        station = (request.form.get("station") or stocks[0].station or "Unassigned").strip()
        warehouse = (request.form.get("warehouse") or stocks[0].warehouse or "Unassigned").strip()
        repass_lot = MHSLot(
            company_id=company.id, lot_no=_mhs_next_code(MHSLot, company.id, "lot_no", "MHS", 4),
            coffee_type="Processed Coffee", coffee_state="Repassed / Final", current_weight=recovered + blacks + triage,
            source_location="Repass: " + " + ".join(x.stock_no for x in stocks), readiness="Final / In Inventory", status="Active"
        )
        db.session.add(repass_lot); db.session.flush()
        # Consume selected reject stock proportionally to the actual input. Any unprocessed balance remains in reject inventory.
        remaining_to_consume = actual_input
        for stock in stocks:
            take = min(float(stock.current_weight or 0), remaining_to_consume)
            stock.current_weight = float(stock.current_weight or 0) - take
            remaining_to_consume -= take
            stock.status = "Active" if stock.current_weight > 0.001 else "Consumed in Repass"
            if remaining_to_consume <= 0.001: break
        outputs = [("Repassed Coffee", recovered), ("Blacks", blacks), ("Triage", triage)]
        for product, weight in outputs:
            if weight <= 0: continue
            db.session.add(MHSInventoryStock(
                company_id=company.id, stock_no=_mhs_next_code(MHSInventoryStock, company.id, "stock_no", "MHS-STK", 5),
                lot_id=repass_lot.id, production_id=None, product=product, current_weight=weight,
                station=station, warehouse=warehouse, status="Active"
            ))
        db.session.commit()
        log_action("CREATE", "MHS Repass", repass_lot.id, f"{repass_lot.lot_no} / {actual_input:,.2f} kg -> {recovered:,.2f} kg repassed")
        flash(f"Repass completed. {recovered:,.2f} kg is now Repassed Coffee; remaining Blacks/Triage were returned to reject inventory.")
        return redirect(url_for("mhs_repass"))
    return render_template("mhs_repass.html", stocks=eligible, today=datetime.utcnow().date().isoformat())


# ---------------------------------------------------------------------------
# Mothers Harvest Suppliers - Version 8.4 Inventory & Movement
# ---------------------------------------------------------------------------

@app.route("/mhs/inventory")
@login_required
def mhs_inventory():
    company = _require_mhs()
    rows = MHSInventoryStock.query.filter_by(
        company_id=company.id, status="Active"
    ).order_by(MHSInventoryStock.product, MHSInventoryStock.stock_no).all()
    movements = MHSInventoryMovement.query.filter_by(
        company_id=company.id, status="Active"
    ).order_by(MHSInventoryMovement.id.desc()).limit(100).all()
    adjustments = MHSInventoryAdjustment.query.filter_by(
        company_id=company.id, status="Active"
    ).order_by(MHSInventoryAdjustment.id.desc()).limit(50).all()

    total_weight = sum(float(r.current_weight or 0) for r in rows)
    by_product = {}
    by_location = {}
    for row in rows:
        if float(row.current_weight or 0) <= 0:
            continue
        by_product[row.product] = by_product.get(row.product, 0) + float(row.current_weight or 0)
        loc = _mhs_inventory_location_label(row)
        by_location[loc] = by_location.get(loc, 0) + float(row.current_weight or 0)

    return render_template(
        "mhs_inventory.html",
        rows=rows,
        movements=movements,
        adjustments=adjustments,
        total_weight=total_weight,
        by_product=sorted(by_product.items(), key=lambda x: x[0]),
        by_location=sorted(by_location.items(), key=lambda x: x[0]),
        today=datetime.utcnow().date().isoformat(),
    )


@app.route("/mhs/inventory/<int:stock_id>/move", methods=["GET", "POST"])
@login_required
def mhs_inventory_move(stock_id):
    company = _require_mhs()
    if not _mhs_can_store():
        abort(403)

    stock = MHSInventoryStock.query.filter_by(
        id=stock_id, company_id=company.id, status="Active"
    ).first_or_404()

    if float(stock.current_weight or 0) <= 0:
        flash("This stock has no available weight to move.")
        return redirect(url_for("mhs_inventory"))

    if request.method == "POST":
        try:
            movement_date = datetime.strptime(request.form.get("movement_date"), "%Y-%m-%d").date()
            dispatched = float(request.form.get("dispatched_weight") or 0)
            received = float(request.form.get("received_weight") or 0)
        except (TypeError, ValueError):
            flash("Enter a valid movement date and weights.")
            return redirect(url_for("mhs_inventory_move", stock_id=stock.id))

        full_move = request.form.get("full_stock_move") == "1"
        destination_station = (request.form.get("destination_station") or "").strip()
        destination_warehouse = (request.form.get("destination_warehouse") or "").strip()
        reason = (request.form.get("reason") or "").strip() or None

        system_before = float(stock.current_weight or 0)
        if dispatched <= 0 or received <= 0:
            flash("Dispatched and received weights must both be above zero.")
            return redirect(url_for("mhs_inventory_move", stock_id=stock.id))
        if not destination_station or not destination_warehouse:
            flash("Destination station and warehouse are required.")
            return redirect(url_for("mhs_inventory_move", stock_id=stock.id))
        if not full_move and dispatched > system_before + 0.0001:
            flash("A partial movement cannot dispatch more than the current stock balance.")
            return redirect(url_for("mhs_inventory_move", stock_id=stock.id))

        dispatch_variance = dispatched - system_before if full_move else 0
        dispatch_variance_pct = (dispatch_variance / system_before * 100) if full_move and system_before else 0
        transit_variance = received - dispatched
        transit_variance_pct = (transit_variance / dispatched * 100) if dispatched else 0

        if (abs(dispatch_variance_pct) >= 1 or abs(transit_variance_pct) >= 1) and not reason:
            flash("A weight difference of 1% or more requires a reason.")
            return redirect(url_for("mhs_inventory_move", stock_id=stock.id))

        destination = MHSInventoryStock(
            company_id=company.id,
            stock_no=_mhs_next_code(MHSInventoryStock, company.id, "stock_no", "MHS-STK", 5),
            lot_id=stock.lot_id,
            production_id=stock.production_id,
            product=stock.product,
            current_weight=received,
            moisture=stock.moisture,
            station=destination_station,
            warehouse=destination_warehouse,
            status="Active",
        )
        db.session.add(destination)
        db.session.flush()

        if full_move:
            # A full movement is a physical reconciliation. Whatever the old
            # system balance was, this source stock is now physically gone.
            stock.current_weight = 0
            stock.status = "Moved"
        else:
            stock.current_weight = max(0, system_before - dispatched)
            if stock.current_weight <= 0.0001:
                stock.current_weight = 0
                stock.status = "Moved"

        movement = MHSInventoryMovement(
            company_id=company.id,
            movement_no=_mhs_next_code(MHSInventoryMovement, company.id, "movement_no", "MHS-MOV", 5),
            movement_date=movement_date,
            movement_type="Transfer",
            lot_id=stock.lot_id,
            product=stock.product,
            source_stock_id=stock.id,
            destination_stock_id=destination.id,
            source_station=stock.station,
            source_warehouse=stock.warehouse,
            destination_station=destination_station,
            destination_warehouse=destination_warehouse,
            system_weight_before=system_before,
            dispatched_weight=dispatched,
            received_weight=received,
            dispatch_variance=dispatch_variance,
            dispatch_variance_percent=dispatch_variance_pct,
            weight_variance=transit_variance,
            variance_percent=transit_variance_pct,
            full_stock_move=full_move,
            reason=reason,
            moved_by_name=(request.form.get("moved_by_name") or "").strip() or None,
            created_by=session.get("user_id"),
            status="Active",
        )
        db.session.add(movement)

        # Critical rule: from this point onward, the RECEIVED weight is the
        # authoritative weight at the destination. Refresh the parent lot from
        # the live inventory balances so all future operations use new weights.
        _mhs_refresh_lot_from_inventory(company.id, stock.lot_id)
        db.session.commit()

        log_action(
            "MOVE", "MHS Inventory", movement.id,
            f"{movement.movement_no}: {stock.product} {dispatched:.2f} kg dispatched, {received:.2f} kg received"
        )
        flash(
            f"{movement.movement_no} completed. {received:,.2f} kg is now the official destination stock weight."
        )
        return redirect(url_for("mhs_inventory"))

    return render_template(
        "mhs_inventory_move.html",
        stock=stock,
        today=datetime.utcnow().date().isoformat(),
    )


@app.route("/mhs/inventory/<int:stock_id>/adjust", methods=["GET", "POST"])
@login_required
def mhs_inventory_adjust(stock_id):
    company = _require_mhs()
    _mhs_admin()

    stock = MHSInventoryStock.query.filter_by(
        id=stock_id, company_id=company.id, status="Active"
    ).first_or_404()

    if request.method == "POST":
        try:
            adjustment_date = datetime.strptime(request.form.get("adjustment_date"), "%Y-%m-%d").date()
            new_weight = float(request.form.get("new_weight") or 0)
        except (TypeError, ValueError):
            flash("Enter a valid adjustment date and new physical weight.")
            return redirect(url_for("mhs_inventory_adjust", stock_id=stock.id))

        reason = (request.form.get("reason") or "").strip()
        if new_weight < 0:
            flash("New weight cannot be negative.")
            return redirect(url_for("mhs_inventory_adjust", stock_id=stock.id))
        if not reason:
            flash("A reason is required for every stock adjustment.")
            return redirect(url_for("mhs_inventory_adjust", stock_id=stock.id))

        old_weight = float(stock.current_weight or 0)
        adjustment = MHSInventoryAdjustment(
            company_id=company.id,
            adjustment_no=_mhs_next_code(MHSInventoryAdjustment, company.id, "adjustment_no", "MHS-ADJ", 5),
            adjustment_date=adjustment_date,
            stock_id=stock.id,
            old_weight=old_weight,
            new_weight=new_weight,
            difference=new_weight - old_weight,
            reason=reason,
            adjusted_by_name=(request.form.get("adjusted_by_name") or "").strip() or None,
            created_by=session.get("user_id"),
            status="Active",
        )
        db.session.add(adjustment)

        # Physical reweigh becomes the new authoritative balance immediately.
        stock.current_weight = new_weight
        if new_weight <= 0:
            stock.status = "Adjusted Out"
        _mhs_refresh_lot_from_inventory(company.id, stock.lot_id)
        db.session.commit()

        log_action("ADJUST", "MHS Inventory", adjustment.id, f"{adjustment.adjustment_no}: {old_weight:.2f} -> {new_weight:.2f} kg")
        flash(f"Stock adjusted. {new_weight:,.2f} kg is now the official weight going forward.")
        return redirect(url_for("mhs_inventory"))

    return render_template(
        "mhs_inventory_adjust.html",
        stock=stock,
        today=datetime.utcnow().date().isoformat(),
    )



@app.route("/mhs/inventory/adjustment/<int:id>/reverse", methods=["POST"])
@login_required
def mhs_inventory_adjustment_reverse(id):
    company = _require_mhs()
    _mhs_admin()

    row = MHSInventoryAdjustment.query.filter_by(
        id=id, company_id=company.id, status="Active"
    ).first_or_404()
    stock = row.stock
    if not stock:
        abort(404)

    later_move = MHSInventoryMovement.query.filter(
        MHSInventoryMovement.company_id == company.id,
        MHSInventoryMovement.status == "Active",
        MHSInventoryMovement.created_at > row.created_at,
        (
            (MHSInventoryMovement.source_stock_id == stock.id)
            | (MHSInventoryMovement.destination_stock_id == stock.id)
        ),
    ).first()
    later_adjustment = MHSInventoryAdjustment.query.filter(
        MHSInventoryAdjustment.company_id == company.id,
        MHSInventoryAdjustment.stock_id == stock.id,
        MHSInventoryAdjustment.status == "Active",
        MHSInventoryAdjustment.id != row.id,
        MHSInventoryAdjustment.created_at > row.created_at,
    ).first()
    if later_move or later_adjustment:
        flash("This adjustment has downstream stock activity and cannot be reversed.")
        return redirect(url_for("mhs_inventory"))

    stock.current_weight = float(row.old_weight or 0)
    stock.status = "Active" if stock.current_weight > 0 else "Adjusted Out"
    row.status = "Reversed"
    _mhs_refresh_lot_from_inventory(company.id, stock.lot_id)
    db.session.commit()

    log_action("REVERSE", "MHS Inventory Adjustment", row.id, row.adjustment_no)
    flash(f"{row.adjustment_no} reversed. {stock.current_weight:,.2f} kg is restored as the official stock weight.")
    return redirect(url_for("mhs_inventory"))


@app.route("/mhs/inventory/movement/<int:id>/report")
@login_required
def mhs_inventory_movement_report(id):
    company = _require_mhs()
    row = MHSInventoryMovement.query.filter_by(
        id=id, company_id=company.id, status="Active"
    ).first_or_404()
    return render_template("mhs_inventory_movement_report.html", row=row, company=company)


@app.route("/mhs/inventory/movement/<int:id>/delete", methods=["POST"])
@login_required
def mhs_inventory_movement_delete(id):
    company = _require_mhs()
    _mhs_admin()

    row = MHSInventoryMovement.query.filter_by(
        id=id, company_id=company.id, status="Active"
    ).first_or_404()
    source = row.source_stock
    destination = row.destination_stock

    # A movement can be safely reversed only if neither the source remainder
    # nor the destination stock has subsequent movement/adjustment activity.
    involved_ids = [s.id for s in [source, destination] if s]
    downstream = None
    adjustment = None
    if involved_ids:
        downstream = MHSInventoryMovement.query.filter(
            MHSInventoryMovement.company_id == company.id,
            MHSInventoryMovement.status == "Active",
            MHSInventoryMovement.id != row.id,
            (
                MHSInventoryMovement.source_stock_id.in_(involved_ids)
                | MHSInventoryMovement.destination_stock_id.in_(involved_ids)
            ),
        ).first()
        adjustment = MHSInventoryAdjustment.query.filter(
            MHSInventoryAdjustment.company_id == company.id,
            MHSInventoryAdjustment.stock_id.in_(involved_ids),
            MHSInventoryAdjustment.status == "Active",
        ).first()
    if downstream or adjustment:
        flash("This movement has downstream stock activity and cannot be reversed.")
        return redirect(url_for("mhs_inventory"))

    if source:
        if row.full_stock_move:
            source.current_weight = float(row.system_weight_before or 0)
        else:
            source.current_weight = float(source.current_weight or 0) + float(row.dispatched_weight or 0)
        source.status = "Active"

    if destination:
        db.session.delete(destination)

    lot_id = row.lot_id
    movement_no = row.movement_no
    db.session.delete(row)
    db.session.flush()
    _mhs_refresh_lot_from_inventory(company.id, lot_id)
    db.session.commit()

    log_action("DELETE", "MHS Inventory Movement", id, movement_no)
    flash(f"{movement_no} reversed and stock balances restored.")
    return redirect(url_for("mhs_inventory"))



# ---------------------------------------------------------------------------
# Mothers Harvest Suppliers - Version 8.3.1 Company User Administration
# ---------------------------------------------------------------------------

MHS_USER_ROLES = [
    "Admin",
    "Manager",
    "Receiving Clerk",
    "Quality / Analysis",
    "Production Supervisor",
    "Storekeeper",
    "Viewer",
]


def _mhs_user_has_history(user_id):
    return bool(
        AuditLog.query.filter_by(user_id=user_id).first()
        or MHSPurchase.query.filter_by(created_by=user_id).first()
        or MHSDrying.query.filter_by(created_by=user_id).first()
        or MHSAnalysis.query.filter_by(created_by=user_id).first()
        or MHSProduction.query.filter_by(created_by=user_id).first()
    )


@app.route("/mhs/users", methods=["GET", "POST"])
@login_required
def mhs_users():
    company = _require_mhs()
    _mhs_admin()

    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        username = (request.form.get("username") or "").strip()
        password = (request.form.get("password") or "").strip()
        role = (request.form.get("role") or "").strip()

        if not full_name or not username or not password:
            flash("Full name, username and password are required.")
            return redirect(url_for("mhs_users"))
        if role not in MHS_USER_ROLES:
            flash("Select a valid company role.")
            return redirect(url_for("mhs_users"))
        if User.query.filter(func.lower(User.username) == username.lower()).first():
            flash("That username is already in use.")
            return redirect(url_for("mhs_users"))

        # Global role stays Viewer; company membership controls actual MHS access.
        # This prevents a Mothers Harvest-only login from gaining legacy Stancoff rights.
        user = User(
            full_name=full_name,
            username=username,
            password_hash=generate_password_hash(password),
            role="Viewer",
            status="Active",
        )
        db.session.add(user)
        db.session.flush()

        db.session.add(CompanyUser(
            company_id=company.id,
            user_id=user.id,
            role=role,
            status="Active",
        ))
        db.session.commit()

        log_action("CREATE", "MHS Users", user.id, f"{username} as {role}")
        flash(f"{full_name} created with company access only.")
        return redirect(url_for("mhs_users"))

    memberships = (
        CompanyUser.query
        .filter_by(company_id=company.id)
        .order_by(CompanyUser.id.desc())
        .all()
    )
    return render_template(
        "mhs_users.html",
        memberships=memberships,
        roles=MHS_USER_ROLES,
    )


@app.route("/mhs/users/<int:user_id>/edit", methods=["GET", "POST"])
@login_required
def mhs_user_edit(user_id):
    company = _require_mhs()
    _mhs_admin()

    membership = CompanyUser.query.filter_by(
        company_id=company.id, user_id=user_id
    ).first_or_404()
    user = db.session.get(User, user_id)
    if not user:
        abort(404)

    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        username = (request.form.get("username") or "").strip()
        role = (request.form.get("role") or "").strip()
        status = (request.form.get("status") or "Active").strip()

        if not full_name or not username:
            flash("Full name and username are required.")
            return redirect(url_for("mhs_user_edit", user_id=user_id))
        if role not in MHS_USER_ROLES:
            flash("Select a valid company role.")
            return redirect(url_for("mhs_user_edit", user_id=user_id))
        if status not in {"Active", "Inactive"}:
            status = "Active"

        duplicate = User.query.filter(
            User.id != user.id,
            func.lower(User.username) == username.lower()
        ).first()
        if duplicate:
            flash("That username is already in use.")
            return redirect(url_for("mhs_user_edit", user_id=user_id))

        if user.id == session.get("user_id") and status != "Active":
            flash("You cannot deactivate the account you are currently using.")
            return redirect(url_for("mhs_user_edit", user_id=user_id))

        user.full_name = full_name
        user.username = username
        membership.role = role
        membership.status = status

        # If MHS is this user's only active company, membership status controls
        # whether the global login should also be active.
        other_active = CompanyUser.query.filter(
            CompanyUser.user_id == user.id,
            CompanyUser.company_id != company.id,
            CompanyUser.status == "Active",
        ).first()
        if not other_active and not user_is_super_admin(user.id):
            user.status = status

        new_password = (request.form.get("password") or "").strip()
        if new_password:
            user.password_hash = generate_password_hash(new_password)

        db.session.commit()
        log_action("EDIT", "MHS Users", user.id, f"{user.username} as {role}; {status}")
        flash("Company user updated.")
        return redirect(url_for("mhs_users"))

    return render_template(
        "mhs_user_edit.html",
        user=user,
        membership=membership,
        roles=MHS_USER_ROLES,
    )


@app.route("/mhs/users/<int:user_id>/toggle", methods=["POST"])
@login_required
def mhs_user_toggle(user_id):
    company = _require_mhs()
    _mhs_admin()

    membership = CompanyUser.query.filter_by(
        company_id=company.id, user_id=user_id
    ).first_or_404()
    user = db.session.get(User, user_id)
    if not user:
        abort(404)
    if user.id == session.get("user_id"):
        flash("You cannot deactivate the account you are currently using.")
        return redirect(url_for("mhs_users"))
    if user_is_super_admin(user.id):
        flash("System Administrator access cannot be disabled from this company user screen.")
        return redirect(url_for("mhs_users"))

    membership.status = "Inactive" if membership.status == "Active" else "Active"

    other_active = CompanyUser.query.filter(
        CompanyUser.user_id == user.id,
        CompanyUser.company_id != company.id,
        CompanyUser.status == "Active",
    ).first()
    if not other_active:
        user.status = membership.status

    db.session.commit()
    log_action("UPDATE", "MHS Users", user.id, f"MHS access -> {membership.status}")
    flash(f"{user.full_name}: company access is now {membership.status}.")
    return redirect(url_for("mhs_users"))


@app.route("/mhs/users/<int:user_id>/reset-password", methods=["POST"])
@login_required
def mhs_user_reset_password(user_id):
    company = _require_mhs()
    _mhs_admin()

    membership = CompanyUser.query.filter_by(
        company_id=company.id, user_id=user_id
    ).first_or_404()
    user = db.session.get(User, user_id)
    if not user:
        abort(404)

    password = (request.form.get("password") or "").strip()
    if not password:
        flash("Enter a new password.")
        return redirect(url_for("mhs_users"))

    user.password_hash = generate_password_hash(password)
    db.session.commit()
    log_action("RESET_PASSWORD", "MHS Users", user.id, user.username)
    flash(f"Password reset for {user.full_name}.")
    return redirect(url_for("mhs_users"))


@app.route("/mhs/users/<int:user_id>/delete", methods=["POST"])
@login_required
def mhs_user_delete(user_id):
    company = _require_mhs()
    _mhs_admin()

    membership = CompanyUser.query.filter_by(
        company_id=company.id, user_id=user_id
    ).first_or_404()
    user = db.session.get(User, user_id)
    if not user:
        abort(404)

    if user.id == session.get("user_id"):
        flash("You cannot delete the account you are currently using.")
        return redirect(url_for("mhs_users"))
    if user_is_super_admin(user.id):
        flash("A System Administrator cannot be deleted from this company screen.")
        return redirect(url_for("mhs_users"))

    has_history = _mhs_user_has_history(user.id)
    other_memberships = CompanyUser.query.filter(
        CompanyUser.user_id == user.id,
        CompanyUser.company_id != company.id,
    ).all()

    if has_history:
        membership.status = "Inactive"
        if not any(m.status == "Active" for m in other_memberships):
            user.status = "Inactive"
        db.session.commit()
        log_action(
            "DEACTIVATE", "MHS Users", user.id,
            f"{user.username} retained because transaction/audit history exists."
        )
        flash("This user has transaction history, so the account was deactivated instead of permanently deleted.")
        return redirect(url_for("mhs_users"))

    if other_memberships:
        db.session.delete(membership)
        db.session.commit()
        log_action("REVOKE", "MHS Users", user.id, f"Removed MHS access for {user.username}")
        flash("Company access removed. The user still belongs to another company.")
        return redirect(url_for("mhs_users"))

    username = user.username
    db.session.delete(membership)
    db.session.delete(user)
    db.session.commit()
    log_action("DELETE", "MHS Users", user_id, username)
    flash("Unused company user deleted permanently.")
    return redirect(url_for("mhs_users"))


@app.errorhandler(403)
def forbidden(_):
    return render_template("403.html"), 403

if __name__ == "__main__":
    with app.app_context():
        ensure_multistation_schema()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
