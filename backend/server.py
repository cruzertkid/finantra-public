"""Finantra — Personal Finance WebApp Backend.

FastAPI + MongoDB (Motor). All routes prefixed with /api.
"""
from fastapi import FastAPI, APIRouter, HTTPException
from fastapi.responses import JSONResponse
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
import uuid
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict
from typing import List, Optional, Literal
from datetime import datetime, timezone, date, timedelta
from collections import defaultdict

from emergentintegrations.llm.chat import LlmChat, UserMessage

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# -- MongoDB ---------------------------------------------------------------
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

EMERGENT_LLM_KEY = os.environ.get('EMERGENT_LLM_KEY', '')

# -- App -------------------------------------------------------------------
app = FastAPI(title="Finantra API")
api_router = APIRouter(prefix="/api")


# =========================================================================
# Models
# =========================================================================

TransactionType = Literal["income", "expense"]
IncomeKind = Literal["active", "passive"]  # only for income
AssetType = Literal["liquid", "physical", "investment"]
GoalKind = Literal["emergency", "education", "retirement", "custom"]


class TransactionCreate(BaseModel):
    type: TransactionType
    amount: float
    category: str  # e.g., "Gaji SEO", "Game Streaming", "Imbal Hasil RDPU", "Makan", ...
    income_kind: Optional[IncomeKind] = None  # required if type=="income"
    note: Optional[str] = ""
    date: Optional[str] = None  # ISO date string. Defaults to today.


class Transaction(TransactionCreate):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AssetCreate(BaseModel):
    name: str
    asset_type: AssetType
    value: float
    category: Optional[str] = ""  # e.g., RDPU, Kas, Emas


class Asset(AssetCreate):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class LiabilityCreate(BaseModel):
    name: str
    balance: float
    monthly_payment: float = 0.0
    note: Optional[str] = ""


class Liability(LiabilityCreate):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GoalCreate(BaseModel):
    name: str
    kind: GoalKind
    target_amount: float
    current_amount: float = 0.0
    target_year: Optional[int] = None  # e.g., 2036
    note: Optional[str] = ""


class Goal(GoalCreate):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GoalUpdate(BaseModel):
    current_amount: Optional[float] = None
    target_amount: Optional[float] = None
    target_year: Optional[int] = None
    note: Optional[str] = None
    name: Optional[str] = None


class AdvisorRequest(BaseModel):
    message: str
    session_id: Optional[str] = "default"


# =========================================================================
# Helpers
# =========================================================================

def _strip_mongo(doc):
    if doc and "_id" in doc:
        doc.pop("_id", None)
    return doc


async def _list(collection, sort_field="created_at", direction=-1):
    cursor = db[collection].find({}, {"_id": 0}).sort(sort_field, direction)
    return await cursor.to_list(length=10000)


def _today_iso() -> str:
    return date.today().isoformat()


# =========================================================================
# Calculation logic (pure functions, exportable)
# =========================================================================

def calculate_income_breakdown(transactions: List[dict]) -> dict:
    """Split income into active vs passive. Returns totals and per-category aggregations."""
    active_total = 0.0
    passive_total = 0.0
    expense_total = 0.0
    by_category_income = defaultdict(float)
    by_category_expense = defaultdict(float)

    for t in transactions:
        amt = float(t.get("amount", 0))
        if t.get("type") == "income":
            kind = t.get("income_kind") or "active"
            if kind == "passive":
                passive_total += amt
            else:
                active_total += amt
            by_category_income[t.get("category", "Lainnya")] += amt
        elif t.get("type") == "expense":
            expense_total += amt
            by_category_expense[t.get("category", "Lainnya")] += amt

    return {
        "active_income": round(active_total, 2),
        "passive_income": round(passive_total, 2),
        "total_income": round(active_total + passive_total, 2),
        "total_expense": round(expense_total, 2),
        "net_cash_flow": round(active_total + passive_total - expense_total, 2),
        "income_by_category": dict(by_category_income),
        "expense_by_category": dict(by_category_expense),
    }


def calculate_net_worth(assets: List[dict], liabilities: List[dict]) -> dict:
    total_assets = round(sum(float(a.get("value", 0)) for a in assets), 2)
    total_liabilities = round(sum(float(lia.get("balance", 0)) for lia in liabilities), 2)
    net_worth = round(total_assets - total_liabilities, 2)
    # Breakdown of assets by type
    by_type = defaultdict(float)
    for a in assets:
        by_type[a.get("asset_type", "liquid")] += float(a.get("value", 0))
    return {
        "total_assets": total_assets,
        "total_liabilities": total_liabilities,
        "net_worth": net_worth,
        "assets_by_type": dict(by_type),
    }


