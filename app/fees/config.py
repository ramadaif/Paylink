from decimal import Decimal

FIXED_FEE = Decimal("2.50")
TOPUP_RATE = Decimal("0.015")
TOPUP_MIN = Decimal("1.00")
INTERNET_THRESHOLD = Decimal(200)
INTERNET_LOW = Decimal("2.00")
INTERNET_HIGH = Decimal("4.00")
COMMISSION_RATE = Decimal("0.40")

# Set biller, start and end (datetime.date) to run a promotion.
PROMOTION = {"biller": None, "start": None, "end": None}
# Fee category of each biller. A new biller needs one line here.
BILLER_CATEGORIES = {
    "electroco": "electricity",
    "aquaco": "water",
    "topupnet": "mobile",
}