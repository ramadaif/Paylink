import threading
from decimal import Decimal

# Fee rules (section 2.6 of the brief). All money is Decimal, never float.
FIXED_FEE = Decimal("2.50")
TOPUP_RATE = Decimal("0.015")
TOPUP_MIN = Decimal("1.00")
INTERNET_THRESHOLD = Decimal(200)
INTERNET_LOW = Decimal("2.00")
INTERNET_HIGH = Decimal("4.00")
COMMISSION_RATE = Decimal("0.40")

# Set biller, start and end (datetime.date) to run a promotion.
PROMOTION = {"biller": None, "start": None, "end": None}

BILLER_CATEGORIES = {
    "electroco": "electricity",
    "aquaco": "water",
    "topupnet": "mobile",
}

# Limits and timing (section 2.6 of the brief), editable via the admin API.
DAILY_LIMIT_BASIC = Decimal("5000.00")
DAILY_LIMIT_VERIFIED = Decimal("30000.00")
MIN_SINGLE_PAYMENT = Decimal("5.00")
MAX_SINGLE_PAYMENT = Decimal("10000.00")
VELOCITY_MAX_PAYMENTS = 5
VELOCITY_WINDOW_SECONDS = 60
VELOCITY_BLOCK_MINUTES = 10
BILLER_TIMEOUT_SECONDS = 10
REQUERY_SCHEDULE_SECONDS = (60, 300, 900)
NOTIFICATION_MAX_RETRIES = 3

# Guards runtime updates made by the admin API and read by payment/fraud code.
LOCK = threading.RLock()