def calculate_financial_freedom_index(passive_income: float, monthly_expense: float) -> dict:
    """FFI = passive_income / monthly_expense. >=1 means fully free."""
    ratio = (passive_income / monthly_expense) if monthly_expense > 0 else 0.0
    return {
        "passive_income": round(passive_income, 2),
        "monthly_expense": round(monthly_expense, 2),
        "ratio": round(ratio, 4),
        "percentage": round(min(ratio, 1.0) * 100, 2),
        "is_free": ratio >= 1.0,
    }


def _month_key(d_str: str) -> str:
    try:
        d = datetime.fromisoformat(d_str).date()
    except Exception:
        d = date.today()
    return f"{d.year}-{d.month:02d}"


# =========================================================================
# Transactions
# =========================================================================

@api_router.get("/transactions", response_model=List[Transaction])
async def list_transactions():
    return await _list("transactions", sort_field="date", direction=-1)


@api_router.post("/transactions", response_model=Transaction)
async def create_transaction(payload: TransactionCreate):
    if payload.type == "income" and not payload.income_kind:
        payload.income_kind = "active"
    obj = Transaction(**payload.model_dump())
    if not obj.date:
        obj.date = _today_iso()
    doc = obj.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()
    await db.transactions.insert_one(doc)
    return obj


@api_router.delete("/transactions/{tx_id}")
async def delete_transaction(tx_id: str):
    res = await db.transactions.delete_one({"id": tx_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Transaction not found")
    return {"ok": True}


# =========================================================================
# Assets
# =========================================================================

@api_router.get("/assets", response_model=List[Asset])
async def list_assets():
    return await _list("assets")


@api_router.post("/assets", response_model=Asset)
async def create_asset(payload: AssetCreate):
    obj = Asset(**payload.model_dump())
    doc = obj.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()
    await db.assets.insert_one(doc)
    return obj


@api_router.delete("/assets/{asset_id}")
async def delete_asset(asset_id: str):
    res = await db.assets.delete_one({"id": asset_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Asset not found")
    return {"ok": True}


# =========================================================================
# Liabilities
# =========================================================================

@api_router.get("/liabilities", response_model=List[Liability])
async def list_liabilities():
    return await _list("liabilities")


@api_router.post("/liabilities", response_model=Liability)
async def create_liability(payload: LiabilityCreate):
    obj = Liability(**payload.model_dump())
    doc = obj.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()
    await db.liabilities.insert_one(doc)
    return obj


@api_router.delete("/liabilities/{lid}")
async def delete_liability(lid: str):
    res = await db.liabilities.delete_one({"id": lid})
    if res.deleted_count == 0:
        raise HTTPException(404, "Liability not found")
    return {"ok": True}


# =========================================================================
# Goals
# =========================================================================

@api_router.get("/goals", response_model=List[Goal])
async def list_goals():
    return await _list("goals")


@api_router.post("/goals", response_model=Goal)
async def create_goal(payload: GoalCreate):
    obj = Goal(**payload.model_dump())
    doc = obj.model_dump()
    doc["created_at"] = doc["created_at"].isoformat()
    await db.goals.insert_one(doc)
    return obj


@api_router.patch("/goals/{gid}", response_model=Goal)
async def update_goal(gid: str, payload: GoalUpdate):
    update = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not update:
        raise HTTPException(400, "No fields to update")
    res = await db.goals.find_one_and_update({"id": gid}, {"$set": update}, return_document=True)
    if not res:
        raise HTTPException(404, "Goal not found")
    return _strip_mongo(res)


@api_router.delete("/goals/{gid}")
async def delete_goal(gid: str):
    res = await db.goals.delete_one({"id": gid})
    if res.deleted_count == 0:
        raise HTTPException(404, "Goal not found")
    return {"ok": True}


# =========================================================================
# Dashboard / Analytics
# =========================================================================

@api_router.get("/dashboard/summary")
async def dashboard_summary():
    transactions = await db.transactions.find({}, {"_id": 0}).to_list(length=10000)
    assets = await db.assets.find({}, {"_id": 0}).to_list(length=10000)
    liabilities = await db.liabilities.find({}, {"_id": 0}).to_list(length=10000)
    goals = await db.goals.find({}, {"_id": 0}).to_list(length=10000)

    # Cash flow over last 30 days for "monthly" approximation
    cutoff = (date.today() - timedelta(days=30)).isoformat()
    monthly_tx = [t for t in transactions if (t.get("date") or "") >= cutoff]
    monthly = calculate_income_breakdown(monthly_tx)

    all_time = calculate_income_breakdown(transactions)
    net_worth = calculate_net_worth(assets, liabilities)
    ffi = calculate_financial_freedom_index(monthly["passive_income"], monthly["total_expense"])

    return {
        "net_worth": net_worth,
        "monthly_cash_flow": monthly,
        "all_time_cash_flow": all_time,
        "financial_freedom_index": ffi,
        "goals_count": len(goals),
        "transactions_count": len(transactions),
    }


@api_router.get("/dashboard/net-worth-trend")
async def net_worth_trend(months: int = 12):
    """Approximate net worth trend.
    Starts from current net worth, then walks back month by month subtracting the period's net cash flow.
    """
    transactions = await db.transactions.find({}, {"_id": 0}).to_list(length=10000)
    assets = await db.assets.find({}, {"_id": 0}).to_list(length=10000)
    liabilities = await db.liabilities.find({}, {"_id": 0}).to_list(length=10000)

    current = calculate_net_worth(assets, liabilities)["net_worth"]

    # Aggregate net cash flow per month
    by_month = defaultdict(float)
    for t in transactions:
        d = t.get("date") or _today_iso()
        key = _month_key(d)
        amt = float(t.get("amount", 0))
        if t.get("type") == "income":
            by_month[key] += amt
        else:
            by_month[key] -= amt

    today = date.today().replace(day=1)
    series = []
    points = []
    for i in range(months):
        d = (today.replace(day=1) - timedelta(days=30 * i)).replace(day=1)
        key = f"{d.year}-{d.month:02d}"
        points.append((key, by_month.get(key, 0.0)))

    # Build series oldest -> newest
    points = list(reversed(points))
    total_future_flow = sum(flow for _, flow in points)
    nw = current - total_future_flow
    for key, flow in points:
        nw += flow
        series.append({"month": key, "net_worth": round(nw, 2)})

    return {"series": series, "current": current}


@api_router.get("/dashboard/cash-flow-monthly")
async def cash_flow_monthly(months: int = 6):
    transactions = await db.transactions.find({}, {"_id": 0}).to_list(length=10000)
    by_month_income_active = defaultdict(float)
    by_month_income_passive = defaultdict(float)
    by_month_expense = defaultdict(float)
    for t in transactions:
        key = _month_key(t.get("date") or _today_iso())
        amt = float(t.get("amount", 0))
        if t.get("type") == "income":
            if (t.get("income_kind") or "active") == "passive":
                by_month_income_passive[key] += amt
            else:
                by_month_income_active[key] += amt
        else:
            by_month_expense[key] += amt

    today = date.today().replace(day=1)
    keys = []
    for i in range(months):
        d = (today - timedelta(days=30 * i)).replace(day=1)
        keys.append(f"{d.year}-{d.month:02d}")
    keys = list(reversed(keys))
    series = [
        {
            "month": k,
            "active_income": round(by_month_income_active.get(k, 0), 2),
            "passive_income": round(by_month_income_passive.get(k, 0), 2),
            "expense": round(by_month_expense.get(k, 0), 2),
        }
        for k in keys
    ]
    return {"series": series}


# =========================================================================
# AI Advisor (Claude Sonnet 4.5)
# =========================================================================

ADVISOR_SYSTEM = (
    "Anda adalah 'Penasihat Finantra', seorang Financial Planner profesional berbahasa Indonesia. "
    "Anda berbicara santai namun terstruktur, fokus pada Financial Freedom ala Robert Kiyosaki "
    "dan prinsip alokasi 50-30-20 yang disesuaikan konteks Indonesia. "
    "Selalu gunakan Rupiah (Rp) dengan format ribuan titik. "
    "Berikan jawaban singkat (maks 200 kata), aksionable, dan rujuk pada data pengguna jika diberikan. "
    "Hindari nasihat spesifik produk investasi tertentu kecuali contoh edukatif (RDPU, Emas, Saham IHSG). "
    "Jika diminta analisis, sajikan dalam bullet pendek."
)


async def _build_context_snapshot() -> str:
    summary = await dashboard_summary()
    nw = summary["net_worth"]
    mcf = summary["monthly_cash_flow"]
    ffi = summary["financial_freedom_index"]
    return (
        f"[Snapshot Keuangan Pengguna]\n"
        f"- Net Worth: Rp {nw['net_worth']:,.0f}\n"
        f"- Total Aset: Rp {nw['total_assets']:,.0f}\n"
        f"- Total Liabilitas: Rp {nw['total_liabilities']:,.0f}\n"
        f"- Active Income 30 hari: Rp {mcf['active_income']:,.0f}\n"
        f"- Passive Income 30 hari: Rp {mcf['passive_income']:,.0f}\n"
        f"- Pengeluaran 30 hari: Rp {mcf['total_expense']:,.0f}\n"
        f"- Financial Freedom Index: {ffi['ratio']*100:.1f}% "
        f"({'tercapai' if ffi['is_free'] else 'belum tercapai'})\n"
    )


@api_router.post("/ai/advisor")
async def ai_advisor(payload: AdvisorRequest):
    if not EMERGENT_LLM_KEY:
        raise HTTPException(500, "AI key not configured")
    context = await _build_context_snapshot()
    chat = LlmChat(
        api_key=EMERGENT_LLM_KEY,
        session_id=payload.session_id or "default",
        system_message=ADVISOR_SYSTEM + "\n\n" + context,
    ).with_model("anthropic", "claude-sonnet-4-5-20250929")
    reply = ""
    try:
        reply = await chat.send_message(UserMessage(text=payload.message))
    except Exception as e:
        logging.exception("AI advisor error")
        raise HTTPException(502, f"AI error: {e}")

    # Persist
    doc = {
        "id": str(uuid.uuid4()),
        "session_id": payload.session_id or "default",
        "user_message": payload.message,
        "assistant_message": reply,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.advisor_messages.insert_one(doc)
    return {"reply": reply, "id": doc["id"]}


@api_router.get("/ai/history")
async def ai_history(session_id: str = "default", limit: int = 50):
    docs = await db.advisor_messages.find(
        {"session_id": session_id}, {"_id": 0}
    ).sort("created_at", 1).to_list(length=limit)
    return {"messages": docs}


# =========================================================================
# Seed / Reset
# =========================================================================

def _months_ago_iso(n: int, day: int = 15) -> str:
    today = date.today()
    year = today.year
    month = today.month - n
    while month <= 0:
        month += 12
        year -= 1
    d = min(day, 28)
    return date(year, month, d).isoformat()


SEED_TRANSACTIONS = [
    # Income — Active (Gaji SEO)
    ("income", 15000000, "Gaji SEO Profesional", "active", "Gaji bulanan SEO", 0),
    ("income", 15000000, "Gaji SEO Profesional", "active", "Gaji bulanan SEO", 1),
    ("income", 15000000, "Gaji SEO Profesional", "active", "Gaji bulanan SEO", 2),
    ("income", 15000000, "Gaji SEO Profesional", "active", "Gaji bulanan SEO", 3),
    # Income — Active (Game Streaming)
    ("income", 4200000, "Game Streaming", "active", "Donasi & sponsor stream", 0),
    ("income", 3800000, "Game Streaming", "active", "Donasi & sponsor stream", 1),
    ("income", 5100000, "Game Streaming", "active", "Donasi & sponsor stream", 2),
    # Income — Passive (Imbal Hasil RDPU)
    ("income", 850000, "Imbal Hasil RDPU", "passive", "Yield reksa dana pasar uang", 0),
    ("income", 820000, "Imbal Hasil RDPU", "passive", "Yield reksa dana pasar uang", 1),
    ("income", 800000, "Imbal Hasil RDPU", "passive", "Yield reksa dana pasar uang", 2),
    # Income — Passive (Dividen Saham)
    ("income", 450000, "Dividen Saham", "passive", "Dividen IHSG", 1),
    # Expenses
    ("expense", 3500000, "Sewa & Utilitas", None, "Kos + listrik + air", 0),
    ("expense", 2400000, "Makan & Minum", None, "Operasional harian", 0),
    ("expense", 1200000, "Transportasi", None, "BBM + parkir", 0),
    ("expense", 650000, "Internet & Pulsa", None, "Indihome + paket data", 0),
    ("expense", 900000, "Hiburan", None, "Langganan streaming + nongkrong", 0),
    ("expense", 3500000, "Sewa & Utilitas", None, "Kos + listrik + air", 1),
    ("expense", 2200000, "Makan & Minum", None, "Operasional harian", 1),
    ("expense", 1100000, "Transportasi", None, "BBM + parkir", 1),
    ("expense", 650000, "Internet & Pulsa", None, "Indihome + paket data", 1),
    ("expense", 3500000, "Sewa & Utilitas", None, "Kos + listrik + air", 2),
    ("expense", 2600000, "Makan & Minum", None, "Operasional harian", 2),
    ("expense", 1300000, "Transportasi", None, "BBM + parkir", 2),
]


SEED_ASSETS = [
    ("Reksa Dana Pasar Uang BNI-AM", "liquid", 185_000_000, "RDPU"),
    ("Tabungan BCA", "liquid", 52_000_000, "Kas"),
    ("Emas Antam 75gr", "physical", 98_000_000, "Emas"),
    ("Saham IHSG Portofolio", "investment", 165_000_000, "Saham"),
    ("Reksa Dana Saham Mandiri", "investment", 78_000_000, "Reksa Dana"),
]


SEED_LIABILITIES = [
    ("KPR Rumah Subsidi", 245_000_000, 2_800_000, "Sisa cicilan 11 tahun"),
    ("Cicilan Kendaraan", 18_500_000, 1_650_000, "Sisa cicilan 12 bulan"),
]


SEED_GOALS = [
    ("Dana Darurat", "emergency", 60_000_000, 35_000_000, None, "Target 6x pengeluaran rutin"),
    ("Dana Pendidikan Anak", "education", 850_000_000, 120_000_000, 2036, "Untuk kuliah anak tahun 2036"),
    ("Dana Pensiun", "retirement", 5_000_000_000, 290_000_000, 2050, "Target FIRE di usia 50"),
]


@api_router.post("/seed")
async def seed_demo_data():
    # Wipe
    await db.transactions.delete_many({})
    await db.assets.delete_many({})
    await db.liabilities.delete_many({})
    await db.goals.delete_many({})

    # Transactions
    for t_type, amt, cat, kind, note, months_back in SEED_TRANSACTIONS:
        obj = Transaction(
            type=t_type,
            amount=amt,
            category=cat,
            income_kind=kind,
            note=note,
            date=_months_ago_iso(months_back),
        )
        doc = obj.model_dump()
        doc["created_at"] = doc["created_at"].isoformat()
        await db.transactions.insert_one(doc)

    for name, atype, value, cat in SEED_ASSETS:
        obj = Asset(name=name, asset_type=atype, value=value, category=cat)
        doc = obj.model_dump()
        doc["created_at"] = doc["created_at"].isoformat()
        await db.assets.insert_one(doc)

    for name, bal, monthly, note in SEED_LIABILITIES:
        obj = Liability(name=name, balance=bal, monthly_payment=monthly, note=note)
        doc = obj.model_dump()
        doc["created_at"] = doc["created_at"].isoformat()
        await db.liabilities.insert_one(doc)

    for name, kind, target, current, year, note in SEED_GOALS:
        obj = Goal(name=name, kind=kind, target_amount=target, current_amount=current, target_year=year, note=note)
        doc = obj.model_dump()
        doc["created_at"] = doc["created_at"].isoformat()
        await db.goals.insert_one(doc)

    return {
        "ok": True,
        "transactions": len(SEED_TRANSACTIONS),
        "assets": len(SEED_ASSETS),
        "liabilities": len(SEED_LIABILITIES),
        "goals": len(SEED_GOALS),
    }


@api_router.delete("/seed")
async def wipe_all():
    await db.transactions.delete_many({})
    await db.assets.delete_many({})
    await db.liabilities.delete_many({})
    await db.goals.delete_many({})
    await db.advisor_messages.delete_many({})
    return {"ok": True}


# =========================================================================
# Misc
# =========================================================================

@api_router.get("/")
async def root():
    return {"app": "Finantra", "status": "ok"}


# Register router
app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
)
logger = logging.getLogger(__name__)


@app.on_event("startup")
async def _auto_seed():
    """Auto-seed demo data on first boot if collections are empty."""
    try:
        if await db.transactions.count_documents({}) == 0:
            await seed_demo_data()
            logger.info("Auto-seeded demo data")
    except Exception as e:
        logger.warning("Auto-seed failed: %s", e)


@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
